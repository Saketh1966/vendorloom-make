# Career & Interview Preparation — VendorLoom

## ATS-Friendly Resume Bullet Points

- Engineered **VendorLoom**, an automated procure-to-pay and 3-way invoice matching platform integrating **Make (Integromat) Scenario Blueprints**, Python 3.12, FastAPI, and SQLite WAL, evaluating 60 requisitions in **39.17 ms** and preventing **\$92,818.76** in excess procurement spend & over-billing.
- Built an inventory-first warehouse headroom checker and multi-vendor quote utility scorer (`price + on_time_rate`), avoiding **\$59,086.32** in redundant stock purchases while enforcing financial approval thresholds (`>$2,500`) and excluding unapproved grey-market brokers.
- Implemented automated **3-Way PO / Goods Receipt / Invoice Matching** catching **100.0%** (`26/26`) of planted over-billing and price-variance frauds (**\$33,732.44** blocked), paired with SHA-256 audit chains and Pytest integration suites.

## 20 Technical Interview Questions & Answers

1. **What is 3-Way Invoice Matching in procurement?** Cross-verifying Purchase Order terms (`ordered_qty`, contracted `unit_price`), Warehouse Goods Receipt (`received_qty`), and Vendor Invoice (`billed_qty`, `billed_price`) before releasing AP payment.
2. **Why exclude unapproved vendors (`approved_vendor=False`) even if their quote is 15% cheaper?** Grey-market brokers carry counterfeit, warranty, and compliance risk (`on_time_rate=0.60`), making naive lowest-price selection dangerous.
3. **How does net-quantity ordering avoid redundant spend?** `available = on_hand - reserved`; if stock partially covers demand, VendorLoom orders only `requested_qty - available` (or `0` when stock suffices cleanly).
4. **Why choose Make for P2P workflows?** Make's visual `BasicRouter`, Webhook modules, and low-friction SaaS ERP connectors let Finance Ops inspect approval branches transparently alongside code-owned blueprints.
5. **How do you balance price vs vendor reliability?** `0.65 * (1 - price / max_price) + 0.35 * on_time_rate` ranks eligible quotes meeting `lead_time <= max_lead_days`.
6. **Why allow a narrow `1.0%` price tolerance (`1.01 * po_price`)?** Minor rounding/FX decimals shouldn't freeze valid invoices, whereas `>1%` price inflation triggers `HOLD_VARIANCE_DETECTED`.
7. **How are duplicate PO creations avoided if a Make webhook retries?** `purchase_orders` keys requisitions by `req_id`; duplicates return `DUPLICATE_SKIPPED`.
8. **How are transient ERP timeout faults mitigated?** Bounded exponential retry loops record `ERP_PO_WRITE_RETRY` audit logs before generating the deterministic `PO-...` number.
9. **How is the finance ceiling (`auto_approve_limit_usd`) enforced?** Orders exceeding the limit without `finance_approved=True` pause at `PENDING_FINANCE_APPROVAL`.
10. **What proves blueprint schema correctness locally?** `validate_make_blueprint` recursively traverses Make's `flow` and `BasicRouter` `routes` validating module presence and webhook triggers.
11. **What stops post-facto tampering with PO or match history?** Linked SHA-256 `audit_events` fail `verify_audit_chain()` immediately upon silent database edits.
12. **How could dynamic inventory decrementing fit in?** Issuing stock on `FULFILLED_FROM_WAREHOUSE` cleanly decrements `on_hand_qty` or bumps `reserved_qty` inside an atomic SQLite transaction.
13. **What happens when no vendor meets `max_lead_days`?** Returns `REJECTED_NO_VALID_QUOTE` cleanly and logs `NO_COMPLIANT_VENDOR_QUOTE` for sourcing escalation.
14. **How is the API authenticated?** Constant-time `X-API-Key` validation via `hmac.compare_digest`.
15. **What were the headline benchmark numbers?** Across 60 requisitions: `$59,086.32` stock spend avoided + `$33,732.44` overcharge blocked = `$92,818.76` saved vs `$56,709.44` naive auto-buy leakage.
16. **How would you handle multi-currency vendor quotes?** Normalize quotes at PO snapshot time via an FX lookup table locked onto the PO currency rate for 3-way match comparison.
17. **What are trade-offs vs Coupa / Ariba?** Enterprise suites handle global tax e-invoicing and supplier networks out of the box, whereas VendorLoom + Make targets agile customizable P2P automation.
18. **How is `make.com` cloud non-execution disclosed?** Explicitly marked unverified without paid Make organization credentials while blueprints and local ERP mocks are tested.
19. **Why use deterministic synthetic catalogs (`seed=42`)?** Ensures exact reproducibility of quote scores, lead times, and variance detection across CI runs.
20. **How does the UI console aid finance analysts?** Streamlit lets operators seed catalogs, test requisitions, inject short-shipment invoices, and inspect live SHA-256 audit events.
