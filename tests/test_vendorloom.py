"""Tests for VendorLoom procurement routing, 3-way match, Make blueprints & API."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from vendorloom.api import create_app
from vendorloom.cli import app as cli_app
from vendorloom.config import Settings
from vendorloom.make_runner import (
    execute_make_invoice_match_scenario,
    execute_make_po_scenario,
    validate_make_blueprint,
)
from vendorloom.models import InvoiceMatchRequest, PurchaseRequisition
from vendorloom.procurement import generate_procurement_catalog
from vendorloom.store import VendorLoomStore


def test_make_blueprints_valid() -> None:
    root = Path(__file__).resolve().parent.parent
    po_bp = validate_make_blueprint(
        root / "automation/make/blueprints/procurement_po_routing.blueprint.json"
    )
    inv_bp = validate_make_blueprint(
        root / "automation/make/blueprints/three_way_invoice_match.blueprint.json"
    )
    assert po_bp.is_valid_make_blueprint is True
    assert po_bp.has_webhook_trigger is True
    assert po_bp.has_router is True
    assert inv_bp.is_valid_make_blueprint is True


def test_warehouse_fulfillment_quote_scoring_and_three_way_match() -> None:
    store = VendorLoomStore(":memory:")
    items, quotes = generate_procurement_catalog(seed=42, sku_count=10)
    store.upsert_inventory(items)
    store.upsert_quotes(quotes)

    # SKU-PROC-000 has 60 on_hand - 4 reserved = 56 available -> no redundant spend!
    wh = execute_make_po_scenario(
        store,
        PurchaseRequisition(
            req_id="REQ-STOCK-01",
            requester_team="eng",
            sku="SKU-PROC-000",
            requested_qty=20,
        ),
    )
    assert wh.status == "FULFILLED_FROM_WAREHOUSE"
    assert wh.ordered_qty == 0 and wh.savings_avoided_usd > 0

    # SKU-PROC-005 needs external purchase; inject 2 ERP write faults to test retry recovery
    po = execute_make_po_scenario(
        store,
        PurchaseRequisition(
            req_id="REQ-BUY-01",
            requester_team="eng",
            sku="SKU-PROC-005",
            requested_qty=30,
            max_lead_days=18,
            inject_erp_faults=2,
        ),
        auto_approve_limit_usd=50000.0,
        retry_backoff_seconds=0.001,
    )
    assert po.status == "PO_ISSUED"
    assert po.attempts == 3
    assert po.selected_vendor_id != "VND-UNVER"  # Must never choose unapproved broker

    # 3-Way Match exact match passes
    assert po.po_number is not None
    ok = execute_make_invoice_match_scenario(
        store,
        InvoiceMatchRequest(
            invoice_id="INV-OK",
            po_number=po.po_number,
            billed_qty=po.ordered_qty,
            billed_unit_price_usd=po.unit_price_usd,
            received_qty=po.ordered_qty,
        ),
    )
    assert ok.status == "MATCHED_FOR_PAYMENT"

    # Over-billing > received qty + price inflation blocks payout
    fraud = execute_make_invoice_match_scenario(
        store,
        InvoiceMatchRequest(
            invoice_id="INV-OVERBILL",
            po_number=po.po_number,
            billed_qty=po.ordered_qty + 5,
            billed_unit_price_usd=po.unit_price_usd * 1.25,
            received_qty=po.ordered_qty - 2,
        ),
    )
    assert fraud.status == "HOLD_VARIANCE_DETECTED"
    assert fraud.overcharge_blocked_usd > 0

    # Replay same req_id skips duplicate PO
    dup = execute_make_po_scenario(
        store,
        PurchaseRequisition(
            req_id="REQ-BUY-01", requester_team="eng", sku="SKU-PROC-005", requested_qty=30
        ),
    )
    assert dup.status == "DUPLICATE_SKIPPED"


def test_approval_gate_api_security_and_tamper(tmp_path: Path) -> None:
    db_file = tmp_path / "vl_api.db"
    cfg = Settings(db_path=str(db_file), api_key="vl-secret-key", auto_approve_limit_usd=500.0)
    client = TestClient(create_app(cfg))

    assert client.get("/health").status_code == 200
    assert len(client.get("/blueprints/validate").json()) == 2
    assert client.post("/seed").status_code == 401
    assert (
        client.post("/seed?seed=42&sku_count=8", headers={"X-API-Key": "vl-secret-key"}).status_code
        == 200
    )

    pending = client.post(
        "/requisitions/process",
        json={
            "req_id": "REQ-HIGH-VALUE",
            "requester_team": "infra",
            "sku": "SKU-PROC-006",
            "requested_qty": 40,
            "max_lead_days": 20,
            "finance_approved": False,
        },
        headers={"X-API-Key": "vl-secret-key"},
    )
    assert pending.status_code == 200
    assert pending.json()["status"] == "PENDING_FINANCE_APPROVAL"
    assert client.get("/audit").json()["chain_valid"] is True

    runner = CliRunner()
    assert runner.invoke(cli_app, ["validate-blueprints"]).exit_code == 0

    with sqlite3.connect(db_file) as conn:
        conn.execute("UPDATE audit_events SET actor = 'tamper' WHERE seq = 1")
        conn.commit()
    assert VendorLoomStore(str(db_file)).verify_audit_chain() is False
