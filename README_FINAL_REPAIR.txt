OPTISTOCK — BUSINESS DATA INTEGRATION REPAIR
============================================

This is a source overlay for the supplied OptiStock project. Extract it into
the existing project root. It keeps the existing UI, API routes, tenant model
and HistGradientBoostingRegressor forecasting implementation.

INSTALL
-------
1. Stop FastAPI and Vite.
2. Extract this ZIP directly into:
   C:\Users\cold moon\Desktop\Optistock
3. Allow the source files to be overwritten.
4. Do NOT delete or replace data\optistock.db, data\uploads, or frontend\.env.local.
5. Do not apply older repair ZIPs after this overlay.

BACKEND — PowerShell
--------------------
  cd "C:\Users\cold moon\Desktop\Optistock"
  .\.venv\Scripts\Activate.ps1
  python -m pip install -r requirements.txt
  python -m uvicorn api.main:app --reload --port 8000

FRONTEND — second PowerShell window
-----------------------------------
  cd "C:\Users\cold moon\Desktop\Optistock\frontend"
  npm install
  npm run dev

Keep frontend\.env.local configured as:
  VITE_API_BASE_URL=http://localhost:8000/api
  VITE_USE_MOCK=false
  VITE_MAX_UPLOAD_MB=200

Open http://localhost:5173/upload and upload the 16 business files as a NEW
batch. Old discovery results are snapshots and are not rewritten by new code.

WHAT THIS REPAIR CONNECTS
-------------------------

1. Upload understanding and cleaning
   - Profiles all non-empty values in each column; validated heading aliases
     are weak hints only and must pass complete-column type/value checks.
   - Recognizes separate product catalogue, inventory, pricing history, order
     headers, order lines, customers, suppliers, product-supplier links,
     locations, promotions, purchase orders, purchase-order lines, receipts,
     returns and stock movement ledgers.
   - Gives known fields their proper meaning (for example location_id is a
     branch key, unit_cost is cost, selling_price is price, and brand is not a
     product category). Unknown columns stay preserved.
   - Normalizes Unicode and whitespace in the working copy. Originals are
     never rewritten. Currency symbols, separators and parenthesized negative
     values are handled during numeric parsing.
   - ISO YYYY-MM-DD dates are parsed without day/month ambiguity. Truly
     ambiguous non-ISO dates still require a choice. Malformed date cells are
     excluded row-by-row rather than aborting the whole batch.

2. Relationship safety
   - Relationship candidates are restricted to meaningful entity keys and
     direct links to canonical product, supplier, customer and location
     dimensions. Redundant cross-fact joins and price/quantity/city false joins
     are filtered out.
   - Full-column overlap, zero-padded IDs, case/whitespace normalization and
     join cardinality are checked. A join is revalidated before integration.
   - Relationship suggestions still require explicit approval. No file is
     silently joined, and joins that could multiply rows are rejected.

3. Sales, product and inventory integration
   - Order headers and order lines are connected using approved order IDs;
     order lines are connected to the product catalogue using approved product
     IDs. The sales series and inventory snapshot use the same canonical
     product family, preventing dead-stock and forecast product mismatches.
   - Separate inventory files are supported. Product catalogue cost/price
     values can fill missing inventory cost/price values, but do not overwrite
     values already present in the inventory snapshot.
   - Text location IDs such as LOC-IN-015 and numeric IDs such as 1016 map to
     stable internal branch IDs across the batch.
   - Current stock is taken from the inventory snapshot. Historical stock
     movements are recorded for audit/history and are NOT replayed on top of
     the snapshot, avoiding double-counted stock.

4. Supplier, purchasing and delivery integration
   - Supplier masters and product-supplier links are stored per business.
   - A uniquely marked primary supplier supplies the inventory lead time and
     minimum order quantity. If there is no single primary supplier, OptiStock
     does not guess which supplier should control replenishment.
   - Purchase orders and receipts are linked only through approved keys.
     Receipt dates/statuses produce supplier delivery counts, average actual
     lead time, lead-time variation and on-time rate when the source contains
     enough evidence. No supplier reliability score is fabricated.
   - Reorder quantities respect supplier minimum order quantity and product
     pack size when those values are supplied.

5. Pricing, returns and other records
   - Latest reviewed pricing-history values fill missing inventory price/cost
     fields only. Existing snapshot price/cost values remain authoritative.
   - Stock movement events are imported as historical audit entries. If a
     stock-movement ledger is absent, restockable return rows can be recorded
     as historical stock-in events; the current stock snapshot is not changed.
   - Promotions and other unsupported descriptive records remain preserved.
     They are not silently joined into the ML training data.

6. Existing application modules
   - Forecasting keeps the existing HistGradientBoostingRegressor and its
     chronological evaluation path; it is not replaced with an average-only
     model or a baseline.
   - Inventory risk, reorder recommendations, dead-stock analysis, pricing
     recommendations and What-if scenarios use the authenticated business's
     integrated product/location data.
   - Supplier Risk displays receipt-backed delivery metrics when receipts are
     available and approved. Missing delivery history remains unavailable.
   - Dashboard KPIs are business-scoped. Stockout, overstock and dead-stock
     alerts are refreshed from the current business calculations and shown on
     the dashboard.
   - Existing sidebar, routes, tenant boundaries, role permissions and page
     styling are retained.

VALIDATION PERFORMED
--------------------
- `python tests/test_value_only_discovery.py` passed. It covers a Favorita-like
  value-only fallback, a representative 16-file Indian retail schema, top
  file-role selection, field meanings, reduced/relevant relationship candidates,
  city false-join exclusion, ISO and malformed dates, mixed location IDs,
  source-preserving cleaning and cardinality validation.
- `python -m pytest -q tests` passed (2 regression suites). The integration
  regression exercises order/product joins, separate inventory snapshots,
  primary supplier and MOQ propagation, receipt-backed delivery metrics,
  preservation of current inventory prices and historical movement import.
- `python -m compileall -q api src tests` passed.
- FastAPI imported and registered 53 routes with a test-only password utility
  stub because this Linux repair environment did not have the project's
  declared pwdlib dependency installed. The project requirements include it.
- Babel parser syntax validation passed for all 62 frontend JS/JSX files.
- A Vite production build could not be run here: the supplied dependency
  archive does not contain a usable Linux Rollup binary. Run `npm install`
  on the Windows project machine before starting Vite.

IMPORTANT TEST LIMIT
-------------------
The actual 81,520-row upload folder shown in the screenshot was not present as
local files in this repair environment. The 16-file discovery test and the
end-to-end integration regression use representative synthetic data with the
same table/column structure; they are not a claim that the exact uploaded CSVs
have been run through this build. After installing this overlay, upload those
same 16 files as a new batch. Any unsupported or missing business field stays
unknown instead of being fabricated.
