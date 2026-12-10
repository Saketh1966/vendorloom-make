"""Typer CLI for VendorLoom procurement scenarios & Make blueprint validation."""

from __future__ import annotations

import json
from pathlib import Path

import typer
import uvicorn

from vendorloom.config import get_settings
from vendorloom.make_runner import execute_make_po_scenario, validate_make_blueprint
from vendorloom.models import PurchaseRequisition
from vendorloom.procurement import generate_procurement_catalog
from vendorloom.store import VendorLoomStore

app = typer.Typer(help="VendorLoom — Procurement Automation & Make CLI")


@app.command()
def seed(seed_value: int = 42, sku_count: int = 15) -> None:
    """Seed Mock ERP warehouse inventory & vendor quotes."""
    store = VendorLoomStore(get_settings().db_path)
    items, quotes = generate_procurement_catalog(seed=seed_value, sku_count=sku_count)
    store.reset()
    store.upsert_inventory(items)
    store.upsert_quotes(quotes)
    typer.echo(json.dumps({"skus": len(items), "quotes": len(quotes)}, indent=2))


@app.command("validate-blueprints")
def validate_blueprints(
    bp_dir: Path = Path("automation/make/blueprints"),
) -> None:
    """Validate exported Make Scenario Blueprint JSON files."""
    reports = [validate_make_blueprint(p).model_dump() for p in sorted(bp_dir.glob("*.json"))]
    typer.echo(json.dumps(reports, indent=2))
    if not all(r["is_valid_make_blueprint"] for r in reports):
        raise typer.Exit(code=1)


@app.command("submit-req")
def submit_req(
    req_id: str,
    sku: str = "SKU-PROC-005",
    qty: int = 10,
    team: str = "ops-eng",
) -> None:
    """Evaluate a purchase requisition locally through the Make procurement pipeline."""
    store = VendorLoomStore(get_settings().db_path)
    res = execute_make_po_scenario(
        store,
        PurchaseRequisition(req_id=req_id, requester_team=team, sku=sku, requested_qty=qty),
    )
    typer.echo(res.model_dump_json(indent=2))


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Launch VendorLoom FastAPI gateway."""
    uvicorn.run("vendorloom.api:app", host=host, port=port, reload=False)
