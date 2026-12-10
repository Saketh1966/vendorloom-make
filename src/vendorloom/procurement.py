"""Multi-quote procurement scorer, inventory-aware PO generator & 3-way match engine."""

from __future__ import annotations

import hashlib
import random
import time

from vendorloom.models import (
    InventoryItem,
    InvoiceMatchRequest,
    InvoiceMatchResult,
    PurchaseOrderDecision,
    PurchaseRequisition,
    SupplierQuote,
)
from vendorloom.store import VendorLoomStore


def generate_procurement_catalog(
    seed: int = 42, sku_count: int = 15
) -> tuple[list[InventoryItem], list[SupplierQuote]]:
    """Seed deterministic warehouse SKUs and competing multi-vendor quotes."""
    rng = random.Random(seed)
    items: list[InventoryItem] = []
    quotes: list[SupplierQuote] = []
    vendors = [
        ("VND-APEX", "Apex Industrial Supply", True),
        ("VND-GLOBAL", "GlobalBulk Logistics", True),
        ("VND-PRIME", "PrimeSpec Components", True),
        ("VND-UNVER", "GreyMarket Brokers", False),
    ]

    for idx in range(sku_count):
        sku = f"SKU-PROC-{idx:03d}"
        target_cost = round(rng.uniform(25.0, 420.0), 2)
        # First 4 SKUs carry healthy surplus stock to test redundant spend avoidance
        on_hand = 60 if idx < 4 else rng.randint(0, 12)
        items.append(
            InventoryItem(
                sku=sku,
                item_name=f"Enterprise Hardware Component {idx:03d}",
                on_hand_qty=on_hand,
                reserved_qty=4,
                unit_target_cost_usd=target_cost,
            )
        )
        for v_id, v_name, approved in vendors:
            mult = 0.85 if not approved else rng.uniform(0.90, 1.18)
            quotes.append(
                SupplierQuote(
                    vendor_id=v_id,
                    vendor_name=v_name,
                    sku=sku,
                    unit_price_usd=round(target_cost * mult, 2),
                    lead_time_days=rng.randint(2, 16) if v_id != "VND-GLOBAL" else 22,
                    on_time_rate=round(rng.uniform(0.88, 0.99), 2) if approved else 0.60,
                    approved_vendor=approved,
                )
            )
    return items, quotes


def select_best_quote(
    quotes: list[SupplierQuote], max_lead_days: int
) -> SupplierQuote | None:
    """Select optimal approved supplier balancing unit price, lead time & SLA reliability."""
    eligible = [
        q for q in quotes if q.approved_vendor and q.lead_time_days <= max_lead_days
    ]
    if not eligible:
        return None
    # Normalized utility score: lower price & higher on-time reliability wins
    max_price = max(q.unit_price_usd for q in eligible)
    return max(
        eligible,
        key=lambda q: (0.65 * (1.0 - (q.unit_price_usd / max_price)) + 0.35 * q.on_time_rate),
    )


def evaluate_purchase_requisition(
    store: VendorLoomStore,
    req: PurchaseRequisition,
    auto_approve_limit_usd: float = 2500.0,
    max_retries: int = 3,
    retry_backoff_seconds: float = 0.01,
) -> PurchaseOrderDecision:
    """Process requisition: idempotency -> inventory check -> quote scoring -> approval -> PO."""
    prior = store.get_po_by_req(req.req_id)
    if prior is not None:
        store.append_audit_event(
            ref_id=req.req_id,
            event_type="PO_DUPLICATE_BLOCKED",
            actor="make-router",
            payload={"req_id": req.req_id},
        )
        prior["status"] = "DUPLICATE_SKIPPED"
        return PurchaseOrderDecision.model_validate(prior)

    inv = store.get_inventory(req.sku)
    if inv is None:
        raise KeyError(f"Unknown SKU in warehouse catalog: {req.sku}")

    available = max(0, inv.on_hand_qty - inv.reserved_qty)
    if available >= req.requested_qty:
        avoided = round(req.requested_qty * inv.unit_target_cost_usd, 2)
        store.append_audit_event(
            ref_id=req.req_id,
            event_type="FULFILLED_FROM_EXISTING_STOCK",
            actor="make-inventory-check",
            payload={"sku": req.sku, "available": available, "spend_avoided_usd": avoided},
        )
        res = PurchaseOrderDecision(
            req_id=req.req_id,
            sku=req.sku,
            status="FULFILLED_FROM_WAREHOUSE",
            ordered_qty=0,
            savings_avoided_usd=avoided,
            attempts=1,
            audit_chain_valid=store.verify_audit_chain(),
        )
        store.save_po_decision(
            req.req_id, None, req.sku, res.status, None, 0, 0.0, 0.0, res.model_dump()
        )
        return res

    net_qty = req.requested_qty - available
    best = select_best_quote(store.list_quotes_for_sku(req.sku), req.max_lead_days)
    if best is None:
        store.append_audit_event(
            ref_id=req.req_id,
            event_type="NO_COMPLIANT_VENDOR_QUOTE",
            actor="make-quote-scorer",
            payload={"sku": req.sku, "max_lead_days": req.max_lead_days},
        )
        res = PurchaseOrderDecision(
            req_id=req.req_id,
            sku=req.sku,
            status="REJECTED_NO_VALID_QUOTE",
            attempts=1,
            audit_chain_valid=store.verify_audit_chain(),
        )
        return res

    total_po = round(net_qty * best.unit_price_usd, 2)
    if total_po > auto_approve_limit_usd and not req.finance_approved:
        store.append_audit_event(
            ref_id=req.req_id,
            event_type="PO_AWAITING_FINANCE_APPROVAL",
            actor="make-approval-router",
            payload={"total_po_usd": total_po, "limit": auto_approve_limit_usd},
        )
        return PurchaseOrderDecision(
            req_id=req.req_id,
            sku=req.sku,
            status="PENDING_FINANCE_APPROVAL",
            selected_vendor_id=best.vendor_id,
            ordered_qty=net_qty,
            unit_price_usd=best.unit_price_usd,
            total_po_usd=total_po,
            attempts=1,
            audit_chain_valid=store.verify_audit_chain(),
        )

    attempts = 0
    remaining = req.inject_erp_faults
    issued = False
    while attempts < max_retries:
        attempts += 1
        if remaining > 0:
            remaining -= 1
            store.append_audit_event(
                ref_id=req.req_id,
                event_type="ERP_PO_WRITE_RETRY",
                actor="make-http-erp",
                payload={"attempt": attempts},
            )
            if attempts < max_retries:
                time.sleep(retry_backoff_seconds * attempts)
            continue
        issued = True
        break

    if not issued:
        return PurchaseOrderDecision(
            req_id=req.req_id,
            sku=req.sku,
            status="FAILED",
            selected_vendor_id=best.vendor_id,
            ordered_qty=net_qty,
            unit_price_usd=best.unit_price_usd,
            total_po_usd=total_po,
            attempts=attempts,
            audit_chain_valid=store.verify_audit_chain(),
        )

    po_num = "PO-" + hashlib.sha256(req.req_id.encode()).hexdigest()[:10].upper()
    stock_saved = round(available * best.unit_price_usd, 2)
    store.append_audit_event(
        ref_id=req.req_id,
        event_type="PURCHASE_ORDER_ISSUED",
        actor="make-erp-connector",
        payload={"po_number": po_num, "vendor": best.vendor_id, "total_po_usd": total_po},
    )
    res = PurchaseOrderDecision(
        req_id=req.req_id,
        sku=req.sku,
        status="PO_ISSUED",
        selected_vendor_id=best.vendor_id,
        ordered_qty=net_qty,
        unit_price_usd=best.unit_price_usd,
        total_po_usd=total_po,
        savings_avoided_usd=stock_saved,
        po_number=po_num,
        attempts=attempts,
        audit_chain_valid=store.verify_audit_chain(),
    )
    store.save_po_decision(
        req.req_id,
        po_num,
        req.sku,
        res.status,
        best.vendor_id,
        net_qty,
        best.unit_price_usd,
        total_po,
        res.model_dump(),
    )
    return res


def perform_three_way_match(
    store: VendorLoomStore, invoice: InvoiceMatchRequest
) -> InvoiceMatchResult:
    """Compare Purchase Order, Warehouse Goods Receipt & Vendor Invoice line totals."""
    po = store.get_po_by_number(invoice.po_number)
    if po is None:
        raise KeyError(f"Unknown PO number: {invoice.po_number}")

    discrepancies: list[str] = []
    po_qty = int(po["ordered_qty"])
    po_price = float(po["unit_price_usd"])
    overcharge = 0.0

    if invoice.billed_qty > invoice.received_qty:
        diff_q = invoice.billed_qty - invoice.received_qty
        discrepancies.append(
            f"Quantity variance: billed {invoice.billed_qty} exceeds receipt {invoice.received_qty}"
        )
        overcharge += diff_q * invoice.billed_unit_price_usd

    if invoice.billed_qty > po_qty:
        discrepancies.append(f"PO ceiling breach: billed {invoice.billed_qty} > ordered {po_qty}")

    if invoice.billed_unit_price_usd > po_price * 1.01:
        price_diff = invoice.billed_unit_price_usd - po_price
        discrepancies.append(
            f"Price variance: invoiced ${invoice.billed_unit_price_usd:.2f} vs PO ${po_price:.2f}"
        )
        overcharge += min(invoice.billed_qty, invoice.received_qty) * price_diff

    status = "HOLD_VARIANCE_DETECTED" if discrepancies else "MATCHED_FOR_PAYMENT"
    store.append_audit_event(
        ref_id=invoice.invoice_id,
        event_type=f"THREE_WAY_MATCH_{status}",
        actor="make-ap-matcher",
        payload={"po_number": invoice.po_number, "discrepancies": discrepancies},
    )
    return InvoiceMatchResult(
        invoice_id=invoice.invoice_id,
        po_number=invoice.po_number,
        status=status,  # type: ignore[arg-type]
        discrepancy_reasons=discrepancies,
        overcharge_blocked_usd=round(overcharge, 2),
        audit_chain_valid=store.verify_audit_chain(),
    )
