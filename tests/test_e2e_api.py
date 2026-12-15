"""End-to-end API test: every module, several dataset shapes, tenant isolation.

Runs the real FastAPI app against a temporary data folder and SQLite file.
The upload review is simulated exactly like the frontend's initialPlan():
accept confident suggestions, then fill only what a user would have to
confirm in the UI (date format, units-vs-revenue, single location).

    python -m pytest -q tests/test_e2e_api.py -s
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.mkdtemp(prefix="optistock-e2e-")
os.environ["OPTISTOCK_DATA_DIR"] = _TMP
os.environ.setdefault("OPTISTOCK_TEST_DB", "sqlite")
if os.environ.get("OPTISTOCK_TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["OPTISTOCK_TEST_DATABASE_URL"]
else:
    os.environ.pop("DATABASE_URL", None)

from fastapi.testclient import TestClient  # noqa: E402

from api.main import app  # noqa: E402
from tests import sample_datasets as samples  # noqa: E402

SUPPORTED_FIELD_KEYS = {
    "transaction_date", "product_id", "product_name", "category", "product_family", "quantity_sold",
    "revenue", "sales_measure", "store_id", "current_stock", "unit_price", "unit_cost", "supplier_id",
    "supplier_name", "lead_time_days", "pack_size", "discount",
}
PLAN_ROLES = {"sales_history", "inventory", "pricing", "orders", "sales_line_items", "products", "customers",
              "suppliers", "product_supplier", "transactions", "holiday_calendar", "oil_prices", "store_info",
              "promotions", "purchase_orders", "purchase_order_items", "receipts", "returns", "stock_movements"}

client = TestClient(app, raise_server_exceptions=False)
REPORT: list[str] = []


def log(message):
    REPORT.append(message)
    print(message)


def register(email, business):
    response = client.post("/api/auth/register", json={
        "full_name": "Test Owner", "email": email, "password": "Password123!",
        "retailer_name": business, "country_code": "IN",
    })
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def initial_plan(profile):
    """Python port of frontend/src/pages/UploadPage.jsx initialPlan()."""
    role = next((c["role"] for c in profile.get("role_candidates", [])
                 if c["role"] in PLAN_ROLES and c["confidence"] >= 0.65), "reference")
    mapping, used = {}, set()
    for column in profile["columns"]:
        best = (column.get("candidate_meanings") or [None])[0]
        if (not best or best["field"] not in SUPPORTED_FIELD_KEYS or best["confidence"] < 0.70
                or column.get("requires_confirmation") or best["field"] in used):
            continue
        mapping[best["field"]] = column["column_id"]
        used.add(best["field"])
    meanings = {}
    for column in profile["columns"]:
        best = (column.get("candidate_meanings") or [None])[0]
        meanings[column["column_id"]] = (
            best["field"] if best and best["confidence"] >= 0.70 and not column.get("requires_confirmation")
            else "unknown_retained"
        )
    return {"upload_id": profile["upload_id"], "role": role, "mapping": mapping, "column_meanings": meanings,
            "sales_measure": None, "date_format": "auto", "single_location_confirmed": False}


def upload_dataset(headers, files: dict, city=""):
    payload = []
    for name, frame in files.items():
        buffer = io.BytesIO(frame.to_csv(index=False).encode("utf-8"))
        payload.append(("files", (name, buffer, "text/csv")))
    response = client.post("/api/upload/folder", headers=headers, files=payload,
                           data={"country_code": "IN", "city": city})
    assert response.status_code == 200, response.text
    dataset_id = response.json()["dataset_id"]
    discovered = client.post(f"/api/upload/dataset/{dataset_id}/discover", headers=headers)
    assert discovered.status_code == 200, discovered.text
    return dataset_id, discovered.json()


def confirm_and_process(headers, dataset_id, discovery, adjust=None):
    plans = [initial_plan(profile) for profile in discovery["files"]]
    if adjust:
        adjust(plans, discovery)
    body = {
        "files": plans,
        "relationship_decisions": [
            {"candidate_index": i, "decision": "approve", "reason": "test"}
            for i, _ in enumerate(discovery.get("relationships", []))
        ],
    }
    confirmed = client.post(f"/api/upload/dataset/{dataset_id}/confirm", headers=headers, json=body)
    if confirmed.status_code != 200:
        return confirmed, None
    processed = client.post(f"/api/upload/dataset/{dataset_id}/process", headers=headers)
    return confirmed, processed


def summarize_discovery(discovery):
    for profile in discovery["files"]:
        roles = [(c["role"], c["confidence"]) for c in profile.get("role_candidates", [])][:2]
        cols = {c["column_name"]: (c.get("suggested_meaning") or "?") for c in profile["columns"]}
        log(f"    {profile['file_name']}: roles={roles} columns={cols}")


def check_all_modules(headers, expect_units=True, label=""):
    """Call every sidebar module's endpoint; return the JSON payloads."""
    out = {}
    me = client.get("/api/auth/me", headers=headers).json()["user"]
    assert me["has_business_data"], me
    filters = client.get("/api/business/filters", headers=headers).json()
    out["filters"] = filters
    assert filters["source"] in {"business_upload", "business_inventory"}
    store, family = filters["default_store_nbr"], filters["default_family"]

    dashboard = client.get("/api/business/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    out["dashboard"] = dashboard.json()

    forecast = client.get("/api/business/forecast", headers=headers,
                          params={"horizon": 14, "store_nbr": store, "family": family})
    assert forecast.status_code == 200, forecast.text
    fc = forecast.json()
    assert len(fc["points"]) == 14 and fc["history"], fc.keys()
    assert all(p["lower_bound"] <= p["forecast_sales"] <= p["upper_bound"] for p in fc["points"])
    assert fc["freshness"]["latest_record_date"] == out["filters"]["date_max"], fc["freshness"]
    assert not any(w.startswith("Days ") for w in fc["warnings"]), fc["warnings"]
    long = client.get("/api/business/forecast", headers=headers, params={"horizon": 28}).json()
    assert len(long["points"]) == 28 and any(w.startswith("Days 17-28") for w in long["warnings"]), long["warnings"]
    out["forecast"] = fc
    total = client.get("/api/business/forecast", headers=headers, params={"horizon": 7})
    assert total.status_code == 200, total.text

    performance = client.get("/api/business/performance", headers=headers)
    assert performance.status_code == 200, performance.text
    perf = performance.json()
    assert perf["summary"]["mae"] is not None and perf["series"], perf["summary"]
    out["performance"] = perf
    perf_family = client.get("/api/business/performance", headers=headers, params={"family": family})
    assert perf_family.status_code == 200, perf_family.text

    metrics = client.get("/api/business/metrics", headers=headers)
    assert metrics.status_code == 200, metrics.text
    out["metrics"] = metrics.json()

    for path in ["/api/inventory/risk", "/api/reorder/recommendations", "/api/dead-stock",
                 "/api/pricing/recommendations", "/api/suppliers", "/api/alerts", "/api/assumptions",
                 "/api/users", "/api/calendar", "/api/business/inventory", "/api/business/stock-movements",
                 "/api/uploads"]:
        response = client.get(path, headers=headers)
        assert response.status_code == 200, (path, response.text)
        out[path] = response.json()

    point_date = fc["points"][0]["date"]
    explain = client.get("/api/explain", headers=headers,
                         params={"store_nbr": store, "family": family, "date": point_date})
    assert explain.status_code == 200, explain.text
    out["explain"] = explain.json()

    if expect_units:
        whatif = client.post("/api/what-if", headers=headers, json={
            "store_nbr": store, "family": family, "horizon_days": 14,
            "price_change_pct": 5, "demand_change_pct": 10, "supplier_delay_days": 2,
        })
        out["what_if_status"] = whatif.status_code
        out["what_if"] = whatif.json()
    return out


@pytest.fixture(scope="module", autouse=True)
def final_report():
    yield
    report_path = ROOT / "tests" / "e2e_report.txt"
    report_path.write_text("\n".join(REPORT) + "\n", encoding="utf-8")


def test_health_and_auth_guards():
    health = client.get("/api/health")
    assert health.status_code == 200 and health.json()["database"] == "ok"
    assert client.get("/api/business/dashboard").status_code == 401
    bad = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrongpass1"})
    assert bad.status_code == 401
    log("health/auth: OK")


def test_retail_single_file_with_odd_headers_returns_and_day_first_dates():
    headers = register("retail@example.com", "Retail Single")
    dataset_id, discovery = upload_dataset(headers, samples.retail_single_file())
    log("retail_single_file discovery:")
    summarize_discovery(discovery)
    plan = initial_plan(discovery["files"][0])
    assert plan["role"] == "sales_history", plan
    for field in ("transaction_date", "store_id", "product_id", "quantity_sold", "unit_price", "unit_cost", "current_stock"):
        assert field in plan["mapping"], (field, plan["mapping"])

    # DD/MM/YYYY dates are ambiguous; the API must ask instead of guessing.
    confirmed, _ = confirm_and_process(headers, dataset_id, discovery)
    assert confirmed.status_code == 422 and "ambiguous" in confirmed.text.lower(), confirmed.text

    def day_first(plans, _):
        plans[0]["date_format"] = "day_first"
    confirmed, processed = confirm_and_process(headers, dataset_id, discovery, day_first)
    assert confirmed.status_code == 200, confirmed.text
    assert processed.status_code == 200, processed.text
    result = processed.json()
    assert result["sales_measure"] == "units" and result["return_rows"] == 6, result
    log(f"  processed: rows={result['rows_after_aggregation']} inventory_sync={[(r.get('source'), r.get('synced')) for r in result['inventory_sync']]}")

    out = check_all_modules(headers, label="retail")
    labels = [s["label"] for s in out["filters"]["stores"]]
    assert "OUT-MUM-01" in labels, labels
    assert out["metrics"]["availability"]["stockout_calculation_available"], out["metrics"]
    assert out["/api/inventory/risk"]["total_items"] > 0
    assert out["what_if_status"] == 200, out["what_if"]
    assert out["explain"]["top_factors"], out["explain"]
    q = out["performance"]["data_quality"]
    assert q["zero_filled_days"] > 0, q  # returns were netted during processing (return_rows == 6)
    log(f"  performance: {out['performance']['summary']}")
    log(f"  metrics kpis: {out['metrics']['kpis']}")
    log(f"  alerts: {out['/api/alerts']['total_items']} types={sorted({a['type'] for a in out['/api/alerts']['items']})}")
    log(f"  pricing recs: {out['/api/pricing/recommendations']['total_items']}  reorder recs: {out['/api/reorder/recommendations']['total_items']}")
    dead = out["/api/dead-stock"]
    assert any(r["family"] == "SKU099" for r in dead["items"]), dead
    for kind in ("stockout", "dead_stock", "price", "reorder"):
        typed = client.get("/api/alerts", headers=headers, params={"type": kind, "refresh": "false"}).json()
        assert typed["total_items"] > 0, (kind, typed)
    stock_alert = client.get("/api/alerts", headers=headers, params={"type": "stockout", "refresh": "false"}).json()["items"][0]
    assert "OUT-" in stock_alert["message"], stock_alert
    log(f"  dead stock rows: {dead['total_items']}; sample stockout alert: {stock_alert['message']}")

    # Consistency: dashboard KPI = inventory-risk stockout count (same horizon, same run).
    risk = client.get("/api/inventory/risk", headers=headers, params={"risk_type": "stockout", "page_size": 100}).json()
    assert risk["horizon_days"] == out["metrics"]["horizon_days"]
    stockout_rows = [r for r in risk["items"] if r["inventory_risk"] in ("high", "medium")]
    assert len(stockout_rows) == out["metrics"]["kpis"]["stockout_risk_items"], (len(stockout_rows), out["metrics"]["kpis"])

    # Reorder decision persists.
    recs = out["/api/reorder/recommendations"]["items"]
    if recs:
        rid = recs[0]["recommendation_id"]
        decided = client.post(f"/api/reorder/{rid}/decision", headers=headers, json={"decision": "approved", "note": "ok"})
        assert decided.status_code == 200, decided.text
        again = client.get("/api/reorder/recommendations", headers=headers, params={"status": "approved"}).json()
        assert any(r["recommendation_id"] == rid for r in again["items"])
    pytest.retail_headers = headers
    pytest.retail_dataset = dataset_id


def test_normalized_multi_table_with_relationships():
    headers = register("normalized@example.com", "Normalized Co")
    dataset_id, discovery = upload_dataset(headers, samples.normalized_tables(), city="Mumbai")
    log("normalized_tables discovery:")
    summarize_discovery(discovery)
    log(f"    relationships: {[(r['left_file'], r['left_column'], r['right_file'], r['right_column']) for r in discovery['relationships']]}")
    confirmed, processed = confirm_and_process(headers, dataset_id, discovery)
    assert confirmed.status_code == 200, confirmed.text
    assert processed.status_code == 200, processed.text
    result = processed.json()
    log(f"  processed: rows={result.get('rows_after_aggregation')} suppliers={result.get('supplier_sync')}")
    out = check_all_modules(headers, label="normalized")
    suppliers = out["/api/suppliers"]
    assert suppliers["total_items"] == 3, suppliers
    inventory = out["/api/business/inventory"]
    assert len(inventory) == 60 and all(i["lead_time_days"] for i in inventory), inventory[:2]
    assert out["metrics"]["availability"]["stockout_calculation_available"]
    assert out["what_if_status"] == 200, out["what_if"]
    log(f"  performance: {out['performance']['summary']}")
    log(f"  metrics kpis: {out['metrics']['kpis']}")


def test_revenue_only_forecasts_revenue_but_blocks_stock_maths():
    headers = register("revenue@example.com", "Revenue Only")
    dataset_id, discovery = upload_dataset(headers, samples.revenue_only())
    summarize_discovery(discovery)
    confirmed, processed = confirm_and_process(headers, dataset_id, discovery)
    assert confirmed.status_code == 200, confirmed.text
    assert processed.status_code == 200 and processed.json()["sales_measure"] == "revenue", processed.text
    out = check_all_modules(headers, expect_units=False, label="revenue")
    assert out["forecast"]["sales_measure"] == "revenue"
    risk = out["/api/inventory/risk"]
    assert risk["availability"]["available"] is False
    whatif = client.post("/api/what-if", headers=headers, json={"store_nbr": 1, "family": "Tea", "horizon_days": 7})
    assert whatif.status_code in (404, 422), whatif.text
    log(f"revenue_only: forecast OK on revenue; risk reason={risk['availability']['reason']}")


def test_favorita_shape_generic_sales_requires_units_confirmation():
    headers = register("favorita@example.com", "Favorita Shape")
    dataset_id, discovery = upload_dataset(headers, samples.favorita_like())
    summarize_discovery(discovery)
    confirmed, _ = confirm_and_process(headers, dataset_id, discovery)
    assert confirmed.status_code == 422 and "units or revenue" in confirmed.text, confirmed.text

    def units(plans, _):
        plans[0]["sales_measure"] = "units"
    confirmed, processed = confirm_and_process(headers, dataset_id, discovery, units)
    assert confirmed.status_code == 200 and processed.status_code == 200, (confirmed.text, processed.text)
    out = check_all_modules(headers, expect_units=False, label="favorita")
    assert out["forecast"]["sales_measure"] == "units"
    log(f"favorita_like: performance {out['performance']['summary']}")


def test_inventory_only_and_weekly_data_messages():
    headers = register("inventory@example.com", "Inventory Only")
    dataset_id, discovery = upload_dataset(headers, samples.inventory_only())
    summarize_discovery(discovery)
    confirmed, processed = confirm_and_process(headers, dataset_id, discovery)
    assert confirmed.status_code == 200 and processed.status_code == 200, (confirmed.text, processed and processed.text)
    me = client.get("/api/auth/me", headers=headers).json()["user"]
    assert me["has_ready_inventory"] and not me["has_ready_upload"]
    forecast = client.get("/api/business/forecast", headers=headers)
    assert forecast.status_code == 422
    assert client.get("/api/business/metrics", headers=headers).status_code == 200
    pricing = client.get("/api/pricing/recommendations", headers=headers).json()
    assert pricing["availability"]["available"]

    weekly_headers = register("weekly@example.com", "Weekly Co")
    dataset_id, discovery = upload_dataset(weekly_headers, samples.weekly_sales())
    confirmed, processed = confirm_and_process(weekly_headers, dataset_id, discovery)
    assert confirmed.status_code == 200 and processed.status_code == 200, (confirmed.text, processed and processed.text)
    forecast = client.get("/api/business/forecast", headers=weekly_headers)
    assert forecast.status_code == 422 and "weekly" in forecast.text.lower(), forecast.text
    alerts = client.get("/api/alerts", headers=weekly_headers).json()
    assert any(a["type"] == "data_quality" for a in alerts["items"]), alerts
    log(f"inventory_only: OK; weekly: {forecast.json()['message'][:90]}...")


def test_tenant_isolation_and_roles():
    owner = getattr(pytest, "retail_headers", None)
    dataset_id = getattr(pytest, "retail_dataset", None)
    assert owner and dataset_id
    other = register("other@example.com", "Other Business")
    assert client.get(f"/api/upload/dataset/{dataset_id}", headers=other).status_code == 404
    assert client.post(f"/api/upload/dataset/{dataset_id}/process", headers=other).status_code == 404
    assert client.get("/api/business/inventory", headers=other).json() == []
    assert client.get("/api/business/filters", headers=other).json()["source"] == "no_business_data"
    assert client.get("/api/alerts", headers=other).json()["total_items"] == 0
    assert client.get("/api/business/forecast", headers=other).status_code == 422

    invite = client.post("/api/users/invite", headers=owner, json={"email": "viewer@example.com", "role": "viewer"})
    assert invite.status_code == 200, invite.text
    token = invite.json()["invitation_token"]
    assert client.get(f"/api/auth/invitation/{token}").json()["role"] == "viewer"
    accepted = client.post("/api/auth/accept-invite", json={"token": token, "full_name": "View Only", "password": "Password123!"})
    assert accepted.status_code == 200, accepted.text
    viewer = {"Authorization": f"Bearer {accepted.json()['access_token']}"}
    assert accepted.json()["user"]["role"] == "viewer"
    assert client.get("/api/business/dashboard", headers=viewer).status_code == 200
    assert client.post("/api/upload/folder", headers=viewer, data={"country_code": "IN"},
                       files=[("files", ("a.csv", b"a,b\n1,2\n", "text/csv"))]).status_code == 403
    assert client.put("/api/assumptions", headers=viewer, json={
        "safety_stock_days": 2, "default_lead_time_days": 7, "target_margin_pct": 25,
        "maximum_price_change_pct": 10, "forecast_horizon_days": 7}).status_code == 403
    assert client.get("/api/users", headers=viewer).status_code == 403

    users = client.get("/api/users", headers=owner).json()
    viewer_row = next(u for u in users["items"] if u["role"] == "viewer")
    assert client.patch(f"/api/users/{viewer_row['user_id']}", headers=owner, json={"is_active": False}).status_code == 200
    assert client.get("/api/business/dashboard", headers=viewer).status_code == 401
    log("tenant isolation + roles + invitations: OK")


def test_two_year_demo_business_sales_catalogue_inventory_suppliers():
    """Flat sales file + separate catalogue, stock, stores, suppliers (the common real-world layout)."""
    from tests.generate_demo_business import build

    headers = register("demo-business@example.com", "Demo Electronics")
    dataset_id, discovery = upload_dataset(headers, build("2026-12-13"))
    confirmed, processed = confirm_and_process(headers, dataset_id, discovery)
    assert confirmed.status_code == 200, confirmed.text
    assert processed.status_code == 200, processed.text
    out = check_all_modules(headers, label="demo")
    inventory = out["/api/business/inventory"]
    # One inventory record per store/product, named like the sales history, with supplier data.
    assert len(inventory) == 200, len(inventory)
    assert all(item["lead_time_days"] and item["supplier_name"] and item["unit_cost"] for item in inventory)
    kpis = out["metrics"]["kpis"]
    assert kpis["items_without_sales_history"] == 0, kpis
    assert kpis["stockout_risk_items"] > 0 and kpis["overstock_risk_items"] > 0 and kpis["dead_stock_items"] > 0, kpis
    assert out["what_if_status"] == 200, out["what_if"]
    perf = out["performance"]["summary"]
    assert perf["history_days"] >= 700 and perf["improvement_pct"] > 0, perf
    assert out["/api/suppliers"]["total_items"] == 6
    log(f"demo business: performance {perf['wape']}% vs baseline {perf['baseline_wape']}%; kpis {kpis}")


def _sparse_sales(end, days=70, stores=4, products=25, seed=3):
    import numpy as np
    import pandas as pd
    rng = np.random.default_rng(seed)
    dates = pd.date_range(end=end, periods=days)
    rows = []
    for s in range(stores):
        for p in range(products):
            lam = rng.lognormal(-1.6, 0.9)
            for d, q in zip(dates, rng.poisson(lam * (1.3 if True else 1), len(dates))):
                if q:
                    rows.append({"sale_date": d.strftime("%Y-%m-%d"), "branch_code": f"BR-{s + 1:02d}",
                                 "item_code": f"ITEM-{p:03d}", "units_sold": int(q)})
    return pd.DataFrame(rows)


def test_excel_upload_stale_data_forecast_from_today_and_append():
    import pandas as pd
    from api.forecast_service import today as utc_today

    headers = register("stale@example.com", "Stale Data Co")
    end = utc_today() - pd.Timedelta(days=30)
    sales = _sparse_sales(end)
    stock = sales[["branch_code", "item_code"]].drop_duplicates().assign(on_hand=7)
    # Excel workbook upload (not CSV).
    payload = []
    for name, frame in {"sales.xlsx": sales, "stock.xlsx": stock}.items():
        buffer = io.BytesIO()
        frame.to_excel(buffer, index=False)
        payload.append(("files", (name, buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")))
    response = client.post("/api/upload/folder", headers=headers, files=payload, data={"country_code": "IN", "city": ""})
    assert response.status_code == 200, response.text
    dataset_id = response.json()["dataset_id"]
    discovery = client.post(f"/api/upload/dataset/{dataset_id}/discover", headers=headers).json()
    confirmed, processed = confirm_and_process(headers, dataset_id, discovery)
    assert confirmed.status_code == 200 and processed.status_code == 200, (confirmed.text, processed and processed.text)

    last = client.get("/api/business/forecast", headers=headers, params={"horizon": 14}).json()
    assert last["start"] == "last_record" and last["freshness"]["is_stale"]
    assert last["forecast_start"] == (end + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    now = client.get("/api/business/forecast", headers=headers, params={"horizon": 14, "start": "today"})
    assert now.status_code == 200, now.text
    now = now.json()
    assert now["forecast_start"] == utc_today().strftime("%Y-%m-%d") and len(now["points"]) == 14
    assert len(now["gap_points"]) == 29, len(now["gap_points"])  # days strictly between last record and today
    assert all(p["upper_bound"] >= p["forecast_sales"] >= p["lower_bound"] for p in now["points"])
    perf = client.get("/api/business/performance", headers=headers).json()["summary"]
    assert perf["period_wape"] is not None and perf["noise_floor_wape"] is not None, perf

    # What-If for a product without a stock record still returns demand results.
    filters = client.get("/api/business/filters", headers=headers).json()
    store = filters["default_store_nbr"]
    inventory = client.get("/api/business/inventory", headers=headers).json()
    item = next(i for i in inventory if i["store_nbr"] == store)
    risk_before = client.get("/api/inventory/risk", headers=headers, params={"family": item["family"], "store_nbr": store}).json()["items"][0]
    moved = client.post("/api/business/stock-movement", headers=headers, json={
        "inventory_id": item["id"], "movement_type": "adjustment", "quantity": 500, "note": "count"})
    assert moved.status_code == 200, moved.text
    risk_after = client.get("/api/inventory/risk", headers=headers, params={"family": item["family"], "store_nbr": store}).json()["items"][0]
    assert risk_after["current_stock"] == 500 and risk_after["overstock_risk"] >= risk_before["overstock_risk"]
    sold = set(filters["families_by_store"][str(store)])
    client.post("/api/business/inventory", headers=headers, json={"store_nbr": store, "family": "Unlisted Gadget", "current_stock": 3})
    no_stock = [f for f in sold if f not in {i["family"] for i in inventory if i["store_nbr"] == store}]
    if no_stock:
        whatif = client.post("/api/what-if", headers=headers, json={"store_nbr": store, "family": no_stock[0], "horizon_days": 7})
        assert whatif.status_code == 200 and whatif.json()["inventory_available"] is False, whatif.text

    # Append newer sales (up to today) to the existing history.
    newer = _sparse_sales(utc_today() - pd.Timedelta(days=1), days=29, seed=4)
    dataset_id, discovery = upload_dataset(headers, {"sales_update.csv": newer})
    plans = [initial_plan(profile) for profile in discovery["files"]]
    body = {"files": plans, "relationship_decisions": [
        {"candidate_index": i, "decision": "approve"} for i, _ in enumerate(discovery.get("relationships", []))]}
    assert client.post(f"/api/upload/dataset/{dataset_id}/confirm", headers=headers, json=body).status_code == 200
    appended = client.post(f"/api/upload/dataset/{dataset_id}/process", headers=headers, params={"mode": "append"})
    assert appended.status_code == 200, appended.text
    merge = appended.json()["history_merge"]
    assert merge["status"] == "appended" and merge["history_end"] == (utc_today() - pd.Timedelta(days=1)).strftime("%Y-%m-%d"), merge
    fresh = client.get("/api/business/forecast", headers=headers, params={"horizon": 7}).json()
    assert fresh["freshness"]["is_stale"] is False and fresh["data_quality"]["calendar_days"] >= 99, fresh["data_quality"]
    log(f"excel + stale + append: OK (history now {merge['history_start']} – {merge['history_end']})")


def test_supermarket_two_years_ten_days_old():
    """Two-year supermarket chain whose newest sales record is 10 days before today."""
    import pandas as pd
    from api.forecast_service import today as utc_today
    from tests.generate_supermarket import build

    headers = register("supermarket@example.com", "FreshKart")
    end = utc_today() - pd.Timedelta(days=10)
    dataset_id, discovery = upload_dataset(headers, build(end.strftime("%Y-%m-%d")))
    roles = {p["file_name"]: (p["role_candidates"][0]["role"] if p["role_candidates"] else None) for p in discovery["files"]}
    assert roles["product_suppliers.csv"] == "product_supplier" and roles["stores.csv"] == "store_info", roles
    confirmed, processed = confirm_and_process(headers, dataset_id, discovery)
    assert confirmed.status_code == 200 and processed.status_code == 200, (confirmed.text, processed and processed.text)
    assert processed.json()["supplier_sync"]["product_links_saved"] == 68

    dashboard = client.get("/api/business/dashboard", headers=headers).json()
    freshness = dashboard["freshness"]
    assert freshness["days_since_latest_record"] == 10 and freshness["forecast_from_today_recommended"] and not freshness["is_stale"]
    today_fc = client.get("/api/business/forecast", headers=headers, params={"horizon": 14, "start": "today"}).json()
    assert today_fc["forecast_start"] == utc_today().strftime("%Y-%m-%d") and len(today_fc["gap_points"]) == 9
    assert len(today_fc["points"]) == 14 and today_fc["total_forecast"] > 0

    out = check_all_modules(headers, label="supermarket")
    perf = out["performance"]["summary"]
    assert perf["improvement_pct"] > 0 and perf["period_wape"] < perf["baseline_period_wape"], perf
    risk = client.get("/api/inventory/risk", headers=headers, params={"page_size": 1}).json()["items"][0]
    assert risk["expected_stockout_date"] is None or risk["expected_stockout_date"] >= utc_today().strftime("%Y-%m-%d"), risk
    inventory = out["/api/business/inventory"]
    assert len(inventory) == 340 and all(i["lead_time_days"] and i["supplier_name"] for i in inventory)
    kpis = out["metrics"]["kpis"]
    assert kpis["items_without_sales_history"] == 0 and kpis["stockout_risk_items"] > 0 and kpis["dead_stock_items"] > 0, kpis
    assert out["what_if_status"] == 200
    log(f"supermarket 10 days old: WAPE {perf['wape']}% vs {perf['baseline_wape']}%, 16-day {perf['period_wape']}% vs {perf['baseline_period_wape']}%")


def test_data_files_survive_disk_reset_and_missing_files_are_handled():
    """Hosting with a temporary disk: the database survives a restart, uploaded files do not."""
    import shutil
    import pandas as pd
    import api.file_store as file_store
    from api import config as settings
    from tests.generate_supermarket import build

    start = (pd.Timestamp.utcnow().tz_localize(None).normalize() - pd.Timedelta(days=200)).strftime("%Y-%m-%d")
    end = (pd.Timestamp.utcnow().tz_localize(None).normalize() - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    files = {name: frame for name, frame in build(end).items()}
    files["sales_transactions.csv"] = files["sales_transactions.csv"][files["sales_transactions.csv"]["bill_date"] >= start]

    # 1. Files kept in the database are restored after the disk is wiped.
    original = file_store.ENABLED
    file_store.ENABLED = True
    try:
        headers = register("diskreset@example.com", "DiskReset")
        dataset_id, discovery = upload_dataset(headers, files)
        confirmed, processed = confirm_and_process(headers, dataset_id, discovery)
        assert processed is not None and processed.status_code == 200, processed and processed.text
        business_id = client.get("/api/auth/me", headers=headers).json()["user"]["business_id"]
        folder = Path(settings.UPLOAD_DIR) / business_id
        assert folder.is_dir()
        shutil.rmtree(folder)
        file_store.forget_restored(business_id)
        filters = client.get("/api/business/filters", headers=headers)
        assert filters.status_code == 200 and filters.json()["source"] == "business_upload", filters.text
        assert client.get("/api/business/forecast", headers=headers, params={"horizon": 14}).status_code == 200
    finally:
        file_store.ENABLED = original

    # 2. Files lost without a database copy: no 500, the user is told to upload again.
    shutil.rmtree(folder)
    me = client.get("/api/auth/me", headers=headers).json()["user"]
    assert me["data_files_missing"] is True and "upload your data again" in me["data_files_missing_message"]
    filters = client.get("/api/business/filters", headers=headers)
    assert filters.status_code == 200 and filters.json()["source"] != "business_upload"
    for path in ["/api/business/dashboard", "/api/inventory/risk", "/api/alerts", "/api/reorder/recommendations"]:
        assert client.get(path, headers=headers).status_code < 500, path
    assert client.get("/api/health").json()["recent_errors"] == []
