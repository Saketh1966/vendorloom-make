"""Make (Integromat) Scenario Blueprint JSON validator & local procurement scenario runner."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from vendorloom.models import (
    InvoiceMatchRequest,
    InvoiceMatchResult,
    PurchaseOrderDecision,
    PurchaseRequisition,
)
from vendorloom.procurement import evaluate_purchase_requisition, perform_three_way_match
from vendorloom.store import VendorLoomStore


class MakeBlueprintValidation(BaseModel):
    """Structural verification report for an exported Make Scenario Blueprint JSON."""

    file_path: str
    scenario_name: str
    module_names: list[str]
    has_webhook_trigger: bool
    has_router: bool
    is_valid_make_blueprint: bool


def validate_make_blueprint(blueprint_path: str | Path) -> MakeBlueprintValidation:
    """Validate Make Blueprint JSON structure (name, flow modules, webhook & routers)."""
    data: dict[str, Any] = json.loads(Path(blueprint_path).read_text(encoding="utf-8"))
    flow = data.get("flow", [])
    modules: list[str] = []
    has_webhook = False
    has_router = False

    def _collect(nodes: list[dict[str, Any]]) -> None:
        nonlocal has_webhook, has_router
        for node in nodes:
            mod = str(node.get("module", ""))
            if mod:
                modules.append(mod)
            if "webhook" in mod.lower():
                has_webhook = True
            if "router" in mod.lower():
                has_router = True
                for route in node.get("routes", []):
                    _collect(route.get("flow", []))

    _collect(flow)
    valid = bool(data.get("name")) and isinstance(flow, list) and len(modules) >= 2
    return MakeBlueprintValidation(
        file_path=str(blueprint_path),
        scenario_name=str(data.get("name", "unnamed")),
        module_names=modules,
        has_webhook_trigger=has_webhook,
        has_router=has_router,
        is_valid_make_blueprint=valid,
    )


def execute_make_po_scenario(
    store: VendorLoomStore,
    req: PurchaseRequisition,
    auto_approve_limit_usd: float = 2500.0,
    max_retries: int = 3,
    retry_backoff_seconds: float = 0.01,
) -> PurchaseOrderDecision:
    """Run local procurement Make scenario pipeline."""
    store.append_audit_event(
        ref_id=req.req_id,
        event_type="MAKE_SCENARIO_TRIGGERED",
        actor="make-custom-webhook",
        payload={"sku": req.sku, "requested_qty": req.requested_qty},
    )
    return evaluate_purchase_requisition(
        store=store,
        req=req,
        auto_approve_limit_usd=auto_approve_limit_usd,
        max_retries=max_retries,
        retry_backoff_seconds=retry_backoff_seconds,
    )


def execute_make_invoice_match_scenario(
    store: VendorLoomStore, invoice: InvoiceMatchRequest
) -> InvoiceMatchResult:
    """Run local Make 3-Way PO Matching scenario."""
    return perform_three_way_match(store, invoice)
