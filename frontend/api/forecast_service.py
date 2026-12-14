"""One trained forecast per processed business upload, shared by every module.

Before this service each page retrained the model with its own horizon, so the
Dashboard, Inventory Risk, Reorder, What-If, Performance and Explainability
pages could disagree and every page load paid the full training cost. Now:

* A ``ForecastRun`` row stores the evaluation, data-quality report, feature
  importance and the 28-day forecast for the business's latest processed
  sales dataset (keyed by upload id + file signature + model version).
* All modules slice that run, so they use identical numbers.
* The trained model and its future feature rows are stored on disk for
  per-forecast explanations. If the file is lost (ephemeral hosting) the run
  is rebuilt from the business's own processed data.
* Failures are stored too, so a dataset that cannot support forecasting
  returns the same clear reason without retraining on every request.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text

from api import config as settings
from api.saas import Base, engine, read_business_data
from src.forecasting.business import MAX_EXTENDED_HORIZON, MAX_FORECAST_HORIZON, MODEL_HORIZON, forecast_business
from src.forecasting.metrics import mae, wape

MODEL_VERSION = "hgbr-v4-origin"
MODEL_DIR = settings.DATA_DIR / "models"


class ForecastRun(Base):
    __tablename__ = "forecast_runs"

    id = Column(String, primary_key=True)
    business_id = Column(String, ForeignKey("businesses.id"), index=True, nullable=False)
    upload_id = Column(String, ForeignKey("uploads.id"), index=True, nullable=False)
    data_signature = Column(String(120), nullable=False)
    model_version = Column(String(40), nullable=False)
    status = Column(String(20), nullable=False)  # ready | failed
    error = Column(Text, nullable=True)
    sales_measure = Column(String(20), nullable=True)
    summary_json = Column(Text, nullable=True)
    forecast_json = Column(Text, nullable=True)
    evaluation_rows_json = Column(Text, nullable=True)
    training_seconds = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


Base.metadata.create_all(bind=engine, tables=[ForecastRun.__table__])

_cache: "OrderedDict[str, dict]" = OrderedDict()
_cache_lock = threading.Lock()
_build_locks: dict[str, threading.Lock] = {}
_CACHE_SIZE = 6


class ForecastUnavailable(ValueError):
    """The business data cannot support a forecast (message is user-facing)."""


def _signature_file(upload) -> str:
    try:
        stat = os.stat(upload.mapped_path)
        return f"{int(stat.st_mtime)}:{stat.st_size}"
    except (OSError, TypeError):
        return "missing"


_last_dates: dict[str, pd.Timestamp] = {}


def _last_record_date(upload):
    file_signature = f"{upload.id}|{_signature_file(upload)}"
    if file_signature not in _last_dates:
        try:
            dates = pd.read_csv(upload.mapped_path, usecols=["date"])["date"]
            _last_dates[file_signature] = pd.to_datetime(dates, errors="coerce").max().normalize()
        except Exception:
            _last_dates[file_signature] = None
    return _last_dates[file_signature]


def today():
    return pd.Timestamp(datetime.utcnow().date())


def needed_horizon(upload) -> int:
    """Days after the last record to forecast: 28, or enough to reach today + 28.

    Rounded up to two-week steps so the model is retrained at most every two
    weeks while a dataset gets older.
    """
    last = _last_record_date(upload)
    gap = max(0, int((today() - last).days)) if last is not None and not pd.isna(last) else 0
    wanted = max(MAX_FORECAST_HORIZON, gap + MAX_FORECAST_HORIZON)
    return int(min(MAX_EXTENDED_HORIZON, int(np.ceil(wanted / 14.0)) * 14))


def _signature(upload) -> str:
    return f"{_signature_file(upload)}|h{needed_horizon(upload)}"


def _key(upload) -> str:
    return f"{upload.id}|{_signature(upload)}|{MODEL_VERSION}"


def _lock_for(key):
    with _cache_lock:
        return _build_locks.setdefault(key, threading.Lock())


def _remember(key, value):
    with _cache_lock:
        _cache[key] = value
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)


def _artifact_path(business_id, run_id) -> Path:
    return MODEL_DIR / str(business_id) / f"{run_id}.joblib"


def _load_run(record: ForecastRun) -> dict:
    if record.status != "ready":
        raise ForecastUnavailable(record.error or "Forecast is unavailable for this dataset.")
    summary = json.loads(record.summary_json or "{}")
    summary["forecast"] = json.loads(record.forecast_json or "[]")
    summary["evaluation_rows"] = json.loads(record.evaluation_rows_json or "[]")
    summary["run_id"] = record.id
    summary["generated_at"] = record.created_at.isoformat() if record.created_at else None
    summary["upload_id"] = record.upload_id
    return summary


def get_forecast_run(db, upload, force: bool = False) -> dict:
    """Return the shared forecast run for this processed upload (train if needed)."""
    if upload is None:
        raise ForecastUnavailable("No validated sales history is available. Upload and process sales data first.")
    key = _key(upload)
    signature = _signature(upload)

    if not force:
        with _cache_lock:
            cached = _cache.get(key)
        if cached is not None:
            if isinstance(cached, ForecastUnavailable):
                raise cached
            return cached

    with _lock_for(key):
        if not force:
            with _cache_lock:
                cached = _cache.get(key)
            if cached is not None:
                if isinstance(cached, ForecastUnavailable):
                    raise cached
                return cached
            record = (
                db.query(ForecastRun)
                .filter(
                    ForecastRun.business_id == upload.business_id,
                    ForecastRun.upload_id == upload.id,
                    ForecastRun.data_signature == signature,
                    ForecastRun.model_version == MODEL_VERSION,
                )
                .order_by(ForecastRun.created_at.desc())
                .first()
            )
            if record is not None:
                try:
                    result = _load_run(record)
                except ForecastUnavailable as error:
                    _remember(key, error)
                    raise
                _remember(key, result)
                return result

        data = read_business_data(upload)
        run_id = str(uuid.uuid4())
        started = datetime.utcnow()
        try:
            result = forecast_business(data, needed_horizon(upload), max_panel_rows=settings.MAX_FORECAST_PANEL_ROWS)
        except ValueError as error:
            record = ForecastRun(
                id=run_id, business_id=upload.business_id, upload_id=upload.id,
                data_signature=signature, model_version=MODEL_VERSION,
                status="failed", error=str(error), created_at=started,
            )
            db.add(record)
            db.commit()
            failure = ForecastUnavailable(str(error))
            _remember(key, failure)
            raise failure from error

        artifacts = result.pop("_artifacts", None)
        forecast_rows = result.pop("forecast")
        evaluation_rows = result.pop("evaluation_rows")
        record = ForecastRun(
            id=run_id, business_id=upload.business_id, upload_id=upload.id,
            data_signature=signature, model_version=MODEL_VERSION, status="ready",
            sales_measure=result.get("sales_measure"),
            summary_json=json.dumps(result, default=str),
            forecast_json=json.dumps(forecast_rows),
            evaluation_rows_json=json.dumps(evaluation_rows),
            training_seconds=int(result.get("processing_seconds") or 0),
            created_at=started,
        )
        db.add(record)
        db.commit()
        if artifacts is not None:
            try:
                path = _artifact_path(upload.business_id, run_id)
                path.parent.mkdir(parents=True, exist_ok=True)
                joblib.dump(artifacts, path, compress=3)
            except Exception as error:  # explanations degrade gracefully
                print("Could not store forecast model artifact:", repr(error))
        _prune_old_runs(db, upload.business_id, keep=3)
        loaded = _load_run(record)
        _remember(key, loaded)
        return loaded


def _prune_old_runs(db, business_id, keep=3):
    """Keep the newest runs per business; remove older rows and model files."""
    try:
        old = (
            db.query(ForecastRun)
            .filter(ForecastRun.business_id == business_id)
            .order_by(ForecastRun.created_at.desc())
            .offset(keep)
            .all()
        )
        for record in old:
            path = _artifact_path(business_id, record.id)
            if path.is_file():
                path.unlink()
            db.delete(record)
        if old:
            db.commit()
    except Exception as error:
        db.rollback()
        print("Forecast run pruning skipped:", repr(error))


def latest_run_record(db, business_id):
    return (
        db.query(ForecastRun)
        .filter(ForecastRun.business_id == business_id)
        .order_by(ForecastRun.created_at.desc())
        .first()
    )


def load_artifacts(run: dict, business_id):
    path = _artifact_path(business_id, run.get("run_id"))
    if not path.is_file():
        return None
    try:
        return joblib.load(path)
    except Exception:
        return None


# ------------------------------------------------------------------
# Slicing helpers shared by the API modules
# ------------------------------------------------------------------

def forecast_frame(run: dict, horizon: int | None = None, store_nbr=None, family=None, start=None) -> pd.DataFrame:
    """Forecast rows, optionally from `start` (a date) for `horizon` days."""
    frame = pd.DataFrame(run.get("forecast") or [])
    if frame.empty:
        return pd.DataFrame(columns=["date", "store_nbr", "family", "predicted_sales", "baseline_sales", "lower_bound", "upper_bound"])
    frame["date"] = pd.to_datetime(frame["date"])
    first = frame["date"].min() if start is None else max(pd.Timestamp(start).normalize(), frame["date"].min())
    frame = frame[frame["date"] >= first]
    if horizon:
        frame = frame[frame["date"] <= first + pd.Timedelta(days=int(horizon) - 1)]
    if store_nbr is not None:
        frame = frame[frame["store_nbr"] == int(store_nbr)]
    if family:
        frame = frame[frame["family"].astype(str) == str(family)]
    return frame.reset_index(drop=True)


def forecast_coverage(run: dict):
    """(first forecast day, last forecast day) of a run."""
    rows = run.get("forecast") or []
    if not rows:
        return None, None
    dates = [row["date"] for row in rows]
    return pd.Timestamp(min(dates)), pd.Timestamp(max(dates))


def operational_start(run: dict):
    """First day for stock calculations: today when the run reaches it.

    Current stock describes today, so demand is taken from today onward. If the
    sales history is so old that the run cannot reach today, the window starts
    the day after the last record (and the UI shows a freshness warning).
    """
    first, last = forecast_coverage(run)
    if first is None:
        return None
    now = today()
    if now <= first:
        return first
    if now + pd.Timedelta(days=13) <= last:
        return now
    return first


def evaluation_frame(run: dict, store_nbr=None, family=None) -> pd.DataFrame:
    frame = pd.DataFrame(run.get("evaluation_rows") or [])
    if frame.empty:
        return frame
    frame["date"] = pd.to_datetime(frame["date"])
    if store_nbr is not None:
        frame = frame[frame["store_nbr"] == int(store_nbr)]
    if family:
        frame = frame[frame["family"].astype(str) == str(family)]
    return frame.reset_index(drop=True)


def metrics_for(frame: pd.DataFrame) -> dict:
    if frame is None or frame.empty:
        return {"mae": None, "wape": None, "baseline_mae": None, "baseline_wape": None, "improvement_pct": None,
                "period_wape": None, "baseline_period_wape": None}
    actual = frame["actual_sales"]
    total = float(actual.sum())
    model_wape = float(wape(actual, frame["forecast_sales"])) if total > 0 else None
    base_wape = float(wape(actual, frame["baseline_sales"])) if total > 0 else None
    period = frame.groupby(["store_nbr", "family"])[["actual_sales", "forecast_sales", "baseline_sales"]].sum()
    period_total = float(period["actual_sales"].sum())
    return {
        "period_wape": round(float((period["actual_sales"] - period["forecast_sales"]).abs().sum() / period_total * 100), 4) if period_total > 0 else None,
        "baseline_period_wape": round(float((period["actual_sales"] - period["baseline_sales"]).abs().sum() / period_total * 100), 4) if period_total > 0 else None,
        "mae": round(float(mae(actual, frame["forecast_sales"])), 4),
        "wape": round(model_wape, 4) if model_wape is not None else None,
        "baseline_mae": round(float(mae(actual, frame["baseline_sales"])), 4),
        "baseline_wape": round(base_wape, 4) if base_wape is not None else None,
        "improvement_pct": (
            round((base_wape - model_wape) / base_wape * 100, 2)
            if base_wape and model_wape is not None else None
        ),
    }


def confidence_from_wape(value):
    if value is None:
        return "low"
    if value < 20:
        return "high"
    if value < 40:
        return "medium"
    return "low"


def explain_point(run: dict, business_id, store_nbr: int, family: str, date) -> list[dict]:
    """Local occlusion attribution with the actual trained model.

    For each feature, the value is replaced by its typical (median) training
    value and the forecast is recomputed. The change in the forecast is the
    factor's contribution for this specific prediction (positive = raises).
    """
    artifacts = load_artifacts(run, business_id)
    if not artifacts:
        return []
    model = artifacts["model"]
    rows = artifacts["future_features"]
    rows = rows[
        (rows["store_nbr"] == int(store_nbr))
        & (rows["family"].astype(str) == str(family))
        & (pd.to_datetime(rows["date"]).dt.normalize() == pd.Timestamp(date).normalize())
    ]
    if rows.empty:
        return []
    features = list(getattr(model, "optistock_feature_columns_", []))
    base_row = rows[features].iloc[[0]]
    baseline_prediction = float(np.clip(model.predict(base_row), 0, None)[0])
    reference = artifacts.get("reference_values") or {}
    factors = []
    for feature in features:
        if feature not in reference or pd.isna(reference.get(feature)):
            continue
        changed = base_row.copy()
        changed[feature] = reference[feature]
        delta = baseline_prediction - float(np.clip(model.predict(changed), 0, None)[0])
        if abs(delta) < 1e-6:
            continue
        value = base_row[feature].iloc[0]
        factors.append({
            "feature": feature,
            "importance": round(abs(delta), 4),
            "contribution": round(delta, 4),
            "direction": "up" if delta > 0 else "down",
            "value": None if pd.isna(value) else round(float(value), 4),
            "typical_value": round(float(reference[feature]), 4),
        })
    factors.sort(key=lambda item: item["importance"], reverse=True)
    return factors[:6]
