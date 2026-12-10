# Security & Procurement Controls — VendorLoom

| Control | Implementation | Verification Status |
| :--- | :--- | :--- |
| API key authentication | Constant-time `hmac.compare_digest` check on `/seed`, `/requisitions/process`, `/invoices/match` | Verified (`401` on `/seed` without key) |
| Unapproved vendor exclusion | `select_best_quote` ignores `approved_vendor=False` even when unit price is lowest | Verified (`selected_vendor_id != VND-UNVER`) |
| Dual-control spend ceiling | Requisitions > `auto_approve_limit_usd` halt at `PENDING_FINANCE_APPROVAL` | Verified in `test_approval_gate_api_security_and_tamper` |
| Duplicate PO guard | Replay with identical `req_id` returns `DUPLICATE_SKIPPED` without re-issuing PO | Verified |
| Audit chain integrity | SHA-256 hash chaining fails immediately on direct SQLite modification | Verified |
