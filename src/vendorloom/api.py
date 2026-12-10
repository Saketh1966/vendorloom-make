"""FastAPI gateway for VendorLoom procurement automation, 3-way match & Make webhooks."""

from __future__ import annotations

import hmac
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, status

from vendorloom.config import Settings, get_settings
from vendorloom.make_runner import (
    MakeBlueprintValidation,
    execute_make_invoice_match_scenario,
    execute_make_po_scenario,
    validate_make_blueprint,
)
from vendorloom.models import (
    InvoiceMatchRequest,
    InvoiceMatchResult,
    PurchaseOrderDecision,
    PurchaseRequisition,
)
from vendorloom.procurement import generate_procurement_catalog
from vendorloom.store import VendorLoomStore


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    store = VendorLoomStore(cfg.db_path)

    app = FastAPI(
        title="VendorLoom — Intelligent Procurement & Make Integration API",
        version="0.1.0",
        description="Inventory-aware PO routing, multi-quote scoring & 3-way invoice match.",
    )
    app.state.settings = cfg
    app.state.store = store

    def verify_api_key(x_api_key: str | None = Header(default=None)) -> None:
        if x_api_key is None or not hmac.compare_digest(x_api_key, cfg.api_key):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing X-API-Key header",
            )

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "0.1.0",
            "skus_cataloged": len(store.list_inventory()),
            "audit_chain_valid": store.verify_audit_chain(),
        }

    @app.post("/seed", dependencies=[Depends(verify_api_key)])
    def seed_catalog(seed: int = 42, sku_count: int = 15) -> dict[str, Any]:
        items, quotes = generate_procurement_catalog(seed=seed, sku_count=sku_count)
        store.reset()
        store.upsert_inventory(items)
        store.upsert_quotes(quotes)
        store.append_audit_event(
            ref_id="CATALOG",
            event_type="PROCUREMENT_CATALOG_SEEDED",
            actor="api",
            payload={"skus": len(items), "quotes": len(quotes)},
        )
        return {"skus_seeded": len(items), "quotes_seeded": len(quotes)}

    @app.post(
        "/requisitions/process",
        response_model=PurchaseOrderDecision,
        dependencies=[Depends(verify_api_key)],
    )
    def process_requisition(req: PurchaseRequisition) -> PurchaseOrderDecision:
        try:
            return execute_make_po_scenario(
                store=store,
                req=req,
                auto_approve_limit_usd=cfg.auto_approve_limit_usd,
                max_retries=cfg.max_erp_retries,
                retry_backoff_seconds=cfg.retry_backoff_seconds,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post(
        "/invoices/match",
        response_model=InvoiceMatchResult,
        dependencies=[Depends(verify_api_key)],
    )
    def match_invoice(invoice: InvoiceMatchRequest) -> InvoiceMatchResult:
        try:
            return execute_make_invoice_match_scenario(store=store, invoice=invoice)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/blueprints/validate", response_model=list[MakeBlueprintValidation])
    def validate_blueprints() -> list[MakeBlueprintValidation]:
        bp_dir = Path(__file__).resolve().parents[2] / "automation/make/blueprints"
        return [validate_make_blueprint(p) for p in sorted(bp_dir.glob("*.json"))]

    @app.get("/audit")
    def get_audit(limit: int = 50) -> dict[str, Any]:
        return {
            "chain_valid": store.verify_audit_chain(),
            "events": store.list_audit_events(limit=limit),
        }

    return app


app = create_app()
