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
        data["onpromotion"] = pd.to_numeric(
            data["onpromotion"], errors="coerce"
        ).fillna(0)
        aggregations["onpromotion"] = "max"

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

    # Future promotions are unknown unless supplied
    # by a separate future-promotion data source.
    future["onpromotion"] = 0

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

    evaluation_mae = float(
        mae(test["sales"], test["predicted_sales"])
    )

    evaluation_wape = (
        float(wape(test["sales"], test["predicted_sales"]))
        if test["sales"].sum() > 0
        else None
    )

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

    forecast = (
        future_features[
            ["date", "store_nbr", "family", "predicted_sales"]
        ]
        .sort_values(["date", "store_nbr", "family"])
    )

    start = perf_counter()
    forecast_records = [
        {
            "date": row.date.strftime("%Y-%m-%d"),
            "store_nbr": int(row.store_nbr),
            "family": str(row.family),
            "predicted_sales": round(float(row.predicted_sales), 2)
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
            "test_start": str(test_start.date()),
            "test_end": str(last_date.date())
        },
        "assumptions": [
            "Future promotions are assumed to be zero.",
            "National holiday information is unavailable unless supplied separately."
        ],
        "forecast": forecast_records
    }

