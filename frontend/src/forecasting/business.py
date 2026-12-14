"""Business-specific demand forecasting with HistGradientBoostingRegressor.

Pipeline (all steps run on the authenticated business's own processed upload):

    canonical sales rows (date, store_nbr, family, sales[, optional attributes])
      -> validation and data-quality report
      -> net daily aggregation per store/product (returns net against sales)
      -> daily zero-filling (a day without a sale record is a zero-demand day)
      -> leakage-safe lag features (>= 16 days old) + calendar + optional attributes
      -> chronological evaluation: train before the last 16 days, test on them
      -> ML vs. baseline (trailing 28-day mean) using MAE and WAPE
      -> final model trained on all known days -> future forecast
      -> prediction band from the evaluation residuals per product family

The estimator is the project's original HistGradientBoostingRegressor.
"""
from time import perf_counter

import numpy as np
import pandas as pd

from src.features.build import add_calendar_features, add_history_features
from src.forecasting.metrics import mae, wape
from src.forecasting.model import CONFIGS, DEFAULT_CONFIG, fit_model, predict

MODEL_HORIZON = 16          # chronological evaluation window / reliable horizon
MAX_FORECAST_HORIZON = 28   # default forecast length after the last record
MAX_EXTENDED_HORIZON = 120  # longest range (gap to today + forecast) supported
MIN_HISTORY_DAYS = 60       # calendar span needed for lags + a 16-day test window
MIN_OBSERVED_DAYS = 20      # distinct dates that actually contain records
MAX_PANEL_ROWS = 3_000_000  # dense series x days guard (overridable by caller)

# Optional business attributes that can legitimately help explain demand.
# Current stock is deliberately excluded because observed stock can censor sales.
OPTIONAL_DEMAND_FEATURES = ("current_price", "unit_cost", "pack_size")

# National holiday calendars are not inferred; a business may not supply one.
ASSUMPTIONS = [
    "A product/store/day without a sales record is treated as zero demand for that day.",
    "Returns are netted against sales on the same day; a negative daily net is treated as zero demand.",
    "Future promotions are assumed to be zero unless a future promotion schedule is supplied.",
    "The latest observed product price, unit cost and pack size are carried forward; future changes are not known.",
    "Current stock is not used as a demand predictor because stockouts can censor observed sales.",
    "National holiday information is unavailable unless supplied separately.",
]


def _frequency_check(dates):
    distinct = pd.Series(pd.to_datetime(dates).unique()).sort_values()
    if len(distinct) < 2:
        return
    span_days = int((distinct.iloc[-1] - distinct.iloc[0]).days) + 1
    coverage = len(distinct) / max(span_days, 1)
    median_gap = float(distinct.diff().dt.days.dropna().median())
    if coverage < 0.35 and median_gap >= 6:
        period = "monthly" if median_gap >= 27 else "weekly"
        raise ValueError(
            f"The sales dates look {period} (median gap {median_gap:.0f} days between records). "
            "OptiStock's demand model forecasts daily demand and needs daily (or transaction-level) "
            "sales records. Upload daily data, or transaction rows with their actual dates."
        )


def prepare_business_data(df, max_panel_rows=MAX_PANEL_ROWS):
    """Validate, aggregate and zero-fill canonical sales rows.

    Returns (daily_panel, quality_report). Raises ValueError with a message a
    business user can act on when the data cannot support forecasting.
    """
    required = {"date", "store_nbr", "family", "sales"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")

    data = df.copy()
    source_rows = len(data)
    data["date"] = pd.to_datetime(data["date"], errors="coerce").dt.normalize()
    data["store_nbr"] = pd.to_numeric(data["store_nbr"], errors="coerce")
    data["sales"] = pd.to_numeric(data["sales"], errors="coerce")
    data["family"] = data["family"].astype("string").str.strip()

    invalid = (
        data["date"].isna() | data["store_nbr"].isna() | data["family"].isna()
        | data["family"].eq("") | data["sales"].isna() | ~np.isfinite(data["sales"].fillna(0))
    )
    invalid_rows = int(invalid.sum())
    data = data.loc[~invalid].copy()
    if data.empty:
        raise ValueError("No valid sales records were found (every row is missing a date, product, store or sales value).")

    data["store_nbr"] = data["store_nbr"].astype("int64")
    negative_rows = int((data["sales"] < 0).sum())

    aggregations = {"sales": "sum"}
    if "onpromotion" in data.columns:
        data["onpromotion"] = pd.to_numeric(data["onpromotion"], errors="coerce")
        aggregations["onpromotion"] = "max"
    for feature in OPTIONAL_DEMAND_FEATURES:
        if feature in data.columns:
            data[feature] = pd.to_numeric(data[feature], errors="coerce")
            aggregations[feature] = "mean"
    if "product_category" in data.columns:
        data["product_category"] = data["product_category"].astype("string").str.strip()
        aggregations["product_category"] = "first"

    keys = ["store_nbr", "family"]
    rows_before_aggregation = len(data)
    data = data.groupby(["date"] + keys, as_index=False).agg(aggregations)
    duplicate_rows_combined = rows_before_aggregation - len(data)

    negative_days = int((data["sales"] < 0).sum())
    data["sales"] = data["sales"].clip(lower=0)

    _frequency_check(data["date"])

    first_date = data["date"].min()
    last_date = data["date"].max()
    span_days = int((last_date - first_date).days) + 1
    observed_days = int(data["date"].nunique())
    if span_days < MIN_HISTORY_DAYS or observed_days < MIN_OBSERVED_DAYS:
        raise ValueError(
            f"Forecasting needs at least {MIN_HISTORY_DAYS} calendar days of sales history "
            f"with records on at least {MIN_OBSERVED_DAYS} different days. This upload covers "
            f"{span_days} calendar day(s) with records on {observed_days} day(s)."
        )

    # Zero-fill: every series gets one row per day from its first record to the
    # business's last sales date.
    series = data.groupby(keys, as_index=False)["date"].min().rename(columns={"date": "first_date"})
    panel_rows = int(((last_date - series["first_date"]).dt.days + 1).sum())
    if panel_rows > max_panel_rows:
        raise ValueError(
            f"This dataset would create {panel_rows:,} daily product/store rows, above the "
            f"{max_panel_rows:,} supported by this server. Upload a shorter history or fewer products."
        )
    calendar = pd.DataFrame({"date": pd.date_range(first_date, last_date, freq="D")})
    dense = series.merge(calendar, how="cross")
    dense = dense.loc[dense["date"] >= dense["first_date"], ["date"] + keys]
    filled = dense.merge(data, on=["date"] + keys, how="left", validate="one_to_one")
    zero_filled_days = int(filled["sales"].isna().sum())
    filled["sales"] = filled["sales"].fillna(0.0)

    # Attributes are facts about the product, not daily events: carry the last
    # observed value forward within each series (never backward into the past).
    filled = filled.sort_values(keys + ["date"]).reset_index(drop=True)
    carry = [c for c in (*OPTIONAL_DEMAND_FEATURES, "product_category") if c in filled.columns]
    if carry:
        filled[carry] = filled.groupby(keys)[carry].ffill()
    if "onpromotion" not in filled.columns:
        filled["onpromotion"] = 0
    else:
        # A zero-filled day has no promotion record; treat as not promoted.
        filled["onpromotion"] = filled["onpromotion"].fillna(0)

    quality = {
        "source_rows": int(source_rows),
        "invalid_rows_excluded": invalid_rows,
        "duplicate_rows_combined": int(duplicate_rows_combined),
        "rows_with_negative_quantity": negative_rows,
        "days_with_negative_net_set_to_zero": negative_days,
        "zero_filled_days": zero_filled_days,
        "series": int(len(series)),
        "stores": int(series["store_nbr"].nunique()),
        "products": int(series["family"].nunique()),
        "history_start": first_date.strftime("%Y-%m-%d"),
        "history_end": last_date.strftime("%Y-%m-%d"),
        "calendar_days": span_days,
        "observed_days": observed_days,
        "panel_rows": int(len(filled)),
    }
    return filled.sort_values(["store_nbr", "family", "date"]).reset_index(drop=True), quality


def build_business_features(data, horizon):
    """Calendar, lag and optional features for history + future rows."""
    last_date = data["date"].max()
    active = data[["store_nbr", "family"]].drop_duplicates()
    future_dates = pd.DataFrame({
        "date": pd.date_range(last_date + pd.Timedelta(days=1), periods=horizon, freq="D")
    })
    future = active.merge(future_dates, how="cross")
    future["sales"] = np.nan
    future["onpromotion"] = 0

    carry_forward = [c for c in (*OPTIONAL_DEMAND_FEATURES, "product_category") if c in data.columns]
    for feature in carry_forward:
        observed = data.dropna(subset=[feature]).sort_values("date")
        if observed.empty:
            continue
        latest = observed.groupby(["store_nbr", "family"], as_index=False).tail(1)[["store_nbr", "family", feature]]
        future = future.merge(latest, on=["store_nbr", "family"], how="left", validate="many_to_one")

    full = pd.concat([data, future], ignore_index=True)
    full = full.sort_values(["date", "store_nbr", "family"]).reset_index(drop=True)
    full = add_calendar_features(full)
    full = add_history_features(full, extended=True)
    full["is_national_holiday"] = 0

    # Pooled demand levels (all from already-shifted features, so no leakage):
    # sparse products borrow strength from the same product in other stores,
    # from the store as a whole and from their category.
    full["product_level_28"] = full.groupby(["date", "family"])["roll_mean_28"].transform("mean")
    full["store_level_28"] = full.groupby(["date", "store_nbr"])["roll_mean_28"].transform("mean")
    if "product_category" in full.columns:
        full["category_level_28"] = full.groupby(["date", "product_category"])["roll_mean_28"].transform("mean")

    # Consistent integer codes across historical and future rows.
    full["family_code"] = full["family"].astype("category").cat.codes
    full["store_code"] = full["store_nbr"].astype("category").cat.codes
    if "product_category" in full.columns:
        full["product_category_code"] = full["product_category"].astype("category").cat.codes
        full.loc[full["product_category"].isna(), "product_category_code"] = np.nan
    if "current_price" in full.columns:
        typical = full.groupby(["store_nbr", "family"])["current_price"].transform("median")
        full["price_ratio"] = full["current_price"] / typical.replace(0, np.nan)

    known = full[full["date"] <= last_date].copy()
    future_features = full[full["date"] > last_date].copy()
    return known, future_features, last_date


def _round(value, digits=4):
    return None if value is None or pd.isna(value) else round(float(value), digits)


LAG_FEATURE_AGE = {
    "lag_21": 21, "lag_28": 28, "dow_mean_4w": 21, "lag_364": 364,
    "roll_mean_28": 16, "roll_mean_7": 16, "roll_mean_56": 16, "roll_mean_91": 16,
    "expanding_mean": 16, "nonzero_rate_28": 16,
    "product_level_28": 16, "store_level_28": 16, "category_level_28": 16,
}

ORIGIN_FEATURES = ["horizon", "rm7_o", "rm28_o", "rm91_o", "nz28_o", "lag_dow_o", "dow4_o",
                   "product_rm28_o", "store_rm28_o"]


def origin_statistics(data):
    """Demand statistics 'as of' every date for every series (history only).

    A forecast made at origin date O for day O+h may use anything up to O.
    These tables are looked up at O, so each row only sees data that existed
    when the forecast would have been made.
    """
    frame = data[["date", "store_nbr", "family", "sales"]].copy()
    frame["series"] = frame["store_nbr"].astype(str) + "_" + frame["family"].astype(str)
    wide = frame.pivot(index="date", columns="series", values="sales")
    wide = wide.reindex(pd.date_range(wide.index.min(), wide.index.max()))
    wide.index.name = "date"
    sold = (wide > 0).astype(float).where(wide.notna())
    tables = {
        "rm7_o": wide.rolling(7, min_periods=3).mean(),
        "rm28_o": wide.rolling(28, min_periods=7).mean(),
        "nz28_o": sold.rolling(28, min_periods=7).mean(),
        "y_o": wide,
        "dow4_o": pd.concat([wide.shift(k) for k in (0, 7, 14, 21)]).groupby(level=0).mean(),
    }
    if len(wide) > 91:
        tables["rm91_o"] = wide.rolling(91, min_periods=45).mean()
    parts = []
    for name, table in tables.items():
        table = table.copy()
        table.columns.name = "series"
        parts.append(table.stack(future_stack=True).rename(name))
    stats = pd.concat(parts, axis=1).reset_index()
    keys = frame.drop_duplicates("series").set_index("series")[["store_nbr", "family"]]
    stats = stats.join(keys, on="series")
    stats["product_rm28_o"] = stats.groupby(["date", "family"])["rm28_o"].transform("mean")
    stats["store_rm28_o"] = stats.groupby(["date", "store_nbr"])["rm28_o"].transform("mean")
    return stats.drop(columns=["store_nbr", "family"])


def add_origin_features(frame, stats, origin=None, seed=0, max_horizon=MAX_FORECAST_HORIZON):
    """Attach horizon-aware features.

    origin=None (training): each row gets a random horizon 1..max_horizon and
    therefore its own origin date. origin=<date> (validation/test/future): all
    rows share that origin, exactly as in a real forecast.
    """
    out = frame.copy()
    if origin is None:
        horizon = np.random.default_rng(seed).integers(1, max_horizon + 1, len(out))
    else:
        horizon = (out["date"] - pd.Timestamp(origin)).dt.days.to_numpy()
    out["horizon"] = horizon
    # Calendar-lag features look a fixed number of days back from the target
    # day. When the forecast starts later than that look-back (h > lag), the
    # value would not exist at forecast time, so it is hidden in training and
    # prediction alike (no leakage, identical train/serve behaviour).
    for column, age in LAG_FEATURE_AGE.items():
        if column in out.columns:
            out.loc[horizon > age, column] = np.nan
    out["series"] = out["store_nbr"].astype(str) + "_" + out["family"].astype(str)
    out["__origin"] = out["date"] - pd.to_timedelta(horizon, unit="D")
    out["__dow_ref"] = out["date"] - pd.to_timedelta(7 * np.ceil(horizon / 7), unit="D")
    level_cols = [c for c in ("rm7_o", "rm28_o", "rm91_o", "nz28_o", "product_rm28_o", "store_rm28_o") if c in stats.columns]
    n = len(out)
    out = out.merge(stats[["date", "series"] + level_cols].rename(columns={"date": "__origin"}),
                    on=["__origin", "series"], how="left")
    weekday = stats[["date", "series", "y_o", "dow4_o"]].rename(columns={"date": "__dow_ref", "y_o": "lag_dow_o"})
    out = out.merge(weekday, on=["__dow_ref", "series"], how="left")
    assert len(out) == n, "origin feature merge changed the number of rows"
    out.index = frame.index
    return out.drop(columns=["__origin", "__dow_ref", "series"])


def _baseline(frame):
    """Simple rule: the series' average daily sales over the 28 days before the forecast origin."""
    source = frame["rm28_o"] if "rm28_o" in frame.columns else frame["roll_mean_28"]
    return pd.to_numeric(source, errors="coerce").fillna(0).clip(lower=0)


def _training_rows(known, stats, seeds=(0,), max_horizon=MAX_FORECAST_HORIZON):
    parts = [add_origin_features(known, stats, None, seed, max_horizon) for seed in seeds]
    rows = pd.concat(parts, ignore_index=True)
    return rows[rows["rm28_o"].notna() | rows["lag_28"].notna()]


def forecast_business(df, horizon=7, max_panel_rows=MAX_PANEL_ROWS):
    """Train, evaluate and forecast. Returns a JSON-safe dict.

    `horizon` is the number of days after the last sales record to forecast
    (up to MAX_EXTENDED_HORIZON so a stale dataset can still be forecast
    through today). The model is trained for exactly that range of days ahead.
    """
    total_start = perf_counter()
    if horizon < 1 or horizon > MAX_EXTENDED_HORIZON:
        raise ValueError(f"Forecast horizon must be between 1 and {MAX_EXTENDED_HORIZON} days.")
    train_horizon = max(MAX_FORECAST_HORIZON, int(horizon))

    measure = None
    if "sales_measure" in df.columns:
        measures = set(df["sales_measure"].dropna().astype(str).str.strip().str.lower())
        if len(measures) > 1:
            raise ValueError("Sales rows mix units and revenue. One forecast target must use one measure.")
        measure = next(iter(measures), None)

    data, quality = prepare_business_data(df, max_panel_rows=max_panel_rows)
    known, future_features, last_date = build_business_features(data, horizon)

    test_start = last_date - pd.Timedelta(days=MODEL_HORIZON - 1)
    origin = test_start - pd.Timedelta(days=1)
    stats = origin_statistics(data)
    # Small datasets get two random horizons per day for more training variety.
    seeds = (0, 1) if len(known) < 150_000 else (0,)
    train = _training_rows(known[known["date"] < test_start], stats, seeds, train_horizon)
    test = add_origin_features(known[known["date"] >= test_start], stats, origin)
    if train.empty or test.empty:
        raise ValueError("Not enough historical data for a chronological train/test evaluation.")

    selection = _select_configuration(known, test_start, stats)
    config, rule = selection["config"], selection["slow_mover_rule"]

    evaluation_model = fit_model(train, config, rule)
    test["predicted_sales"] = predict(evaluation_model, test)
    feature_importance = _permutation_importance(evaluation_model, test)
    test["baseline_sales"] = _baseline(test)

    actual_total = float(test["sales"].sum())
    evaluation_mae = float(mae(test["sales"], test["predicted_sales"]))
    evaluation_wape = float(wape(test["sales"], test["predicted_sales"])) if actual_total > 0 else None
    baseline_mae = float(mae(test["sales"], test["baseline_sales"]))
    baseline_wape = float(wape(test["sales"], test["baseline_sales"])) if actual_total > 0 else None
    improvement_pct = (
        (baseline_wape - evaluation_wape) / baseline_wape * 100
        if baseline_wape and evaluation_wape is not None else None
    )

    # Demand over the whole 16-day window per product/store: what stock
    # planning actually depends on (daily errors partly cancel out here).
    period = test.groupby(["store_nbr", "family"])[["sales", "predicted_sales", "baseline_sales"]].sum()
    period_total = float(period["sales"].sum())
    period_wape = float((period["sales"] - period["predicted_sales"]).abs().sum() / period_total * 100) if period_total > 0 else None
    period_baseline_wape = float((period["sales"] - period["baseline_sales"]).abs().sum() / period_total * 100) if period_total > 0 else None

    # Best daily WAPE that is achievable even with a perfect demand-rate
    # forecast, if daily sales behave like Poisson counts around that rate.
    noise_floor = _poisson_noise_floor(test["predicted_sales"], test["sales"])
    mean_daily = float(test["sales"].mean()) if len(test) else None

    # Prediction band: 10th/90th percentile of evaluation residuals per family
    # (falls back to the overall residual distribution for sparse families).
    test["residual"] = test["sales"] - test["predicted_sales"]
    overall_q = test["residual"].quantile([0.1, 0.9]).tolist()
    band = test.groupby("family")["residual"].quantile([0.1, 0.9]).unstack()
    band.columns = ["q_low", "q_high"]
    counts = test.groupby("family").size()
    band.loc[counts[counts < 8].index, ["q_low", "q_high"]] = overall_q
    coverage = None
    if len(test):
        tb = test.merge(band, left_on="family", right_index=True, how="left")
        low = (tb["predicted_sales"] + tb["q_low"]).clip(lower=0)
        high = (tb["predicted_sales"] + tb["q_high"]).clip(lower=0)
        coverage = float(((tb["sales"] >= low) & (tb["sales"] <= high)).mean() * 100)

    final_model = fit_model(_training_rows(known, stats, seeds, train_horizon), config, rule)
    future_features = add_origin_features(future_features, stats, last_date)
    future_features["predicted_sales"] = np.clip(predict(final_model, future_features), 0, None)
    future_features["baseline_sales"] = _baseline(future_features)
    future_features = future_features.merge(band, left_on="family", right_index=True, how="left")
    future_features["q_low"] = future_features["q_low"].fillna(overall_q[0])
    future_features["q_high"] = future_features["q_high"].fillna(overall_q[1])
    future_features["lower_bound"] = (future_features["predicted_sales"] + future_features["q_low"]).clip(lower=0)
    future_features["upper_bound"] = (future_features["predicted_sales"] + future_features["q_high"]).clip(lower=0)
    future_features["upper_bound"] = np.maximum(future_features["upper_bound"], future_features["predicted_sales"])
    future_features["lower_bound"] = np.minimum(future_features["lower_bound"], future_features["predicted_sales"])

    forecast = future_features.sort_values(["date", "store_nbr", "family"])
    forecast_records = [
        {
            "date": row.date.strftime("%Y-%m-%d"),
            "store_nbr": int(row.store_nbr),
            "family": str(row.family),
            "predicted_sales": round(float(row.predicted_sales), 3),
            "baseline_sales": round(float(row.baseline_sales), 3),
            "lower_bound": round(float(row.lower_bound), 3),
            "upper_bound": round(float(row.upper_bound), 3),
        }
        for row in forecast[["date", "store_nbr", "family", "predicted_sales", "baseline_sales", "lower_bound", "upper_bound"]].itertuples(index=False)
    ]
    evaluation_rows = [
        {
            "date": row.date.strftime("%Y-%m-%d"),
            "store_nbr": int(row.store_nbr),
            "family": str(row.family),
            "actual_sales": round(float(row.sales), 3),
            "forecast_sales": round(float(row.predicted_sales), 3),
            "baseline_sales": round(float(row.baseline_sales), 3),
        }
        for row in test[["date", "store_nbr", "family", "sales", "predicted_sales", "baseline_sales"]].itertuples(index=False)
    ]
    evaluation_series = (
        test.groupby("date", as_index=False)[["sales", "predicted_sales", "baseline_sales"]].sum().sort_values("date")
    )
    by_family = []
    for family, group in test.groupby("family"):
        total = float(group["sales"].sum())
        by_family.append({
            "family": str(family),
            "wape": round(float(wape(group["sales"], group["predicted_sales"])), 4) if total > 0 else None,
            "baseline_wape": round(float(wape(group["sales"], group["baseline_sales"])), 4) if total > 0 else None,
            "actual_units": round(total, 2),
        })

    features = list(getattr(final_model, "optistock_feature_columns_", []))
    warnings = []
    if horizon > MODEL_HORIZON:
        warnings.append(
            f"Days {MODEL_HORIZON + 1}-{horizon} after the last record: the model is trained for these days, "
            f"but accuracy was measured on the first {MODEL_HORIZON} days only."
        )
    if quality["zero_filled_days"]:
        warnings.append(f"{quality['zero_filled_days']:,} product/store days had no sales record and were treated as zero sales.")
    if quality["rows_with_negative_quantity"]:
        warnings.append(f"{quality['rows_with_negative_quantity']:,} negative (return) rows were netted against same-day sales.")

    return {
        "model": "HistGradientBoostingRegressor",
        "model_type": "trained_machine_learning",
        "sales_measure": measure,
        "features_used": features,
        "business_attributes_used": [f for f in ("current_price", "price_ratio", "unit_cost", "pack_size", "product_category_code") if f in features],
        "training_rows": int(len(train)),
        "evaluation_rows_count": int(len(test)),
        "history_days": int(quality["calendar_days"]),
        "model_horizon_days": MODEL_HORIZON,
        "trained_horizon_days": int(train_horizon),
        "last_record_date": last_date.strftime("%Y-%m-%d"),
        "horizon_days": int(horizon),
        "processing_seconds": round(perf_counter() - total_start, 2),
        "data_quality": quality,
        "evaluation": {
            "mae": _round(evaluation_mae),
            "wape": _round(evaluation_wape),
            "baseline_mae": _round(baseline_mae),
            "baseline_wape": _round(baseline_wape),
            "improvement_pct": _round(improvement_pct, 2),
            "band_coverage_pct": _round(coverage, 2),
            "period_wape": _round(period_wape),
            "noise_floor_wape": _round(noise_floor, 2),
            "mean_daily_units_per_series": _round(mean_daily, 3),
            "baseline_period_wape": _round(period_baseline_wape),
            "model_configuration": config,
            "slow_mover_rule": rule,
            "selection": selection,
            "baseline_method": "Average daily sales of the 28 days before the forecast start (no test-period data).",
            "test_start": str(test_start.date()),
            "test_end": str(last_date.date()),
            "test_days": MODEL_HORIZON,
        },
        "evaluation_series": [
            {"date": row.date.strftime("%Y-%m-%d"), "actual_sales": round(float(row.sales), 2),
             "forecast_sales": round(float(row.predicted_sales), 2), "baseline_sales": round(float(row.baseline_sales), 2)}
            for row in evaluation_series.itertuples(index=False)
        ],
        "evaluation_rows": evaluation_rows,
        "by_family": by_family,
        "feature_importance": feature_importance,
        "assumptions": ASSUMPTIONS,
        "warnings": warnings,
        "forecast": forecast_records,
        # Not JSON: used by the service layer for per-forecast explanations.
        "_artifacts": {
            "model": final_model,
            "future_features": future_features[["date", "store_nbr", "family"] + features].copy(),
            "reference_values": train[features].median(numeric_only=True).to_dict(),
        },
    }


def _poisson_noise_floor(rate, actual):
    """Expected daily WAPE of a perfect rate forecast under Poisson noise (in %)."""
    from math import lgamma
    lam = np.clip(pd.to_numeric(rate, errors="coerce").fillna(0).to_numpy(dtype=float), 1e-9, None)
    total = float(pd.to_numeric(actual, errors="coerce").fillna(0).sum())
    if total <= 0 or len(lam) == 0:
        return None
    k = np.floor(lam)
    log_term = np.log(2) - lam + (k + 1) * np.log(lam) - np.array([lgamma(x + 1) for x in k])
    expected_abs_error = np.exp(log_term)
    return float(expected_abs_error.sum() / total * 100)


def _select_configuration(known, test_start, stats, validation_days=16, max_rows=150_000):
    """Pick the HGBR configuration on a validation window before the test window.

    Train on data before the validation window, score validation WAPE for each
    configuration with and without the slow-mover rule, keep the best. The test
    window is never used here.
    """
    val_start = test_start - pd.Timedelta(days=validation_days)
    fit_rows = _training_rows(known[known["date"] < val_start], stats)
    val_rows = add_origin_features(known[(known["date"] >= val_start) & (known["date"] < test_start)],
                                   stats, val_start - pd.Timedelta(days=1))
    default = {"config": DEFAULT_CONFIG, "slow_mover_rule": False, "method": "default_short_history",
               "validation_start": None, "candidates": []}
    if fit_rows["date"].nunique() < 14 or val_rows.empty or float(val_rows["sales"].sum()) <= 0:
        return default
    if len(fit_rows) > max_rows:
        fit_rows = fit_rows.sample(n=max_rows, random_state=0)
    total = float(val_rows["sales"].sum())
    keys = [val_rows["store_nbr"], val_rows["family"]]
    actual_period = val_rows["sales"].groupby(keys).sum()

    def score(prediction):
        """Equal weight on daily accuracy and 16-day total (planning) accuracy."""
        prediction = pd.Series(np.asarray(prediction, dtype=float), index=val_rows.index)
        daily = float(np.abs(val_rows["sales"] - prediction).sum() / total * 100)
        period = float((actual_period - prediction.groupby(keys).sum()).abs().sum() / total * 100)
        return daily, period, (daily + period) / 2

    results = []
    for name in CONFIGS:
        try:
            model = fit_model(fit_rows, name, slow_mover_rule=False)
        except Exception:
            continue
        for rule in (False, True):
            model.optistock_slow_mover_rule_ = rule
            daily, period, combined = score(predict(model, val_rows))
            results.append({"config": name, "slow_mover_rule": rule, "validation_wape": round(daily, 3),
                            "validation_period_wape": round(period, 3), "score": round(combined, 3)})
    if not results:
        return default
    best = min(results, key=lambda item: item["score"])
    baseline = float(np.abs(val_rows["sales"] - _baseline(val_rows)).sum() / total * 100)
    return {"config": best["config"], "slow_mover_rule": best["slow_mover_rule"], "method": "validation_wape",
            "validation_start": str(val_start.date()), "validation_baseline_wape": round(baseline, 3),
            "candidates": sorted(results, key=lambda item: item["score"])}


def _permutation_importance(model, test, max_rows=20000, repeats=3):
    """Held-out permutation importance (increase in MAE when a feature is shuffled)."""
    from sklearn.inspection import permutation_importance

    features = list(getattr(model, "optistock_feature_columns_", []))
    if not features or test.empty:
        return []
    sample = test.sample(n=min(len(test), max_rows), random_state=0) if len(test) > max_rows else test
    try:
        result = permutation_importance(
            model, sample[features], sample["sales"], n_repeats=repeats,
            random_state=0, scoring="neg_mean_absolute_error",
        )
    except Exception:
        return []
    rows = [
        {"feature": name, "importance": round(float(result.importances_mean[i]), 5),
         "std": round(float(result.importances_std[i]), 5)}
        for i, name in enumerate(features)
    ]
    rows.sort(key=lambda row: row["importance"], reverse=True)
    return rows
