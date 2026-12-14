# OptiStock — Audit, Corrections and Test Report

Date: 14 December 2026. Scope: the complete project in `OptiStock_Complete.zip`
(FastAPI backend, React/Vite frontend, discovery/mapping engine, ML pipeline).

The core concept, the sidebar, the page designs and the
`HistGradientBoostingRegressor` model are preserved. Nothing was replaced by
mock data or a static formula.

---

## 1. Important errors found and their root causes

| # | Symptom | Root cause | Fix |
|---|---|---|---|
| 1 | Forecasting failed outright for any business with **more than 255 products** | `HistGradientBoostingRegressor` rejects categorical features with cardinality > 255; `family_code` was always declared categorical | Categorical encoding only when ≤ 255 values, otherwise ordinal codes (valid for trees). `src/forecasting/model.py` |
| 2 | Forecasts biased upward and WAPE misleading for transaction-style uploads | Days with no sale had **no row**, so the model trained and was scored only on days when something sold | Daily zero-filling per store/product from its first record to the last date (`prepare_business_data`) |
| 3 | Any upload containing **returns** (negative quantities) was rejected at processing (`Negative sales values found`) | Hard rejection in `process_dataset` and `build_mapped_sales_frame` | Returns are kept, netted against same-day sales; a negative daily net becomes zero demand; counts reported |
| 4 | Every page **retrained the model** on each request (two fits per call), with different horizons, so Dashboard, Inventory Risk, Reorder and What-If could disagree | No shared forecast; each endpoint called `forecast_business()` itself | New `api/forecast_service.py`: one stored `ForecastRun` per processed dataset, reused by every module |
| 5 | Performance page retrained on every load and the "latest evaluation" was never stored | Same as 4 | Evaluation, per-row test predictions, feature importance and data-quality report stored in `forecast_runs` |
| 6 | Short codes such as `M1`, `T4` were detected as **dates** → wrong file roles (stock-movement ledgers, store tables) | pandas' mixed-format parser accepts them as times | Strict calendar-date shape check before date classification (`data_discovery.date_shape_rate`). Fixed the 2 failing pre-existing tests |
| 7 | Common headings (`Qty Sold`, `Outlet Code`, `Item SKU`, `Unit Selling Price`, `On Hand`, `netSales`…) were not recognised | Header hints matched exact names only | Token-based heading interpreter (`_token_fields`), still validated against the complete column's values |
| 8 | A flat sales export with stock/price columns was classified as **inventory**, not sales history | No semantic sales-history signature | Signature: date + product + sold quantity/revenue (and no order key) → `sales_history` |
| 9 | `product_suppliers → suppliers` relationship never proposed → supplier lead time/MOQ never reached inventory | A foreign key with few values (3 suppliers) also looks like a "category" and was excluded from join keys | A validated key meaning ranked first now wins over the category guess |
| 10 | Numeric store IDs `1, 2` (or a single store `1`) not recognised as store keys | Key check required ≥ 2-character codes; a constant `1` column was typed boolean | Positive integers accepted as store keys |
| 11 | **Processing crashed (HTTP 500)** whenever the user left "City" empty | `DatasetBatch.city = NULL` copied into the NOT NULL `uploads.city` of the generated processed dataset | Default `"Multiple"`; failure now logged. Found by the browser test |
| 12 | Frontend showed **mock data in production** when `VITE_USE_MOCK` was not set, and any path missing from a hard-coded list silently went to mocks | `USE_MOCK` defaulted to `true`; `REAL_API_PATHS` allow-list | Mock mode is opt-in; all requests go to the real API when it is off |
| 13 | Invited users (role `staff`) saw an **empty sidebar** and could do nothing; invitations could never be accepted | Backend role `staff` vs frontend role `viewer`; no accept endpoint | Roles unified to owner/manager/viewer (existing `staff` rows migrated); `GET /auth/invitation/{token}`, `POST /auth/accept-invite`, `AcceptInvitePage` |
| 14 | Users page could not load or update users | Page expected `{items, user_id, is_active, last_login_at}`; API returned `{users:[{id}]}`; no deactivate support | Paginated contract, `is_active`, `last_login_at`, PATCH role/active; deactivated users are rejected at login and on every request |
| 15 | Viewers could upload/process data and change business assumptions | No server-side role checks on those routes | `require_writer` / `require_roles` on all mutating routes |
| 16 | Explainability always returned "no factors" | Endpoint returned `top_factors: []` | Local occlusion attribution with the stored trained model + held-out permutation importance |
| 17 | Hard-coded `confidence_level: "low"` on every risk/reorder row | Placeholder value | Confidence from each series' WAPE on the hold-out window |
| 18 | Dashboard defaulted to "first store × first product", often a combination never sold → 404 | Independent defaults | Dashboard shows the whole business by default; other pages default to the highest-volume real series |
| 19 | Text store codes displayed as internal hashes (e.g. "Store 1400856299") | Labels dropped during processing | `store_label` kept in processed data; filters, tables, alerts and explanations show `OUT-MUM-01` etc. |
| 20 | Alerts covered only stockout/overstock/dead stock and were refreshed only when particular pages happened to be opened | Alert logic duplicated across three endpoints | One `refresh_business_intelligence()`: stockout, overstock, dead stock, unusual demand change, pricing opportunity, pending reorders, data/forecast problems; evidence-based activation/deactivation |
| 21 | Forecasts dated months in the past were labelled "next 14 days" without warning | No data-freshness check (promised in README) | Freshness block + warning when the newest record is > 14 days old |
| 22 | Not deployable: SQLite path, secret, CORS hard-coded; `PRAGMA` migrations (SQLite-only); root `main.py` was an old conflicting server that crashed without Favorita files | Configuration in code | `api/config.py` (env vars), dialect-agnostic additive migrations, production guards, root `main.py` is a shim |
| 23 | Holiday card said "No holidays in this window" | Holidays are never supplied for businesses | Honest message: no holiday calendar connected |
| 25 | **"Inventory item not found" in What-If; lead times and costs missing; stock items "without sales history"** when a flat sales file came with a separate product catalogue and stock file | Sales were keyed by product ID, while the catalogue path created a second inventory set keyed by product name: two inventory rows per item, forecasts on one, suppliers/costs on the other | Sales families now use the approved catalogue identity; inventory synced once through the catalogue relationship; catalogue cost/price/pack size fill missing stock-file values (`catalogue_product_maps`) |
| 26 | Stock never matched sales when store IDs were text codes (e.g. `ST-MUM-01`) and came from different files | Two different hash functions turned text store codes into internal numbers (sales mapping vs inventory/relationship code) | One canonical conversion (`_canonical_location_ids`) everywhere |
| 24 | Pricing page claimed demand changes use an "assumed price sensitivity" | No elasticity model exists | Notice states that elasticity is not estimated; nothing is claimed |

---

## 2. Files changed and why

### Backend
| File | Change |
|---|---|
| `api/config.py` (new) | All deployment settings from environment variables; production safety checks |
| `api/forecast_service.py` (new) | Shared, persisted forecast runs; slicing helpers; per-forecast explanation; run pruning |
| `api/main.py` | Config-driven CORS, health with DB check, legacy Favorita demo disabled by default, generic 500 handler, startup table creation |
| `api/saas.py` | Env config, `ensure_columns` migrations (SQLite/PostgreSQL), user `is_active`/`last_login_at`, role helpers, write-role enforcement, returns accepted, store labels, NULL-city fix, new dashboard/filters/forecast endpoints, data freshness |
| `api/intelligence.py` | Shared forecast for risk/reorder/what-if, canonical inventory horizon, confidence per series, explain endpoint, users/invitations API, accept-invite, role checks, alert refresh on read |
| `api/business_metrics.py` | `refresh_business_intelligence()` (metrics + all alert types), metrics endpoint, stored performance endpoint |
| `api/data_discovery.py` | Date-shape guard, token heading interpreter, flat sales-history signature, key-eligibility fix, small-integer store keys, promotion hints |
| `api/discovery_routes.py` | Write-role enforcement |
| `api/relationship_integration.py` | Per-business output folder, returns kept, store labels, NULL-city fix |
| `src/forecasting/business.py` | Rewritten pipeline: validation, net returns, frequency check, zero-fill, extended leakage-safe features, evaluation rows, prediction bands, permutation importance, data-quality report |
| `src/forecasting/model.py` | Same HGBR; cardinality-safe categorical mask; optional features only when valid |
| `src/features/build.py` | Extra lag features (`roll_mean_7`, `dow_mean_4w`, `lag_364`), all ≥ 16 days old |
| `main.py` | Shim to `api.main:app` (old standalone server removed) |
| `make_forecasts.py` | `store_code` feature for the legacy notebook script |
| `requirements.txt`, `requirements-dev.txt` | Tested version ranges, joblib, PostgreSQL driver; test tools |
| `.env.example`, `.python-version`, `Procfile`, `Dockerfile`, `.dockerignore`, `render.yaml` (new) | Deployment |
| `.gitignore` | Never commit data, DBs, models, `.env`, `node_modules`, `dist` |
| `README_FINAL_REPAIR.txt` (removed) | Out-of-date Windows overlay notes with test claims that did not hold |

### Frontend
| File | Change |
|---|---|
| `src/config.js` | Mock mode opt-in; model-request timeout |
| `src/api/client.js` | Real API for every path when not mocking; public invite routes; error messages from nested details; upload timeout |
| `src/api/endpoints.js` | Longer timeouts for model-backed calls; dashboard uses business-wide or selected forecast; invite endpoints |
| `src/context/AppDataContext.jsx`, `FiltersContext.jsx` | Store labels, default highest-volume series |
| `src/components/FilterBar.jsx`, `DataTable.jsx`, `ExplainDrawer.jsx`, `PageHeader.jsx` | Store labels; "why unavailable" notices from the API; global importance; neutral warning title |
| `src/pages/DashboardPage.jsx` | Whole-business default, unit of measure, stock KPI, freshness warning, clear empty states |
| `src/pages/ForecastPage.jsx`, `PerformancePage.jsx` | Store labels, units, honest holiday text; feature importance + data-quality panels |
| `src/pages/Inventory/Reorder/DeadStock/Pricing/WhatIf/AlertsPage.jsx` | Store labels; new alert types routed; truthful pricing notice |
| `src/pages/UsersPage.jsx`, `src/pages/AcceptInvitePage.jsx` (new), `src/App.jsx`, `src/auth/AuthContext.jsx` | Working team management and invitation acceptance |
| `src/utils/constants.js` | New alert types |
| `.env.example`, `public/_redirects`, `vercel.json` (new) | Env template, SPA rewrites for static hosting |

### Tests
| File | Purpose |
|---|---|
| `tests/sample_datasets.py` (new) | Six differently-shaped synthetic business datasets |
| `tests/test_e2e_api.py` (new) | Full API flow for every module, isolation, roles, invitations, 2-year demo business |
| `tests/generate_demo_business.py` (new) | Generates the realistic 2-year, 6-file demo dataset |
| `tests/test_*` (existing) | Unchanged; now pass |

---

## 3. Database schema and key relationships

All business tables carry `business_id → businesses.id`; every query filters on
the authenticated user's `business_id` (tenant isolation verified by tests).

| Table | Key columns |
|---|---|
| `businesses` | `id` PK, name, country_code |
| `users` | `id` PK, `business_id` FK, email (unique), role (owner/manager/viewer), is_active, last_login_at |
| `user_invitations` | `id` PK, `business_id` FK, email, role, `invitation_token` UNIQUE, status |
| `dataset_batches` | `id` PK, `business_id` FK, `user_id` FK, status (uploaded/mapped/processed) |
| `uploads` | `id` PK, `business_id` FK, `user_id` FK, `dataset_id` (→ batch), file_role, original_path, mapped_path, status |
| `inventory` | `id` PK, `business_id` FK, **natural key (business_id, store_nbr, family)**, current_stock, unit_cost, selling_price, lead_time_days, pack_size, minimum_order_quantity, supplier_name |
| `stock_movements` | `id` PK, `business_id` FK, `inventory_id` FK → inventory |
| `forecast_runs` (new) | `id` PK, `business_id` FK, `upload_id` FK → processed upload, data_signature, model_version, status, evaluation/forecast JSON |
| `reorder_recommendations` | `id` PK, `business_id` FK, `inventory_id` FK, quantities, status |
| `pricing_recommendations` | `id` PK, `business_id` FK, `inventory_id` FK, prices, margins, status |
| `business_alerts` | `id` PK, `business_id` FK, **UNIQUE(business_id, alert_key)**, type, severity, store_nbr, family, is_active, is_read |
| `business_suppliers` | `id` PK, `business_id` FK, name, contact, delivery metrics |
| `business_supplier_products` | `id` PK, `business_id` FK, `supplier_id` FK → business_suppliers, product_id, **UNIQUE(business_id, supplier_id, product_id)** |
| `business_assumptions` | `id` PK, `business_id` FK UNIQUE |

Canonical internal identity used across sales, inventory, forecasts and
recommendations: **(business_id, store_nbr, family)**.
`store_nbr` is the source number when the store key is numeric, otherwise a
stable hash of the source code (the original code is kept as `store_label`).
`family` is the product name when names are unique in the catalogue, otherwise
the product ID.

Migrations are additive only (`ensure_columns`): an existing database is
upgraded in place on startup; no table is dropped and no row deleted. Verified
on a database created by the original code (`staff` users became `viewer`).

---

## 4. Dynamic column detection and mapping

1. **Profile every column** (all non-empty values, not a sample): inferred type
   (date / datetime / integer / number / identifier / text / boolean), numeric
   and date rates, uniqueness, missing values, examples.
2. **Value evidence**: dates must have a real calendar shape; repeated bounded
   text → category; high-cardinality codes → identifier; broad non-negative
   numbers → generic sales measure (units vs revenue left open).
3. **Heading evidence** (weak hint): exact aliases (`onhand`, `storeid`…) or the
   token interpreter (`Qty Sold` → quantity sold, `Outlet Code` → store ID,
   `Item SKU` → product ID, `Unit Selling Price` → unit price, `netSales` →
   revenue). A hint is accepted **only if the complete column passes the
   field's type/value check** (e.g. ≥ 90 % real dates, ≥ 95 % numeric).
4. **File role** from the combination of validated meanings (sales history,
   inventory, products, orders, order lines, suppliers, product–supplier
   links, purchase orders, receipts, returns, stock movements, store info…).
5. **Relationships** are proposed only between identifier columns, using the
   complete value sets, key uniqueness and coverage; city/price/quantity/
   category overlaps are excluded. Joins that could multiply rows are refused
   (`many_to_one` validation and full-coverage checks at processing time).
6. **User review**: the Upload page shows every column with its suggested
   meaning; anything uncertain stays "Unknown — retain without using" until the
   user chooses. The API refuses to guess in three cases and asks instead:
   ambiguous day/month dates, a generic "sales" column (units or revenue?), and
   a file without a store column (confirm single location).
7. The original file is never modified. Mapping decisions are stored in a
   sidecar JSON per upload (original column name ↔ canonical field).

---

## 5. How sales data reaches the ML model

```
Upload (CSV/XLSX/XLS/JSON/TSV, one file or a folder)
 → discovery (column meanings, roles, relationships)
 → user confirmation (mapping, date format, units/revenue, single location)
 → staging: canonical columns date, store_nbr, family, sales, sales_measure (+ price, cost, pack size, promotion, stock, store_label)
   • flat sales file: mapped directly
   • normalized tables: order lines ⋈ orders (order ID) ⋈ products (product ID), approved and cardinality-checked
 → processing: daily aggregation per (date, store, product); returns netted; stock snapshot → inventory table
 → forecast run (first request after processing, then reused):
   prepare_business_data   validation, frequency check (weekly/monthly refused with a clear message),
                           ≥ 60 calendar days and ≥ 20 days with records, zero-fill missing days
   build_business_features calendar, lag_21, lag_28, roll_mean_28, roll_mean_7, dow_mean_4w, lag_364*,
                           price, price ratio, cost, pack size, category* (*only when present and varying)
   evaluation              train on all days before the last 16; test on the last 16 (no leakage: every
                           history feature is ≥ 16 days old); MAE, WAPE for model and baseline
                           (trailing 28-day mean known 16 days earlier), improvement %, band coverage
   final model             retrained on all known days; 28-day forecast with 10–90 % residual band
 → API: /business/forecast, /business/performance, /inventory/risk, /reorder/recommendations,
        /what-if, /explain, /business/metrics, /alerts
```

Revenue is never treated as units. A revenue-only dataset gets a revenue
forecast; stock calculations (risk, reorder, dead stock, what-if) explain that
a quantity column is required. There is no fallback to Favorita or sample data
for a business.

---

## 6. How each module gets real data

| Module | Endpoint(s) | Source |
|---|---|---|
| Dashboard | `/business/dashboard`, `/business/forecast`, `/business/metrics`, `/alerts` | Processed sales, inventory table, shared forecast run, refreshed alerts |
| Forecast | `/business/forecast` | Forecast run sliced by store/product/horizon; per-series hold-out metrics |
| Inventory Risk | `/inventory/risk` | Inventory × forecast over one canonical horizon (max(16, lead + safety), ≤ 28) |
| Reorder | `/reorder/recommendations`, `POST /reorder/{id}/decision` | Same risk calculation + MOQ/pack size; decisions persisted |
| Dynamic Pricing | `/pricing/recommendations`, `POST /pricing/{id}/decision` | Actual unit cost, selling price, target margin, max change; "applied" updates the inventory price |
| What-If | `POST /what-if` | Forecast run for the chosen series + inventory + user scenario |
| Dead Stock | `/dead-stock` | Full sales history vs current stock (≥ 30 days without a sale) |
| Suppliers | `/suppliers` | Supplier master, product links, receipt-based delivery metrics when supplied |
| Alerts | `/alerts`, `POST /alerts/{id}/read` | `refresh_business_intelligence()` from all of the above |
| Performance | `/business/performance` | Stored evaluation of the latest run (no retraining) |
| Explainability | `/explain` | Stored model + feature rows: local attribution; held-out permutation importance |
| Assumptions/Settings | `/assumptions` (GET/PUT) | Per-business settings (owner/manager can edit) |
| Users | `/users`, `/users/invite`, `PATCH /users/{id}`, `/auth/accept-invite` | Users and invitations of this business |
| Uploads | `/upload/folder`, `/upload/dataset/{id}/discover|confirm|process` | Discovery engine + integration |

Dashboard stockout KPI and the Inventory Risk page now use the same run and
horizon; the E2E test asserts they are equal.

---

## 7. Test results (run in this environment, 14 Dec 2026)

| Check | Result |
|---|---|
| `python -m pytest tests` (7 existing + 8 new end-to-end) on SQLite | **15 passed** |
| Same suite with pandas 2.2.3 / numpy 2.1.3 / scikit-learn 1.5.2 (before the demo test was added) | 14 passed |
| End-to-end suite on **PostgreSQL 16** | **8 passed** |
| Browser test with the 2-year demo business (6 files) incl. What-If | No errors |
| Upgrade of a database created by the original code | Passed (data kept, roles migrated, columns added) |
| Frontend production build (`vite build`) | Passed |
| Browser test (Chrome, Playwright): register → upload → review → day-first dates → process → Dashboard, Forecast, Inventory, Reorder, Dead stock, Pricing, Suppliers, Alerts, Performance, What-if, Settings, Users, explanation drawer | **No console errors, no page errors, no HTTP 5xx** |
| Mobile viewport (390 px) dashboard | Renders, no horizontal overflow |
| Production mode with default secret/localhost CORS | Refuses to start (as intended) |
| Production start command with PostgreSQL URL (`postgres://…`) | Starts; health OK; `/docs` hidden; foreign origins rejected by CORS |

Datasets covered (all synthetic, generated by `tests/sample_datasets.py`):
1. Flat POS export with odd headings, text outlet codes, DD/MM/YYYY dates, returns, missing zero-sale days, on-hand stock, a dead-stock item.
2. Normalized tables: orders, order lines, product catalogue, stock per branch, suppliers, product–supplier links.
3. Revenue-only daily file.
4. Favorita-shaped file (generic `sales` column needs units/revenue confirmation).
5. Inventory-only snapshot.
6. Weekly data (correctly refused for daily forecasting with an explanation).
7. **Two-year demo business** (`tests/generate_demo_business.py`): 5 stores, 40 products, 123k sales lines, catalogue, stock, suppliers, product–supplier links. Result: WAPE 40.2 % vs baseline 59.9 % (33 % better); 52 stockout-risk, 25 overstock, 5 dead-stock items; 44 reorders, 55 pricing suggestions; What-If works for every item.

Example measured accuracy (synthetic data, 16-day hold-out): Favorita-shaped
WAPE 13.9 % vs baseline 16.2 % (14 % better); POS export 33.9 % vs 34.8 %;
the sparse normalized dataset ≈ baseline (intermittent demand). Figures for
real business data will differ.

## 8. Remaining limitations (stated plainly)

* Your real 16-file / 81,520-row dataset was **not** available here; all tests
  use synthetic data with comparable structures. Upload your files as a new
  batch after installing this version.
* Old processed datasets keep their old staged files; reprocess (or upload
  again) to get store labels and the corrected processing.
* Uploaded files live on the server's disk (`OPTISTOCK_DATA_DIR`). Hosting needs
  a **persistent disk/volume**; object storage (S3) is not implemented.
* Absolute file paths are stored in the database; do not copy a local Windows
  database to a Linux server — start production with a fresh database.
* Forecast days 17–28 are flagged as indicative (beyond the evaluated window).
* No holiday calendar, price elasticity, or email delivery of invitations
  (the owner copies an invitation link).
* The first request after processing trains the model synchronously (seconds
  for tens of thousands of rows, minutes for millions); later requests reuse it.
* Supplier on-time metrics require receipt history with dates.
* The frontend bundle is ~710 kB (works; code-splitting is a possible later improvement).

---

## 9. Second round (14 Dec 2026, evening): model quality, stale data, speed

| # | Problem reported / found | Root cause | Fix |
|---|---|---|---|
| 27 | Model no better than the baseline on sparse data (WAPE 167 % vs 165.7 %) | The original "slow-mover rule" replaced the ML prediction by the 28-day average whenever that average was < 1 unit/day, i.e. for almost every product in a sparse business, so the model *was* the baseline | Rule kept only if validation shows it helps; Poisson-loss HGBR configurations; configuration chosen on a validation window before the test window (never on the test) by daily **and** 16-day accuracy |
| 28 | Forecasts used information up to 16 days old only | All history features were shifted 16 days | Forecast-origin features: demand levels as of the forecast start (7/28/91-day means, sale frequency, same weekday, product-across-stores and store levels) plus "days ahead"; lag features that would not exist at forecast time are hidden in training and prediction alike (no leakage) |
| 29 | Daily WAPE misread for slow-moving items | With ~0.3 units/day even a perfect demand-rate forecast scores ~110–120 % daily WAPE | Performance page also reports the 16-day demand error per product/store (what reordering depends on) and the "noise floor" (best achievable daily WAPE) |
| 30 | Old data forecast "the next days" from months ago | Forecast always started after the last record | Two options: **from the last record** (accuracy measured) or **from today** (gap days shown as model estimates), plus **Forecast until** date; dashboard and stock calculations start from today when the data is stale; newer sales can be **appended** to the history |
| 31 | Dashboard risk cards stuck on "Loading…" | Metrics refresh 8 s and repeated by the alerts call; dead-stock check scanned all sales per item; one DB query per item | Vectorised dead stock and risk, batched recommendation/alert loading, background model training right after processing: refresh 8 s → 0.4 s |
| 32 | What-If "Inventory item not found" | Product without a stock record (and the duplicate-identity bug #25) | Demand/revenue/profit still simulated; stock results marked unavailable with an explanation |
| 33 | No Inventory page although the brief lists one | Backend endpoints existed without a screen | Inventory page: **Stock on hand** tab (search, adjust stock, add item) next to the risk tabs |
| 34 | Business-wide forecast band absurdly wide | Per-series bands were summed | Independent-error combination |
| 35 | Upload history not visible | — | Upload history table on the Upload page |

Measured on synthetic data (16-day hold-out, after the fixes):

| Dataset | Daily WAPE model / baseline / floor | 16-day total WAPE model / baseline |
|---|---|---|
| Sparse 62 days (like the reported business) | 127 % / 132 % / 118 % | 41 % / 47 % |
| Sparse 1 year | 113 % / 114 % / 109 % | 31 % / 38 % |
| Two-year demo business | 39 % / 52 % / 37 % | 11 % / 34 % |
| Favorita-shaped | 13 % / 16 % / 11 % | 4 % / 4.5 % |

Tests: 16 passed (SQLite), 9 end-to-end passed on PostgreSQL 16, 16 passed on
pandas 2.2.3 / scikit-learn 1.5.2; browser runs on the demo and on a sparse
stale business with no console errors and no HTTP 5xx. New test cases: Excel
upload, forecast from today on 30-day-old data, appending newer sales, What-If
without a stock record, manual stock adjustment changing risk.

## 10. Supermarket dataset and recent-but-not-current data (14 Dec 2026)

* `tests/generate_supermarket.py`: two-year Indian supermarket chain (5 stores, 68 products,
  dairy/produce/bakery/staples/beverages/snacks/frozen/household/personal care/festive), ending
  yesterday or N days ago. Different column names on purpose (`bill_date`, `store_code`, `sku`,
  `qty_sold`, `mrp`, `on_hand_qty`, `vendor_code`, `link_id` ...).
* Fixed: a product–supplier file whose own key is not named like an ID (`link_id`) was not
  recognised, so lead times/suppliers were missing; `store_format` was mistaken for a store ID.
* Fixed: data 2–14 days old was not flagged, so the dashboard forecast started in the past while
  stock maths started today. Now any gap > 1 day makes the dashboard forecast from today, with
  an information notice; the Forecast page offers "Forecast from today".
* Result with data 10 days old: WAPE 22.5 % vs baseline 31.6 %; 16-day planning error 12.5 % vs
  21.4 %; stock risk and reorder dates start today. Ending yesterday: 20.7 % vs 27.4 %.
* Tests: 17 passed (new: supermarket two years, 10 days old); browser run without errors.
