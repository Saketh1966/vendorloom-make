"""Benchmarks comparing VendorLoom inventory/quote/3-way-match vs Naive auto-buy baseline."""

from __future__ import annotations

import json
import time
from pathlib import Path

import matplotlib.pyplot as plt

from vendorloom.make_runner import (
    execute_make_invoice_match_scenario,
    execute_make_po_scenario,
    validate_make_blueprint,
)
from vendorloom.models import InvoiceMatchRequest, PurchaseRequisition
from vendorloom.procurement import generate_procurement_catalog
from vendorloom.store import VendorLoomStore


def run_benchmarks() -> dict[str, object]:
    root = Path(__file__).resolve().parent.parent
    img_dir = root / "docs" / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    out_json = root / "benchmarks" / "benchmark_results.json"

    store = VendorLoomStore(":memory:")
    items, quotes = generate_procurement_catalog(seed=42, sku_count=30)
    store.upsert_inventory(items)
    store.upsert_quotes(quotes)

    total_avoided_stock_usd = 0.0
    total_overcharge_blocked_usd = 0.0
    naive_leakage_usd = 0.0
    po_issued_count = 0
    warehouse_fulfilled_count = 0
    variance_caught = 0
    planted_variances = 0

    t0 = time.perf_counter()
    for idx in range(60):
        sku = f"SKU-PROC-{idx % 30:03d}"
        req = PurchaseRequisition(
            req_id=f"BM-REQ-{idx:03d}",
            requester_team="operations",
            sku=sku,
            requested_qty=18,
            max_lead_days=20,
            finance_approved=True,
        )
        inv_item = store.get_inventory(sku)
        # Naive baseline skips stock check & pays unit_target_cost even when surplus exists
        dec = execute_make_po_scenario(store, req, auto_approve_limit_usd=50000.0)
        total_avoided_stock_usd += dec.savings_avoided_usd
        if dec.status == "FULFILLED_FROM_WAREHOUSE":
            warehouse_fulfilled_count += 1
            if inv_item:
                naive_leakage_usd += req.requested_qty * inv_item.unit_target_cost_usd
        elif dec.status == "PO_ISSUED" and dec.po_number:
            po_issued_count += 1
            is_overbilled = idx % 2 == 1
            billed_q = dec.ordered_qty + 3 if is_overbilled else dec.ordered_qty
            billed_p = round(dec.unit_price_usd * 1.15, 2) if is_overbilled else dec.unit_price_usd
            if is_overbilled:
                planted_variances += 1
                naive_leakage_usd += (billed_q * billed_p) - (dec.ordered_qty * dec.unit_price_usd)
            m = execute_make_invoice_match_scenario(
                store,
                InvoiceMatchRequest(
                    invoice_id=f"BM-INV-{idx:03d}",
                    po_number=dec.po_number,
                    billed_qty=billed_q,
                    billed_unit_price_usd=billed_p,
                    received_qty=dec.ordered_qty,
                ),
            )
            if m.status == "HOLD_VARIANCE_DETECTED":
                variance_caught += 1
                total_overcharge_blocked_usd += m.overcharge_blocked_usd

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    bps_valid = all(
        validate_make_blueprint(p).is_valid_make_blueprint
        for p in sorted((root / "automation/make/blueprints").glob("*.json"))
    )

    metrics = {
        "requisitions_evaluated": 60,
        "execution_latency_ms": latency_ms,
        "warehouse_stock_fulfilled_count": warehouse_fulfilled_count,
        "po_issued_count": po_issued_count,
        "overbill_variances_planted": planted_variances,
        "overbill_variances_caught": variance_caught,
        "three_way_match_detection_rate_pct": round(
            (variance_caught / max(1, planted_variances)) * 100.0, 2
        ),
        "redundant_stock_spend_avoided_usd": round(total_avoided_stock_usd, 2),
        "invoice_overcharge_blocked_usd": round(total_overcharge_blocked_usd, 2),
        "total_procurement_savings_usd": round(
            total_avoided_stock_usd + total_overcharge_blocked_usd, 2
        ),
        "naive_auto_buy_leakage_usd": round(naive_leakage_usd, 2),
        "audit_chain_valid": store.verify_audit_chain(),
        "make_blueprints_valid": bps_valid,
    }
    out_json.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    fig, ax = plt.subplots(figsize=(7.8, 4.4))
    cats = ["Surplus Stock\nSpend Avoided", "Invoice Overcharge\nBlocked", "Total Leak Prevented"]
    vals = [
        round(total_avoided_stock_usd, 2),
        round(total_overcharge_blocked_usd, 2),
        round(total_avoided_stock_usd + total_overcharge_blocked_usd, 2),
    ]
    bars = ax.bar(cats, vals, color=["#0d9488", "#0284c7", "#4f46e5"], width=0.5)
    ax.set_ylabel("USD Preserved / Blocked")
    ax.set_ylim(0, max(vals) * 1.2)
    ax.set_title("VendorLoom Procurement Savings Across 60 Requisitions & 3-Way Match Audits")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    for b, v in zip(bars, vals, strict=True):
        ax.text(
            b.get_x() + b.get_width() / 2,
            v + max(vals) * 0.02,
            f"${v:,.2f}",
            ha="center",
            fontsize=9,
            fontweight="bold",
        )
    plt.tight_layout()
    plt.savefig(img_dir / "procurement_three_way_match.png", dpi=150)
    plt.close(fig)

    print(json.dumps(metrics, indent=2))
    return metrics


if __name__ == "__main__":
    run_benchmarks()
