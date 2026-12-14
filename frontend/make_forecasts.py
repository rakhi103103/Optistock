import json
import os

import numpy as np
import pandas as pd

from src.data.clean import load_and_clean
from src.features.build import add_calendar_features, add_history_features, add_holiday_flag
from src.forecasting.metrics import mae, wape
from src.forecasting.model import fit_model, predict

HORIZON = 16

data = load_and_clean("data/sample/train.csv")
last_date = data["date"].max()
test_start = last_date - pd.Timedelta(days=HORIZON - 1)   # first hidden day (31 July)
val_start = test_start - pd.Timedelta(days=HORIZON)       # first validation day (15 July)

# 1. add the next 16 days (no sales yet) so features can be built for them
active = data[data["date"] == last_date][["store_nbr", "family"]]
future_days = pd.DataFrame({"date": pd.date_range(last_date + pd.Timedelta(days=1), periods=HORIZON)})
future = active.merge(future_days, how="cross")
future["sales"] = np.nan
future["onpromotion"] = 0          # assumption: future promotions are not known
full = pd.concat([data, future], ignore_index=True)

feat = add_calendar_features(full)
feat = add_history_features(feat)
feat = add_holiday_flag(feat, "data/sample/holidays_events.csv")
feat["family_code"] = feat["family"].astype("category").cat.codes
feat["store_code"] = feat["store_nbr"].astype("category").cat.codes
known = feat[feat["date"] <= last_date]
fut = feat[feat["date"] > last_date].copy()
print("known rows:", len(known), "future rows:", len(fut))

# 2. error band per family, learned from the validation window
val = known[(known["date"] >= val_start) & (known["date"] < test_start)].copy()
val["pred"] = predict(fit_model(known[known["date"] < val_start]), val)
val["resid"] = val["sales"] - val["pred"]
band = val.groupby("family")["resid"].quantile([0.1, 0.9]).unstack()
band.columns = ["q_low", "q_high"]

# 3. backtest: the last 16 days, with model, baseline and band
fit_b = known[known["date"] < test_start]
test = known[known["date"] >= test_start].copy()
test["forecast_sales"] = predict(fit_model(fit_b), test)

last_week = fit_b[fit_b["date"] >= test_start - pd.Timedelta(days=7)]
lookup = last_week[["store_nbr", "family", "weekday", "sales"]].rename(columns={"sales": "baseline_sales"})
n = len(test)
test = test.merge(lookup, on=["store_nbr", "family", "weekday"], how="left")
test = test.merge(band, left_on="family", right_index=True, how="left")
assert len(test) == n, "a merge changed the number of rows"
test["lower_bound"] = (test["forecast_sales"] + test["q_low"]).clip(lower=0)
test["upper_bound"] = test["forecast_sales"] + test["q_high"]

inside = ((test["sales"] >= test["lower_bound"]) & (test["sales"] <= test["upper_bound"])).mean() * 100
print("share of real values inside the band (test):", round(inside, 1), "%")
print("model MAE", mae(test["sales"], test["forecast_sales"]), "WAPE", wape(test["sales"], test["forecast_sales"]))
print("baseline MAE", mae(test["sales"], test["baseline_sales"]), "WAPE", wape(test["sales"], test["baseline_sales"]))

# 4. real forecast: train on everything known, predict the next 16 days
fut["forecast_sales"] = predict(fit_model(known), fut)
fut = fut.merge(band, left_on="family", right_index=True, how="left")
fut["lower_bound"] = (fut["forecast_sales"] + fut["q_low"]).clip(lower=0)
fut["upper_bound"] = fut["forecast_sales"] + fut["q_high"]

# 5. save for the API
os.makedirs("data/processed", exist_ok=True)
fut[["date", "store_nbr", "family", "forecast_sales", "lower_bound", "upper_bound"]].to_csv(
    "data/processed/forecast_future.csv", index=False)
test[["date", "store_nbr", "family", "sales", "forecast_sales", "baseline_sales", "lower_bound", "upper_bound"]] \
    .rename(columns={"sales": "actual_sales"}).to_csv("data/processed/backtest.csv", index=False)
metrics = {
    "test_start": str(test_start.date()), "test_end": str(last_date.date()),
    "model_mae": float(mae(test["sales"], test["forecast_sales"])),
    "model_wape": float(wape(test["sales"], test["forecast_sales"])),
    "baseline_mae": float(mae(test["sales"], test["baseline_sales"])),
    "baseline_wape": float(wape(test["sales"], test["baseline_sales"])),
    "band_coverage_pct": float(inside),
}
with open("data/processed/metrics.json", "w") as f:
    json.dump(metrics, f, indent=2)
print("saved:", metrics)