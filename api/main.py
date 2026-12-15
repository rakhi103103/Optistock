import json
import os
from datetime import datetime, timezone

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from api import config as settings
from api.saas import router as saas_router
from api.discovery_routes import router as discovery_router
from api.intelligence import router as intelligence_router
from api.business_metrics import router as business_metrics_router
import api.forecast_service  # noqa: F401  (creates the forecast_runs table at startup)
import api.file_store as file_store  # stored_files table; keeps data files across restarts
from src.forecasting.metrics import mae, wape

# Unsafe production settings do not crash the server (a crashed server shows
# nothing, which is hard to diagnose on a hosting platform). Instead every
# route except the health check answers 503 with the list of problems, and the
# health check shows them. The default development secret is therefore never
# used to sign anything in production.
CONFIG_PROBLEMS = settings.runtime_problems()
if CONFIG_PROBLEMS:
    import sys as _sys

    print("OPTISTOCK CONFIGURATION PROBLEMS (API is blocked until fixed):", file=_sys.stderr, flush=True)
    for _problem in CONFIG_PROBLEMS:
        print("  -", _problem, file=_sys.stderr, flush=True)


# ============================================================
# 1. APPLICATION SETUP
# ============================================================

app = FastAPI(
    title="OptiStock API",
    version="1.0.0",
    docs_url=None if settings.IS_PRODUCTION else "/docs",
    redoc_url=None,
)

@app.middleware("http")
async def block_when_misconfigured(request, call_next):
    if CONFIG_PROBLEMS and request.method != "OPTIONS" and request.url.path not in ("/", "/api/health"):
        return JSONResponse(
            status_code=503,
            content={
                "error_code": "SERVER_MISCONFIGURED",
                "message": "The server is not configured yet: " + " ".join(CONFIG_PROBLEMS),
                "problems": CONFIG_PROBLEMS,
            },
        )
    return await call_next(request)


def _business_id_from_request(request):
    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        return None
    try:
        import jwt

        payload = jwt.decode(header[7:].strip(), settings.SECRET_KEY, algorithms=["HS256"])
        value = payload.get("business_id")
        return str(value) if value else None
    except Exception:
        return None


@app.middleware("http")
async def keep_data_files(request, call_next):
    """Restore a business's data files after a disk reset; store new ones after changes."""
    if not file_store.ENABLED or request.method == "OPTIONS" or not request.url.path.startswith("/api/"):
        return await call_next(request)
    from starlette.concurrency import run_in_threadpool

    business_id = _business_id_from_request(request)
    if business_id:
        await run_in_threadpool(file_store.restore_business_files, business_id)
    response = await call_next(request)
    if business_id and request.method in {"POST", "PUT", "PATCH", "DELETE"} and response.status_code < 400:
        await run_in_threadpool(file_store.save_business_files, business_id)
    return response


DEV_ORIGIN_REGEX = None if settings.IS_PRODUCTION else r"https?://(localhost|127\.0\.0\.1|\[::1\]|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(:\d+)?"


def cors_headers_for(request) -> dict:
    """CORS headers for answers produced outside the CORS middleware (500s)."""
    import re

    origin = (request.headers.get("origin") or "").rstrip("/")
    if origin and (origin in settings.CORS_ORIGINS or (DEV_ORIGIN_REGEX and re.fullmatch(DEV_ORIGIN_REGEX, origin))):
        return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
    return {}


# Added after the guard so CORS headers also wrap its 503 answers.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    # Local development: any localhost / 127.0.0.1 / LAN port may call the API,
    # so a Vite dev server on another port is not blocked. Never in production.
    allow_origin_regex=DEV_ORIGIN_REGEX,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)


# ============================================================
# 2. OPTIONAL LEGACY FAVORITA DEMO DATA
# ============================================================
# These files are never used for a business account. The /api/demo/* routes
# exist only for the original MCA notebook demo and are disabled by default.

FUTURE = pd.DataFrame(columns=["date", "store_nbr", "family", "forecast_sales"])
BACKTEST = pd.DataFrame(columns=["date", "store_nbr", "family", "actual_sales", "forecast_sales"])
STORES = pd.DataFrame(columns=["store_nbr", "city", "state", "type", "cluster"])
METRICS = {}
HOLIDAYS = pd.DataFrame(columns=["date", "locale", "transferred", "type", "description"])
GENERATED_AT = datetime.now(timezone.utc).isoformat()
MAX_HORIZON = 0
LEGACY_DATA_AVAILABLE = False

if settings.ENABLE_LEGACY_DEMO:
    try:
        _base = settings.BASE_DIR
        FUTURE = pd.read_csv(_base / "data/processed/forecast_future.csv", parse_dates=["date"])
        BACKTEST = pd.read_csv(_base / "data/processed/backtest.csv", parse_dates=["date"])
        STORES = pd.read_csv(_base / "data/sample/stores.csv")
        with open(_base / "data/processed/metrics.json", encoding="utf-8") as metrics_file:
            METRICS = json.load(metrics_file)
        HOLIDAYS = pd.read_csv(_base / "data/sample/holidays_events.csv", parse_dates=["date"])
        transferred = HOLIDAYS["transferred"].astype(str).str.lower().isin(["true", "1", "yes"])
        HOLIDAYS = HOLIDAYS[
            (HOLIDAYS["locale"] == "National")
            & (~transferred)
            & (HOLIDAYS["type"].isin(["Holiday", "Transfer", "Additional", "Bridge"]))
        ]
        GENERATED_AT = datetime.fromtimestamp(
            os.path.getmtime(_base / "data/processed/forecast_future.csv"), tz=timezone.utc
        ).isoformat()
        MAX_HORIZON = FUTURE["date"].nunique()
        LEGACY_DATA_AVAILABLE = True
    except Exception as legacy_load_error:
        print("Optional legacy demo data unavailable:", repr(legacy_load_error))


# ============================================================
# 3. INVENTORY INPUT MODELS
# ============================================================

class InventoryItem(BaseModel):

    store_nbr: int

    family: str

    stock_on_hand: float = Field(ge=0)

    lead_time_days: int = Field(gt=0, le=365)

    safety_stock_days: float = Field(
        default=2,
        ge=0,
        le=365
    )


class InventoryRequest(BaseModel):

    items: list[InventoryItem]


# ============================================================
# 4. ERROR HANDLING
# ============================================================

def fail(status, code, message):

    raise HTTPException(
        status_code=status,
        detail={
            "error_code": code,
            "message": message
        }
    )


def require_legacy_data():
    if not LEGACY_DATA_AVAILABLE:
        fail(503, "LEGACY_SAMPLE_UNAVAILABLE", "The optional legacy sample dataset is not installed. Use the business-specific workspace endpoints with your own uploaded data.")


@app.exception_handler(HTTPException)
async def http_error(request, exc):

    body = (
        exc.detail
        if isinstance(exc.detail, dict)
        else {
            "error_code": "ERROR",
            "message": str(exc.detail)
        }
    )

    return JSONResponse(
        status_code=exc.status_code,
        content=body
    )


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):

    errors = [
        {
            "field": str(error["loc"][-1]),
            "message": error["msg"]
        }
        for error in exc.errors()
    ]

    return JSONResponse(
        status_code=422,
        content={
            "error_code": "VALIDATION_ERROR",
            "message": "Some inputs are not valid.",
            "errors": errors
        }
    )


# ============================================================
# 5. HELPER FUNCTIONS
# ============================================================

def num(value):
    """Convert numeric values into JSON-safe numbers."""

    if pd.isna(value):
        return None

    return float(value)


def day(date_value):

    return pd.Timestamp(date_value).strftime("%Y-%m-%d")


def series_metrics(data):

    if data.empty:
        return {
            "mae": None,
            "wape": None,
            "baseline_mae": None,
            "baseline_wape": None
        }

    actual_total = data["actual_sales"].sum()

    return {
        "mae": num(
            mae(
                data["actual_sales"],
                data["forecast_sales"]
            )
        ),

        "wape": (
            None
            if actual_total == 0
            else num(
                wape(
                    data["actual_sales"],
                    data["forecast_sales"]
                )
            )
        ),

        "baseline_mae": num(
            mae(
                data["actual_sales"],
                data["baseline_sales"]
            )
        ),

        "baseline_wape": (
            None
            if actual_total == 0
            else num(
                wape(
                    data["actual_sales"],
                    data["baseline_sales"]
                )
            )
        )
    }


def family_performance():

    results = []

    for family, group in BACKTEST.groupby("family"):

        total = group["actual_sales"].sum()

        score = (
            None
            if total == 0
            else num(
                wape(
                    group["actual_sales"],
                    group["forecast_sales"]
                )
            )
        )

        results.append({
            "family": str(family),
            "wape": score
        })

    return results


# ============================================================
# 6. HEALTH ENDPOINT
# ============================================================

@app.get("/api/health")
def health():
    from sqlalchemy import text
    from api.saas import engine

    database = "ok"
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        database = "unavailable"

    warnings = []
    if settings.IS_SQLITE and settings.IS_PRODUCTION:
        warnings.append(
            "Using SQLite on this server's disk. On hosts with temporary disks (e.g. Render free) accounts and "
            "uploads are lost on every restart; set DATABASE_URL to a PostgreSQL database to keep them."
        )
    if not settings.IS_PRODUCTION:
        warnings.append(
            "Running in development mode: only localhost frontends are allowed. On a server set OPTISTOCK_ENV=production, "
            "OPTISTOCK_SECRET_KEY and OPTISTOCK_CORS_ORIGINS."
        )

    if CONFIG_PROBLEMS:
        status = "misconfigured"
    else:
        status = "ok" if database == "ok" else "degraded"

    return {
        "status": status,
        "version": app.version,
        "environment": settings.ENVIRONMENT,
        "database": database,
        "database_engine": "sqlite" if settings.IS_SQLITE else "server",
        "allowed_frontends": settings.CORS_ORIGINS,
        "problems": CONFIG_PROBLEMS,
        "warnings": warnings,
        "recent_errors": RECENT_ERRORS[-10:],
        "data_files_kept_in_database": file_store.ENABLED,
        "legacy_demo_enabled": LEGACY_DATA_AVAILABLE,
    }


# ============================================================
# 7. FILTERS ENDPOINT
# ============================================================

@app.get("/api/demo/filters")
def filters():

    if not LEGACY_DATA_AVAILABLE:
        return {"stores": [], "families": [], "date_min": None, "date_max": None, "source": "legacy_sample_unavailable"}
    stores = []

    for _, row in STORES.iterrows():

        stores.append({
            "store_nbr": int(row["store_nbr"]),
            "city": row["city"],
            "state": row["state"],
            "type": row["type"],
            "cluster": int(row["cluster"])
        })

    return {
        "stores": stores,

        "families": sorted(
            FUTURE["family"].unique().tolist()
        ),

        "date_min": day(BACKTEST["date"].min()),

        "date_max": day(FUTURE["date"].max())
    }


# ============================================================
# 8. FORECAST ENDPOINT
# ============================================================

@app.get("/api/demo/forecast")
def forecast(
    store_nbr: int = Query(...),
    family: str = Query(...),
    horizon_days: int = Query(
        ...,
        description="7, 14 or 28 days"
    )
):

    require_legacy_data()
    family = family.strip().upper()

    if horizon_days not in (7, 14, 28):

        fail(
            422,
            "VALIDATION_ERROR",
            "horizon_days must be 7, 14 or 28."
        )

    f = FUTURE[
        (FUTURE["store_nbr"] == store_nbr)
        & (FUTURE["family"] == family)
    ].sort_values("date")

    if f.empty:

        fail(
            404,
            "NOT_FOUND",
            "No forecast for this store and product family."
        )

    b = BACKTEST[
        (BACKTEST["store_nbr"] == store_nbr)
        & (BACKTEST["family"] == family)
    ].sort_values("date")

    used = min(horizon_days, len(f))

    f = f.head(used)

    m = series_metrics(b)

    # Simple confidence rule based on historical WAPE.
    if m["wape"] is None:
        confidence = "low"

    elif m["wape"] < 20:
        confidence = "high"

    elif m["wape"] < 40:
        confidence = "medium"

    else:
        confidence = "low"

    messages = []

    low_volume = (
        b.empty or b["actual_sales"].sum() < 20
    )

    if low_volume:
        messages.append(
            "This product sells very little here, "
            "so its forecast may be unreliable."
        )

    if horizon_days > used:
        messages.append(
            f"Only {used} days of forecast are available."
        )

    window = HOLIDAYS[
        (HOLIDAYS["date"] >= f["date"].min())
        & (HOLIDAYS["date"] <= f["date"].max())
    ]

    return {

        "store_nbr": store_nbr,

        "family": family,

        "horizon_days": used,

        "generated_at": GENERATED_AT,

        "model_name": "HistGradientBoostingRegressor",

        "confidence_level": confidence,

        "low_data_warning": bool(
            low_volume or horizon_days > used
        ),

        "data_warning_message": (
            " ".join(messages) if messages else None
        ),

        "history": [
            {
                "date": day(r.date),
                "actual_sales": num(r.actual_sales)
            }
            for r in b.itertuples()
        ],

        "points": [
            {
                "date": day(r.date),
                "forecast_sales": num(r.forecast_sales),
                "lower_bound": num(r.lower_bound),
                "upper_bound": num(r.upper_bound),
                "baseline_sales": None
            }
            for r in f.itertuples()
        ],

        "metrics": m,

        "holidays_in_window": [
            {
                "date": day(r.date),
                "name": r.description
            }
            for r in window.itertuples()
        ]
    }


# ============================================================
# 9. MODEL PERFORMANCE ENDPOINT
# ============================================================

@app.get("/api/demo/performance")
def performance(
    family: str | None = Query(None)
):
    require_legacy_data()

    if family is not None:
        family = family.strip().upper()

    b = (
        BACKTEST
        if family is None
        else BACKTEST[BACKTEST["family"] == family]
    )

    if b.empty:

        fail(
            404,
            "NOT_FOUND",
            "No backtest data for this selection."
        )

    m = series_metrics(b)

    improvement = None

    if (
        m["wape"] is not None
        and m["baseline_wape"] is not None
        and m["baseline_wape"] != 0
    ):

        improvement = (
            (m["baseline_wape"] - m["wape"])
            / m["baseline_wape"]
        ) * 100

    daily = (
        b.groupby("date")[
            [
                "actual_sales",
                "forecast_sales",
                "baseline_sales"
            ]
        ]
        .sum()
        .reset_index()
    )

    by_family = family_performance()

    by_family.sort(
        key=lambda row: (
            row["wape"] is None,
            -(row["wape"] or 0)
        )
    )

    return {

        "summary": {

            "mae": m["mae"],

            "wape": m["wape"],

            "baseline_mae": m["baseline_mae"],

            "baseline_wape": m["baseline_wape"],

            "improvement_pct": num(improvement),

            "test_start": METRICS["test_start"],

            "test_end": METRICS["test_end"]
        },

        "series": [
            {
                "date": day(r.date),
                "actual_sales": num(r.actual_sales),
                "forecast_sales": num(r.forecast_sales),
                "baseline_sales": num(r.baseline_sales)
            }
            for r in daily.itertuples()
        ],

        "by_family": by_family
    }


# ============================================================
# 10. DASHBOARD SUMMARY
# ============================================================

@app.get("/api/demo/dashboard")
def dashboard():
    require_legacy_data()
    total_forecast = FUTURE["forecast_sales"].sum()

    total_actual = BACKTEST["actual_sales"].sum()

    metrics = series_metrics(BACKTEST)

    families = family_performance()

    valid_families = [
        row for row in families
        if row["wape"] is not None
    ]

    best_families = sorted(
        valid_families,
        key=lambda row: row["wape"]
    )[:5]

    worst_families = sorted(
        valid_families,
        key=lambda row: row["wape"],
        reverse=True
    )[:5]

    return {

        "forecast_period": {
            "start": day(FUTURE["date"].min()),
            "end": day(FUTURE["date"].max())
        },

        "total_forecast_sales": num(total_forecast),

        "total_actual_sales_in_backtest": num(total_actual),

        "model_wape": metrics["wape"],

        "baseline_wape": metrics["baseline_wape"],

        "best_performing_families": best_families,

        "worst_performing_families": worst_families
    }


# ============================================================
# 10A. DASHBOARD SUMMARY FOR FRONTEND
# ============================================================

@app.get("/api/demo/dashboard/summary")
def dashboard_summary(
    store_nbr: int = Query(...),
    family: str = Query(...)
):
    require_legacy_data()
    family = family.strip().upper()

    # Get forecast for the selected store and product family.
    future = FUTURE[
        (FUTURE["store_nbr"] == store_nbr)
        & (FUTURE["family"] == family)
    ].sort_values("date")

    if future.empty:
        fail(
            404,
            "NOT_FOUND",
            "No forecast is available for this store and product family."
        )

    # Get historical backtest data.
    history = BACKTEST[
        (BACKTEST["store_nbr"] == store_nbr)
        & (BACKTEST["family"] == family)
    ].sort_values("date")

    next_14 = future.head(14)
    metrics = series_metrics(history)

    # Combine historical and forecast values for the chart.
    chart_history = [
        {
            "date": day(row.date),
            "actual_sales": num(row.actual_sales),
            "forecast_sales": None,
            "lower_bound": None,
            "upper_bound": None
        }
        for row in history.itertuples()
    ]

    chart_forecast = [
        {
            "date": day(row.date),
            "actual_sales": None,
            "forecast_sales": num(row.forecast_sales),
            "lower_bound": num(row.lower_bound),
            "upper_bound": num(row.upper_bound)
        }
        for row in next_14.itertuples()
    ]

    return {
        "kpis": {
            "total_forecast_next_14d": num(
                next_14["forecast_sales"].sum()
            ),

            "stockout_risk_items": None,
            "overstock_risk_items": None,
            "dead_stock_items": None,
            "pending_decisions": None,

            "wape_latest": metrics["wape"]
        },

        "forecast_series": chart_history + chart_forecast,

        "top_alerts": [],

        # Actual inventory records are not connected yet.
        "risk_counts": {
            "low": None,
            "medium": None,
            "high": None
        },

        "data_notes": [
            "Sales history and forecasts use the Favorita sample dataset.",
            "Live inventory risk, alerts and pending decisions are not connected yet."
        ]
    }

# ============================================================
# 11. INVENTORY RISK AND REORDER ANALYSIS
# ============================================================

@app.post("/api/demo/inventory/analyze")
def analyze_inventory(request: InventoryRequest):
    require_legacy_data()
    results = []

    not_found = []

    for item in request.items:

        family = item.family.strip().upper()

        forecast_data = FUTURE[
            (FUTURE["store_nbr"] == item.store_nbr)
            & (FUTURE["family"] == family)
        ].sort_values("date")

        if forecast_data.empty:

            not_found.append({
                "store_nbr": item.store_nbr,
                "family": family
            })

            continue

        forecast_days = len(forecast_data)

        horizon_insufficient = (
            item.lead_time_days > forecast_days
        )

        average_daily_demand = (
            forecast_data["forecast_sales"].mean()
        )

        # Demand covered by the available forecast.
        expected_demand = forecast_data.head(
            item.lead_time_days
        )["forecast_sales"].sum()

        safety_stock = (
            average_daily_demand * item.safety_stock_days
        )

        stock_remaining = (
            item.stock_on_hand - expected_demand
        )

        if average_daily_demand > 0:

            days_remaining = (
                item.stock_on_hand / average_daily_demand
            )

        else:
            days_remaining = None

        # Do not provide a definitive reorder quantity
        # when the forecast cannot cover the lead time.
        if horizon_insufficient:

            reorder_quantity = None

        else:

            required_stock = (
                expected_demand + safety_stock
            )

            reorder_quantity = max(
                0,
                required_stock - item.stock_on_hand
            )

        # Risk classification.
        if days_remaining is None:

            risk = "low"

        elif days_remaining <= item.lead_time_days:

            risk = "high"

        elif days_remaining <= (
            item.lead_time_days + item.safety_stock_days
        ):

            risk = "medium"

        else:

            risk = "low"

        results.append({

            "store_nbr": item.store_nbr,

            "family": family,

            "current_stock": num(item.stock_on_hand),

            "average_daily_demand": num(
                average_daily_demand
            ),

            "expected_demand": num(expected_demand),

            "safety_stock": num(safety_stock),

            "days_of_stock_remaining": num(days_remaining),

            "stock_after_available_forecast_period": num(
                stock_remaining
            ),

            "reorder_quantity": num(reorder_quantity),

            "inventory_risk": risk,

            "forecast_horizon_insufficient": bool(
                horizon_insufficient
            ),

            "warning": (
                "Forecast horizon is shorter than supplier lead time. "
                "A reliable reorder quantity cannot be calculated."
                if horizon_insufficient
                else None
            )
        })

    return {

        "items_analyzed": len(results),

        "items_not_found": len(not_found),

        "not_found": not_found,

        "results": results
    }


# ============================================================
# 12. POSSIBLE DEAD-STOCK DETECTION
# ============================================================

@app.get("/api/demo/inventory/dead-stock")
def dead_stock(
    zero_sales_days: int = Query(
        10,
        ge=1,
        le=16
    )
):
    require_legacy_data()

    results = []

    for (store, family), group in BACKTEST.groupby(
        ["store_nbr", "family"]
    ):

        group = (
            group.sort_values("date")
            .tail(16)
        )

        zero_days = int(
            (group["actual_sales"] == 0).sum()
        )

        average_sales = (
            group["actual_sales"].mean()
        )

        if zero_days >= zero_sales_days:

            results.append({

                "store_nbr": int(store),

                "family": family,

                "zero_sales_days": zero_days,

                "average_daily_sales": num(average_sales),

                "status": "possible_dead_stock"
            })

    return {

        "lookback_period_days": 16,

        "zero_sales_threshold": zero_sales_days,

        "possible_dead_stock_items": len(results),

        "results": results,

        "warning": (
            "This is a sales-based indicator. "
            "It does not confirm actual unsold inventory. "
            "Inventory records are needed for confirmation."
        )
    }
@app.get("/")
def root():
    return {"service": "OptiStock API", "health": "/api/health"}


RECENT_ERRORS: list[dict] = []


@app.exception_handler(Exception)
async def unhandled_error(request, exc):
    # Full traceback goes to the server log; the browser gets only the request
    # and the error type (no stack trace, file paths or data).
    import traceback
    from datetime import datetime, timezone

    where = f"{request.method} {request.url.path}"
    kind = type(exc).__name__
    import sys

    print(f"Unhandled server error in {where}: {kind}: {exc}", file=sys.stderr, flush=True)
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    sys.stderr.flush()
    RECENT_ERRORS.append({
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "request": where,
        "error": kind,
    })
    del RECENT_ERRORS[:-10]
    return JSONResponse(
        status_code=500,
        headers=cors_headers_for(request),
        content={
            "error_code": "SERVER_ERROR",
            "message": f"An unexpected server error occurred in {where} ({kind}). The full details are in the server log.",
        },
    )


# Register authentication, business and upload routes
app.include_router(saas_router)
app.include_router(discovery_router)
app.include_router(intelligence_router)
app.include_router(business_metrics_router)