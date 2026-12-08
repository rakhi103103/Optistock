import json
import os
from datetime import datetime, timezone

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from src.forecasting.metrics import mae, wape

app = FastAPI(title="OptiStock API", version="0.1.0")
app.add_middleware(CORSMiddleware,
                   allow_origins=["http://localhost:5173", "http://localhost:3000"],
                   allow_methods=["*"], allow_headers=["*"])

# ---------- load the saved files once, when the server starts ----------
FUTURE = pd.read_csv("data/processed/forecast_future.csv", parse_dates=["date"])
BACKTEST = pd.read_csv("data/processed/backtest.csv", parse_dates=["date"])
STORES = pd.read_csv("data/sample/stores.csv")
with open("data/processed/metrics.json") as f:
    METRICS = json.load(f)
HOLIDAYS = pd.read_csv("data/sample/holidays_events.csv", parse_dates=["date"])
HOLIDAYS = HOLIDAYS[(HOLIDAYS["locale"] == "National") & (~HOLIDAYS["transferred"])
                    & (HOLIDAYS["type"].isin(["Holiday", "Transfer", "Additional", "Bridge"]))]
GENERATED_AT = datetime.fromtimestamp(os.path.getmtime("data/processed/forecast_future.csv"),
                                      tz=timezone.utc).isoformat()
MAX_HORIZON = FUTURE["date"].nunique()   # we only forecast 16 days


# ---------- error format from the contract: error_code, message ----------
def fail(status, code, message):
    raise HTTPException(status_code=status, detail={"error_code": code, "message": message})


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    body = exc.detail if isinstance(exc.detail, dict) else {"error_code": "ERROR", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content=body)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    errors = [{"field": str(e["loc"][-1]), "message": e["msg"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"error_code": "VALIDATION_ERROR",
                        "message": "Some inputs are not valid.", "errors": errors})


# ---------- small helpers ----------
def num(x):
    """number or None (JSON cannot hold NaN)"""
    return None if pd.isna(x) else float(x)


def day(d):
    return d.strftime("%Y-%m-%d")


def series_metrics(b):
    actual_total = b["actual_sales"].sum()
    return {
        "mae": num(mae(b["actual_sales"], b["forecast_sales"])),
        "wape": None if actual_total == 0 else num(wape(b["actual_sales"], b["forecast_sales"])),
        "baseline_mae": num(mae(b["actual_sales"], b["baseline_sales"])),
        "baseline_wape": None if actual_total == 0 else num(wape(b["actual_sales"], b["baseline_sales"])),
    }


# ---------- endpoints ----------
@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.1.0"}


@app.get("/api/filters")
def filters():
    return {
        "stores": [{"store_nbr": int(r.store_nbr), "city": r.city, "state": r.state,
                    "type": r.type, "cluster": int(r.cluster)} for r in STORES.itertuples()],
        "families": sorted(FUTURE["family"].unique().tolist()),
        "date_min": day(BACKTEST["date"].min()),
        "date_max": day(FUTURE["date"].max()),
    }


@app.get("/api/forecast")
def forecast(store_nbr: int = Query(...), family: str = Query(...),
             horizon_days: int = Query(..., description="7, 14 or 28 (at most 16 days are available)")):
    family = family.strip().upper()
    if horizon_days not in (7, 14, 28):
        fail(422, "VALIDATION_ERROR", "horizon_days must be 7, 14 or 28.")
    f = FUTURE[(FUTURE["store_nbr"] == store_nbr) & (FUTURE["family"] == family)].sort_values("date")
    if f.empty:
        fail(404, "NOT_FOUND", "No forecast for this store and product family.")
    b = BACKTEST[(BACKTEST["store_nbr"] == store_nbr) & (BACKTEST["family"] == family)].sort_values("date")

    used = min(horizon_days, MAX_HORIZON)
    f = f.head(used)
    m = series_metrics(b)

    # confidence from this series' backtest WAPE (our own simple rule)
    if m["wape"] is None:
        confidence = "low"
    elif m["wape"] < 20:
        confidence = "high"
    elif m["wape"] < 40:
        confidence = "medium"
    else:
        confidence = "low"

    messages = []
    low_volume = b["actual_sales"].sum() < 20
    if low_volume:
        messages.append("This product sells very little here, so its forecast is unreliable.")
    if horizon_days > used:
        messages.append("Only %d days of forecast are available." % used)

    window = HOLIDAYS[(HOLIDAYS["date"] >= f["date"].min()) & (HOLIDAYS["date"] <= f["date"].max())]
    return {
        "store_nbr": store_nbr, "family": family, "horizon_days": used,
        "generated_at": GENERATED_AT, "model_name": "gradient_boosting_with_slow_mover_rule",
        "confidence_level": confidence,
        "low_data_warning": bool(low_volume or horizon_days > used),
        "data_warning_message": " ".join(messages) if messages else None,
        "history": [{"date": day(r.date), "actual_sales": num(r.actual_sales)} for r in b.itertuples()],
        "points": [{"date": day(r.date), "forecast_sales": num(r.forecast_sales),
                    "lower_bound": num(r.lower_bound), "upper_bound": num(r.upper_bound),
                    "baseline_sales": None} for r in f.itertuples()],
        "metrics": m,
        "holidays_in_window": [{"date": day(r.date), "name": r.description} for r in window.itertuples()],
    }


@app.get("/api/performance")
def performance(family: str | None = Query(None)):
    if family is not None:
        family = family.strip().upper()
    b = BACKTEST if family is None else BACKTEST[BACKTEST["family"] == family]
    if b.empty:
        fail(404, "NOT_FOUND", "No backtest data for this selection.")
    m = series_metrics(b)
    improvement = None
    if m["wape"] is not None and m["baseline_wape"]:
        improvement = (m["baseline_wape"] - m["wape"]) / m["baseline_wape"] * 100
    daily = b.groupby("date")[["actual_sales", "forecast_sales", "baseline_sales"]].sum().reset_index()
    by_family = []
    for fam, g in BACKTEST.groupby("family"):
        total = g["actual_sales"].sum()
        by_family.append({"family": fam, "wape": None if total == 0 else num(wape(g["actual_sales"], g["forecast_sales"]))})
    by_family.sort(key=lambda r: (r["wape"] is None, -(r["wape"] or 0)))
    return {
        "summary": {**{k: m[k] for k in ("mae", "wape", "baseline_mae", "baseline_wape")},
                    "improvement_pct": num(improvement),
                    "test_start": METRICS["test_start"], "test_end": METRICS["test_end"]},
        "series": [{"date": day(r.date), "actual_sales": num(r.actual_sales),
                    "forecast_sales": num(r.forecast_sales), "baseline_sales": num(r.baseline_sales)}
                   for r in daily.itertuples()],
        "by_family": by_family,
    }