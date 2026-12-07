import pandas as pd
import numpy as np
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


# numpy diagonsis

def fit_predict(train_df, test_df, variant):
    y = np.log1p(train_df["sales"]) if variant == "log1p" else train_df["sales"]
    loss = "poisson" if variant == "poisson" else "squared_error"
    m = HistGradientBoostingRegressor(loss=loss, max_iter=100, learning_rate=0.1,
                                      categorical_features=["store_nbr", "family_code"], random_state=0)
    m.fit(train_df[FEATURES], y)
    p = m.predict(test_df[FEATURES])
    if variant == "log1p":
        p = np.expm1(p)
    return p.clip(min=0)

# validation window: 15 to 30 July
val_start = "2017-07-15"
fit_part = feat[feat["date"] < val_start]
val_part = feat[(feat["date"] >= val_start) & (feat["date"] < test_start)]
print("validation days:", val_part["date"].nunique(), "rows:", len(val_part))

scores = {}
for variant in ["squared", "log1p", "poisson"]:
    p = fit_predict(fit_part, val_part, variant)
    scores[variant] = wape(val_part["sales"], p)
    print(variant, "validation MAE:", mae(val_part["sales"], p), "WAPE:", scores[variant])

best = min(scores, key=scores.get)
print("chosen variant:", best)

# retrain on everything before the test window, score the test window once
train_f = feat[feat["date"] < test_start]
test_f = feat[feat["date"] >= test_start].copy()
test_f["pred"] = fit_predict(train_f, test_f, best)
print("TEST MAE:", mae(test_f["sales"], test_f["pred"]), "WAPE:", wape(test_f["sales"], test_f["pred"]))

# per-family check again
test_f["abs_error"] = (test_f["sales"] - test_f["pred"]).abs()
baseline_df["abs_error"] = (baseline_df["sales"] - baseline_df["baseline"]).abs()
bf = test_f.groupby("family")[["abs_error", "sales"]].sum()
bf["model_wape"] = bf["abs_error"] / bf["sales"] * 100
bd = baseline_df.groupby("family")[["abs_error", "sales"]].sum()
bf["baseline_wape"] = bd["abs_error"] / bd["sales"] * 100
print(bf[["model_wape", "baseline_wape"]].sort_values("model_wape", ascending=False).head(10))
print("families where the model wins:", (bf["model_wape"] < bf["baseline_wape"]).sum(), "of", len(bf))
print("BOOKS model total:", test_f[test_f["family"] == "BOOKS"]["pred"].sum())

def apply_rule(df, p):
    return np.where(df["roll_mean_28"] < 1, df["roll_mean_28"], p)

# 1. does the rule help on the validation window?
p_val = fit_predict(fit_part, val_part, "squared")
p_val_rule = apply_rule(val_part, p_val)
print("validation WAPE model:", wape(val_part["sales"], p_val), "| with slow-mover rule:", wape(val_part["sales"], p_val_rule))
print("slow rows in validation:", int((val_part["roll_mean_28"] < 1).sum()))

# 2. score the test window once
test_f["pred_rule"] = apply_rule(test_f, test_f["pred"])
print("TEST WAPE model:", wape(test_f["sales"], test_f["pred"]), "| with rule:", wape(test_f["sales"], test_f["pred_rule"]))
test_f["abs_error_rule"] = (test_f["sales"] - test_f["pred_rule"]).abs()
bf2 = test_f.groupby("family")[["abs_error_rule", "sales"]].sum()
bf2["rule_wape"] = bf2["abs_error_rule"] / bf2["sales"] * 100
print("families where model+rule beats the baseline:", (bf2["rule_wape"] < bf["baseline_wape"]).sum(), "of", len(bf2))
print("BOOKS total with rule:", test_f[test_f["family"] == "BOOKS"]["pred_rule"].sum())