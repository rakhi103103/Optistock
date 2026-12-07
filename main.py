import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from src.data.clean import load_and_clean
from src.features.build import add_calendar_features, add_history_features, add_holiday_flag
from src.forecasting.metrics import mae, wape

data = load_and_clean("data/sample/train.csv")
print("cleaned data:", data.shape)

# 1. split by time: the past is train, the last 16 days are test
test_start = "2017-07-31"
train_set = data[data["date"] < test_start]
test_set = data[data["date"] >= test_start].copy()
print("train:", train_set.shape, "test:", test_set.shape)

# 2. the last known week (24 to 30 July)
last_week = train_set[train_set["date"] >= "2017-07-24"].copy()

# 3. weekday tags: each table gets them from its own date column
last_week["weekday"] = last_week["date"].dt.day_of_week
test_set["weekday"] = test_set["date"].dt.day_of_week

# 4. lookup table: last week's sales, renamed as the guess
lookup = last_week[["store_nbr", "family", "weekday", "sales"]].rename(columns={"sales": "baseline"})

# 5. each test row fetches its matching guess (like VLOOKUP)
baseline_df = pd.merge(test_set, lookup, on=["store_nbr", "family", "weekday"])
print("rows:", len(baseline_df), "missing guesses:", baseline_df["baseline"].isnull().sum())

# 6. how wrong is the lazy rule?
baseline_mae = mae(baseline_df["sales"], baseline_df["baseline"])
baseline_wape = wape(baseline_df["sales"], baseline_df["baseline"])
print("baseline MAE:", baseline_mae)
print("baseline WAPE:", baseline_wape)

# 7. build the clues (features) on the whole cleaned table
feat = add_calendar_features(data)
feat = add_history_features(feat)
feat = add_holiday_flag(feat, "data/sample/holidays_events.csv")
feat["family_code"] = feat["family"].astype("category").cat.codes
print("feature table:", feat.shape)
print(feat.isnull().sum())

FEATURES = ["store_nbr", "family_code", "weekday", "month", "day_of_month",
"onpromotion", "is_national_holiday", "lag_21", "lag_28", "roll_mean_28"]

# 8. same time split as before
train_f = feat[feat["date"] < test_start]
test_f = feat[feat["date"] >= test_start]

# 9. learn from the past, then guess the 16 hidden days
model = HistGradientBoostingRegressor(max_iter=100, learning_rate=0.1,
categorical_features=["store_nbr", "family_code"], random_state=0)
model.fit(train_f[FEATURES], train_f["sales"])
pred = model.predict(test_f[FEATURES]).clip(min=0)

# 10. compare the lazy rule with the model
print("baseline  MAE:", baseline_mae, "WAPE:", baseline_wape)
print("model     MAE:", mae(test_f["sales"], pred), "WAPE:", wape(test_f["sales"], pred))

test_f = test_f.copy()
test_f["pred"] = pred
test_f["abs_error"] = (test_f["sales"] - test_f["pred"]).abs()
by_family = test_f.groupby("family")[["abs_error", "sales"]].sum()
by_family["model_wape"] = by_family["abs_error"] / by_family["sales"] * 100

baseline_df["abs_error"] = (baseline_df["sales"] - baseline_df["baseline"]).abs()
b = baseline_df.groupby("family")[["abs_error", "sales"]].sum()
by_family["baseline_wape"] = b["abs_error"] / b["sales"] * 100

print(by_family[["model_wape", "baseline_wape"]].sort_values("model_wape", ascending=False).head(10))
print("families where the model wins:", (by_family["model_wape"] < by_family["baseline_wape"]).sum(), "of", len(by_family))


for fam in ["BOOKS", "BABY CARE", "HOME APPLIANCES"]:
    t = test_f[test_f["family"] == fam]
    b = baseline_df[baseline_df["family"] == fam]
    print(fam, "| rows:", len(t), "| real total:", t["sales"].sum(),
          "| model total:", t["pred"].sum(), "| baseline total:", b["baseline"].sum())
    print("   average model guess per row:", t["pred"].mean(),
          "| rows with real sales > 0:", (t["sales"] > 0).sum())

total_err = by_family["abs_error"].sum()
by_family["share_of_model_error"] = by_family["abs_error"] / total_err * 100
print(by_family["share_of_model_error"].sort_values(ascending=False).head(10))