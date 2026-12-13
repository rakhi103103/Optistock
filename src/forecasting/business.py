from time import perf_counter
import numpy as np
import pandas as pd

from src.features.build import (
    add_calendar_features,
    add_history_features,
)
from src.forecasting.model import fit_model, predict
from src.forecasting.metrics import mae, wape


MODEL_HORIZON = 16  # Keep the 16-day chronological evaluation window.
MAX_FORECAST_HORIZON = 28
MIN_HISTORY_DAYS = 60

# Optional business attributes that can legitimately help explain demand.
# Current stock is deliberately excluded because observed stock can censor sales.
OPTIONAL_DEMAND_FEATURES = ("current_price", "unit_cost", "pack_size")


def prepare_business_data(df):
    """
    Convert an uploaded business CSV into daily
    store-family sales records.
    """

    required = {"date", "store_nbr", "family", "sales"}
    missing = required - set(df.columns)

    if missing:
        raise ValueError(
            f"Missing required columns: {', '.join(sorted(missing))}"
        )

    data = df.copy()

    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    data["store_nbr"] = pd.to_numeric(
        data["store_nbr"], errors="coerce"
    )
    data["sales"] = pd.to_numeric(
        data["sales"], errors="coerce"
    )

    data["family"] = data["family"].astype("string").str.strip()

    data = data.dropna(
        subset=["date", "store_nbr", "family", "sales"]
    ).copy()

    if data.empty:
        raise ValueError("No valid sales records were found.")

    if (data["sales"] < 0).any():
        raise ValueError("Sales cannot be negative.")

    data["store_nbr"] = data["store_nbr"].astype(int)

    # Combine duplicate records for the same day,
    # store and product family.
    aggregations = {"sales": "sum"}

    if "onpromotion" in data.columns:
        # Keep unknown historical promotion values missing. Only future
        # promotion values default to zero and are disclosed as an assumption.
        data["onpromotion"] = pd.to_numeric(
            data["onpromotion"], errors="coerce"
        )
        aggregations["onpromotion"] = "max"

    # Preserve actual, reviewed product attributes in the daily training data.
    # They are aggregated as observed values, never derived from sales/revenue.
    for feature in OPTIONAL_DEMAND_FEATURES:
        if feature in data.columns:
            data[feature] = pd.to_numeric(data[feature], errors="coerce")
            aggregations[feature] = "mean"

    if "product_category" in data.columns:
        data["product_category"] = data["product_category"].astype("string").str.strip()
        aggregations["product_category"] = "first"

    data = (
        data.groupby(
            ["date", "store_nbr", "family"],
            as_index=False
        )
        .agg(aggregations)
        .sort_values(["store_nbr", "family", "date"])
        .reset_index(drop=True)
    )

    if "onpromotion" not in data.columns:
        data["onpromotion"] = 0

    return data


def build_business_features(data, horizon):
    """
    Build features using the same feature engineering
    functions used by the original Favorita pipeline.
    """

    last_date = data["date"].max()

    # Include product families active during the recent
    # 28-day period.
    recent_start = last_date - pd.Timedelta(days=27)

    active = (
        data.loc[data["date"] >= recent_start,
                 ["store_nbr", "family"]]
        .drop_duplicates()
    )

    future_dates = pd.DataFrame({
        "date": pd.date_range(
            last_date + pd.Timedelta(days=1),
            periods=horizon,
            freq="D"
        )
    })

    future = active.merge(future_dates, how="cross")
    future["sales"] = np.nan

    # Future promotions are unknown unless supplied by a separate future file.
    future["onpromotion"] = 0

    # For reviewed product attributes with no future schedule, carry forward
    # the last actual observation for that store/product. This is an explicit
    # persistence assumption, not a claim that the value cannot change.
    carry_forward_features = list(OPTIONAL_DEMAND_FEATURES)
    if "product_category" in data.columns:
        carry_forward_features.append("product_category")
    for feature in carry_forward_features:
        if feature not in data.columns:
            continue
        observed = data.dropna(subset=[feature]).sort_values("date")
        if observed.empty:
            continue
        latest = (
            observed.groupby(["store_nbr", "family"], as_index=False)
            .tail(1)[["store_nbr", "family", feature]]
        )
        future = future.merge(
            latest, on=["store_nbr", "family"], how="left", validate="many_to_one"
        )

    full = pd.concat(
        [data, future],
        ignore_index=True
    )

    full = full.sort_values(
        ["date", "store_nbr", "family"]
    ).reset_index(drop=True)

    full = add_calendar_features(full)
    full = add_history_features(full)

    # The business upload does not necessarily contain
    # a national holiday calendar.
    # Do not pretend unknown holidays are known.
    full["is_national_holiday"] = 0

    # Assign consistent family codes across historical
    # and future rows.
    full["family_code"] = (
        full["family"].astype("category").cat.codes
    )
    if "product_category" in full.columns:
        full["product_category_code"] = (
            full["product_category"].astype("category").cat.codes
        )

    known = full[full["date"] <= last_date].copy()
    future_features = full[full["date"] > last_date].copy()

    return known, future_features, last_date



def forecast_business(df, horizon=7):
    total_start = perf_counter()

    if horizon < 1 or horizon > MAX_FORECAST_HORIZON:
        raise ValueError(
            f"Forecast horizon must be between 1 and {MAX_FORECAST_HORIZON} days."
        )

    start = perf_counter()
    data = prepare_business_data(df)
    prepare_time = perf_counter() - start

    unique_days = data["date"].nunique()

    if unique_days < MIN_HISTORY_DAYS:
        raise ValueError(
            f"At least {MIN_HISTORY_DAYS} distinct days of sales history "
            f"are required. This upload has {unique_days}."
        )

    start = perf_counter()
    known, future_features, last_date = build_business_features(
        data, horizon
    )
    feature_time = perf_counter() - start

    test_start = last_date - pd.Timedelta(days=MODEL_HORIZON - 1)

    train = known[known["date"] < test_start]
    test = known[known["date"] >= test_start].copy()

    if train.empty or test.empty:
        raise ValueError(
            "Not enough historical data for chronological evaluation."
        )

    start = perf_counter()
    evaluation_model = fit_model(train)
    evaluation_training_time = perf_counter() - start

    start = perf_counter()
    test["predicted_sales"] = predict(evaluation_model, test)
    evaluation_prediction_time = perf_counter() - start

    # Transparent non-ML comparator: the trailing 28-day average feature,
    # shifted by the evaluation horizon so it contains no test-period sales.
    baseline_source = test["roll_mean_28"] if "roll_mean_28" in test.columns else test["lag_28"]
    test["baseline_sales"] = pd.to_numeric(baseline_source, errors="coerce").fillna(0).clip(lower=0)

    evaluation_mae = float(
        mae(test["sales"], test["predicted_sales"])
    )

    evaluation_wape = (
        float(wape(test["sales"], test["predicted_sales"]))
        if test["sales"].sum() > 0
        else None
    )
    baseline_mae = float(mae(test["sales"], test["baseline_sales"]))
    baseline_wape = (
        float(wape(test["sales"], test["baseline_sales"]))
        if test["sales"].sum() > 0 else None
    )
    improvement_pct = (
        ((baseline_wape - evaluation_wape) / baseline_wape) * 100
        if baseline_wape is not None and baseline_wape > 0 and evaluation_wape is not None
        else None
    )

    evaluation_series = (
        test.groupby("date", as_index=False)[["sales", "predicted_sales", "baseline_sales"]]
        .sum()
        .sort_values("date")
    )
    evaluation_records = [
        {"date": row.date.strftime("%Y-%m-%d"), "actual_sales": round(float(row.sales), 2),
         "forecast_sales": round(float(row.predicted_sales), 2), "baseline_sales": round(float(row.baseline_sales), 2)}
        for row in evaluation_series.itertuples(index=False)
    ]
    by_family_records = []
    for family, group in test.groupby("family"):
        total_actual = float(group["sales"].sum())
        by_family_records.append({
            "family": str(family),
            "wape": round(float(wape(group["sales"], group["predicted_sales"])), 4) if total_actual > 0 else None,
        })

    start = perf_counter()
    final_model = fit_model(known)
    final_training_time = perf_counter() - start

    start = perf_counter()
    future_features["predicted_sales"] = predict(
        final_model, future_features
    )
    future_prediction_time = perf_counter() - start

    future_features["predicted_sales"] = (
        future_features["predicted_sales"].clip(lower=0)
    )

    future_features["baseline_sales"] = pd.to_numeric(
        future_features.get("roll_mean_28", future_features.get("lag_28")), errors="coerce"
    ).fillna(0).clip(lower=0)

    forecast = (
        future_features[
            ["date", "store_nbr", "family", "predicted_sales", "baseline_sales"]
        ]
        .sort_values(["date", "store_nbr", "family"])
    )

    start = perf_counter()
    forecast_records = [
        {
            "date": row.date.strftime("%Y-%m-%d"),
            "store_nbr": int(row.store_nbr),
            "family": str(row.family),
            "predicted_sales": round(float(row.predicted_sales), 2),
            "baseline_sales": round(float(row.baseline_sales), 2)
        }
        for row in forecast.itertuples(index=False)
    ]
    response_time = perf_counter() - start

    total_time = perf_counter() - total_start

    print("\n========== OPTISTOCK PERFORMANCE ==========")
    print(f"Data preparation:       {prepare_time:.2f} seconds")
    print(f"Feature engineering:    {feature_time:.2f} seconds")
    print(f"Evaluation training:    {evaluation_training_time:.2f} seconds")
    print(f"Evaluation prediction:  {evaluation_prediction_time:.2f} seconds")
    print(f"Final model training:   {final_training_time:.2f} seconds")
    print(f"Future prediction:      {future_prediction_time:.2f} seconds")
    print(f"Response preparation:   {response_time:.2f} seconds")
    print(f"TOTAL:                  {total_time:.2f} seconds")
    print("===========================================\n")

    return {
        "model": "HistGradientBoostingRegressor",
        "model_type": "trained_machine_learning",
        "features_used": list(getattr(final_model, "optistock_feature_columns_", [])),
        "business_attributes_used": [
            feature for feature in OPTIONAL_DEMAND_FEATURES
            if feature in getattr(final_model, "optistock_feature_columns_", [])
        ],
        "training_rows": int(len(train)),
        "evaluation_rows": int(len(test)),
        "history_days": int(unique_days),
        "processing_seconds": round(total_time, 2),
        "evaluation": {
            "mae": round(evaluation_mae, 4),
            "wape": (
                round(evaluation_wape, 4)
                if evaluation_wape is not None
                else None
            ),
            "baseline_mae": round(baseline_mae, 4),
            "baseline_wape": round(baseline_wape, 4) if baseline_wape is not None else None,
            "improvement_pct": round(improvement_pct, 2) if improvement_pct is not None else None,
            "test_start": str(test_start.date()),
            "test_end": str(last_date.date())
        },
        "evaluation_series": evaluation_records,
        "by_family": by_family_records,
        "assumptions": [
            "Future promotions are assumed to be zero unless a future promotion schedule is supplied.",
            "The latest observed product price, unit cost and pack size are carried forward when those attributes are available; future changes are not known.",
            "Current stock is not used as a demand predictor because stockouts can censor observed sales.",
            "National holiday information is unavailable unless supplied separately."
        ],
        "forecast": forecast_records
    }

