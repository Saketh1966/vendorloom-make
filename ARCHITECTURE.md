# Architecture — VendorLoom

```mermaid
flowchart TB
    MK["Make Scenario Blueprints\n(procurement_po_routing + three_way_invoice_match)"]
    API["FastAPI Gateway (X-API-Key Protected)"]
    PROC["Procurement & 3-Way Match Engine"]
    ERP[("SQLite WAL Mock ERP\nInventory + Quotes + POs + SHA-256 Chain")]

    MK --> API --> PROC --> ERP
```

- **Decoupled Requisition & Invoice Matching:** PO issuance records authoritative `ordered_qty` and contracted `unit_price_usd`; downstream invoice webhooks verify both warehouse receiving records and PO ceilings before approving payout.
