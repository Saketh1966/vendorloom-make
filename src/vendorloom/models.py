"""Pydantic v2 models for procurement intake, quote scoring, PO generation & 3-way match."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    """Return UTC timestamp in ISO-8601 format."""
    return datetime.now(tz=UTC).isoformat()


class InventoryItem(BaseModel):
    """Mock ERP warehouse stock position."""

    sku: str
    item_name: str
    on_hand_qty: int = Field(..., ge=0)
    reserved_qty: int = Field(default=0, ge=0)
    unit_target_cost_usd: float = Field(..., gt=0.0)


class SupplierQuote(BaseModel):
    """Vendor quote candidate with cost, lead-time, and historical reliability score."""

    vendor_id: str
    vendor_name: str
    sku: str
    unit_price_usd: float = Field(..., gt=0.0)
    lead_time_days: int = Field(..., ge=1)
    on_time_rate: float = Field(..., ge=0.0, le=1.0)
    approved_vendor: bool = True


class PurchaseRequisition(BaseModel):
    """Inbound purchase request evaluated by Make scenario router."""

    req_id: str = Field(..., min_length=3)
    requester_team: str
    sku: str
    requested_qty: int = Field(..., gt=0)
    max_lead_days: int = Field(default=14, ge=1)
    finance_approved: bool = True
    inject_erp_faults: int = Field(default=0, ge=0, le=5)


class PurchaseOrderDecision(BaseModel):
    """Result of inventory check, multi-quote scoring & approval routing."""

    req_id: str
    sku: str
    status: Literal[
        "PO_ISSUED",
        "FULFILLED_FROM_WAREHOUSE",
        "PENDING_FINANCE_APPROVAL",
        "REJECTED_NO_VALID_QUOTE",
        "DUPLICATE_SKIPPED",
        "FAILED",
    ]
    selected_vendor_id: str | None = None
    ordered_qty: int = 0
    unit_price_usd: float = 0.0
    total_po_usd: float = 0.0
    savings_avoided_usd: float = 0.0
    po_number: str | None = None
    attempts: int = 1
    audit_chain_valid: bool = True


class InvoiceMatchRequest(BaseModel):
    """3-Way PO + Goods Receipt + Vendor Invoice verification payload."""

    invoice_id: str
    po_number: str
    billed_qty: int = Field(..., ge=0)
    billed_unit_price_usd: float = Field(..., ge=0.0)
    received_qty: int = Field(..., ge=0)


class InvoiceMatchResult(BaseModel):
    """3-Way Match decision catching over-billing & short-shipment variances."""

    invoice_id: str
    po_number: str
    status: Literal["MATCHED_FOR_PAYMENT", "HOLD_VARIANCE_DETECTED"]
    discrepancy_reasons: list[str]
    overcharge_blocked_usd: float
    audit_chain_valid: bool
