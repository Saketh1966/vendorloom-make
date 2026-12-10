"""SQLite WAL Mock ERP store for inventory, quotes, POs, 3-way matches & audit chain."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from vendorloom.models import InventoryItem, SupplierQuote, utc_now_iso


class VendorLoomStore:
    """Persistent Mock ERP & Procurement Governance ledger."""

    def __init__(self, db_path: str = "data/vendorloom.db") -> None:
        self.db_path = db_path
        self._mem_conn: sqlite3.Connection | None = None
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self.db_path == ":memory:":
            if self._mem_conn is None:
                self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._mem_conn.row_factory = sqlite3.Row
            return self._mem_conn
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _close(self, conn: sqlite3.Connection) -> None:
        if self.db_path != ":memory:":
            conn.close()

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS inventory (
                    sku TEXT PRIMARY KEY,
                    item_name TEXT NOT NULL,
                    on_hand_qty INTEGER NOT NULL,
                    reserved_qty INTEGER NOT NULL,
                    unit_target_cost_usd REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS supplier_quotes (
                    vendor_id TEXT NOT NULL,
                    vendor_name TEXT NOT NULL,
                    sku TEXT NOT NULL,
                    unit_price_usd REAL NOT NULL,
                    lead_time_days INTEGER NOT NULL,
                    on_time_rate REAL NOT NULL,
                    approved_vendor INTEGER NOT NULL,
                    PRIMARY KEY (vendor_id, sku)
                );
                CREATE TABLE IF NOT EXISTS purchase_orders (
                    req_id TEXT PRIMARY KEY,
                    po_number TEXT,
                    sku TEXT NOT NULL,
                    status TEXT NOT NULL,
                    selected_vendor_id TEXT,
                    ordered_qty INTEGER NOT NULL,
                    unit_price_usd REAL NOT NULL,
                    total_po_usd REAL NOT NULL,
                    decision_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    ref_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.commit()
        finally:
            self._close(conn)

    def reset(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                DELETE FROM inventory;
                DELETE FROM supplier_quotes;
                DELETE FROM purchase_orders;
                DELETE FROM audit_events;
                """
            )
            conn.commit()
        finally:
            self._close(conn)

    def upsert_inventory(self, items: list[InventoryItem]) -> None:
        conn = self._connect()
        try:
            conn.executemany(
                """
                INSERT INTO inventory (
                    sku, item_name, on_hand_qty, reserved_qty, unit_target_cost_usd
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(sku) DO UPDATE SET
                    on_hand_qty=excluded.on_hand_qty,
                    reserved_qty=excluded.reserved_qty,
                    unit_target_cost_usd=excluded.unit_target_cost_usd
                """,
                [
                    (i.sku, i.item_name, i.on_hand_qty, i.reserved_qty, i.unit_target_cost_usd)
                    for i in items
                ],
            )
            conn.commit()
        finally:
            self._close(conn)

    def upsert_quotes(self, quotes: list[SupplierQuote]) -> None:
        conn = self._connect()
        try:
            conn.executemany(
                """
                INSERT INTO supplier_quotes (
                    vendor_id, vendor_name, sku, unit_price_usd,
                    lead_time_days, on_time_rate, approved_vendor
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(vendor_id, sku) DO UPDATE SET
                    unit_price_usd=excluded.unit_price_usd,
                    lead_time_days=excluded.lead_time_days,
                    on_time_rate=excluded.on_time_rate,
                    approved_vendor=excluded.approved_vendor
                """,
                [
                    (
                        q.vendor_id,
                        q.vendor_name,
                        q.sku,
                        q.unit_price_usd,
                        q.lead_time_days,
                        q.on_time_rate,
                        int(q.approved_vendor),
                    )
                    for q in quotes
                ],
            )
            conn.commit()
        finally:
            self._close(conn)

    def get_inventory(self, sku: str) -> InventoryItem | None:
        conn = self._connect()
        try:
            r = conn.execute("SELECT * FROM inventory WHERE sku = ?", (sku,)).fetchone()
            if r is None:
                return None
            return InventoryItem(
                sku=r["sku"],
                item_name=r["item_name"],
                on_hand_qty=r["on_hand_qty"],
                reserved_qty=r["reserved_qty"],
                unit_target_cost_usd=r["unit_target_cost_usd"],
            )
        finally:
            self._close(conn)

    def list_quotes_for_sku(self, sku: str) -> list[SupplierQuote]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM supplier_quotes WHERE sku = ?", (sku,)).fetchall()
            return [
                SupplierQuote(
                    vendor_id=r["vendor_id"],
                    vendor_name=r["vendor_name"],
                    sku=r["sku"],
                    unit_price_usd=r["unit_price_usd"],
                    lead_time_days=r["lead_time_days"],
                    on_time_rate=r["on_time_rate"],
                    approved_vendor=bool(r["approved_vendor"]),
                )
                for r in rows
            ]
        finally:
            self._close(conn)

    def list_inventory(self) -> list[InventoryItem]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM inventory ORDER BY sku").fetchall()
            return [
                InventoryItem(
                    sku=r["sku"],
                    item_name=r["item_name"],
                    on_hand_qty=r["on_hand_qty"],
                    reserved_qty=r["reserved_qty"],
                    unit_target_cost_usd=r["unit_target_cost_usd"],
                )
                for r in rows
            ]
        finally:
            self._close(conn)

    def get_po_by_req(self, req_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            r = conn.execute(
                "SELECT * FROM purchase_orders WHERE req_id = ?", (req_id,)
            ).fetchone()
            return json.loads(r["decision_json"]) if r else None
        finally:
            self._close(conn)

    def get_po_by_number(self, po_number: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            r = conn.execute(
                "SELECT * FROM purchase_orders WHERE po_number = ?", (po_number,)
            ).fetchone()
            return dict(r) if r else None
        finally:
            self._close(conn)

    def save_po_decision(
        self,
        req_id: str,
        po_number: str | None,
        sku: str,
        status: str,
        selected_vendor_id: str | None,
        ordered_qty: int,
        unit_price_usd: float,
        total_po_usd: float,
        decision_dict: dict[str, Any],
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO purchase_orders (
                    req_id, po_number, sku, status, selected_vendor_id,
                    ordered_qty, unit_price_usd, total_po_usd, decision_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(req_id) DO UPDATE SET
                    po_number=excluded.po_number,
                    status=excluded.status,
                    decision_json=excluded.decision_json
                """,
                (
                    req_id,
                    po_number,
                    sku,
                    status,
                    selected_vendor_id,
                    ordered_qty,
                    unit_price_usd,
                    total_po_usd,
                    json.dumps(decision_dict),
                    utc_now_iso(),
                ),
            )
            conn.commit()
        finally:
            self._close(conn)

    def append_audit_event(
        self, ref_id: str, event_type: str, actor: str, payload: dict[str, Any]
    ) -> str:
        conn = self._connect()
        try:
            last = conn.execute(
                "SELECT event_hash FROM audit_events ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            prev_hash = last["event_hash"] if last else "GENESIS_0000000000"
            created_at = utc_now_iso()
            payload_json = json.dumps(payload, sort_keys=True)
            raw = f"{prev_hash}|{ref_id}|{event_type}|{actor}|{payload_json}|{created_at}"
            event_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            conn.execute(
                """
                INSERT INTO audit_events (
                    ref_id, event_type, actor, payload_json, prev_hash, event_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ref_id, event_type, actor, payload_json, prev_hash, event_hash, created_at),
            )
            conn.commit()
            return event_hash
        finally:
            self._close(conn)

    def verify_audit_chain(self) -> bool:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM audit_events ORDER BY seq ASC").fetchall()
            expected_prev = "GENESIS_0000000000"
            for r in rows:
                if r["prev_hash"] != expected_prev:
                    return False
                raw = (
                    f"{r['prev_hash']}|{r['ref_id']}|{r['event_type']}|"
                    f"{r['actor']}|{r['payload_json']}|{r['created_at']}"
                )
                if hashlib.sha256(raw.encode("utf-8")).hexdigest() != r["event_hash"]:
                    return False
                expected_prev = r["event_hash"]
            return True
        finally:
            self._close(conn)

    def list_audit_events(self, limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM audit_events ORDER BY seq DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            self._close(conn)
