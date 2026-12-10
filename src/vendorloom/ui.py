"""Streamlit console for VendorLoom procurement optimization & 3-way PO matching."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from vendorloom.config import get_settings
from vendorloom.make_runner import (
    execute_make_invoice_match_scenario,
    execute_make_po_scenario,
    validate_make_blueprint,
)
from vendorloom.models import InvoiceMatchRequest, PurchaseRequisition
from vendorloom.procurement import generate_procurement_catalog
from vendorloom.store import VendorLoomStore

st.set_page_config(page_title="VendorLoom | Procurement & Make", layout="wide")
st.title("VendorLoom — Intelligent Procurement & 3-Way Invoice Match Console")

store = VendorLoomStore(get_settings().db_path)

with st.sidebar:
    if st.button("Seed Mock ERP Catalog (15 SKUs, 60 Quotes)"):
        items, quotes = generate_procurement_catalog(seed=42, sku_count=15)
        store.reset()
        store.upsert_inventory(items)
        store.upsert_quotes(quotes)
        st.success(f"Seeded {len(items)} SKUs and {len(quotes)} vendor quotes.")

    st.subheader("Make Scenario Blueprints")
    for p in (
        "automation/make/blueprints/procurement_po_routing.blueprint.json",
        "automation/make/blueprints/three_way_invoice_match.blueprint.json",
    ):
        v = validate_make_blueprint(p)
        st.write(f"`{v.scenario_name}` | Valid: {v.is_valid_make_blueprint}")

items = store.list_inventory()
if not items:
    st.info("Click 'Seed Mock ERP Catalog' in the sidebar to begin.")
else:
    req_id = st.text_input("Requisition ID", value="REQ-2026-001")
    sku = st.selectbox("Target SKU", [i.sku for i in items])
    qty = st.number_input("Requested Quantity", min_value=1, value=12)
    if st.button("Run Make Procurement Pipeline"):
        dec = execute_make_po_scenario(
            store,
            PurchaseRequisition(
                req_id=req_id, requester_team="ops-eng", sku=sku, requested_qty=int(qty)
            ),
        )
        st.write(dec.model_dump())

    po_num = st.text_input("PO Number for 3-Way Match", value="")
    if po_num and st.button("Run 3-Way Invoice Match"):
        match = execute_make_invoice_match_scenario(
            store,
            InvoiceMatchRequest(
                invoice_id=f"INV-{po_num}",
                po_number=po_num,
                billed_qty=int(qty),
                billed_unit_price_usd=250.0,
                received_qty=max(1, int(qty) - 2),
            ),
        )
        st.write(match.model_dump())

    st.subheader("Audit Trail")
    st.dataframe(pd.DataFrame(store.list_audit_events(limit=25)))
