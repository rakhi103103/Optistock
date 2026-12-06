import pandas as pd
from src.data.clean import load_and_clean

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
error = (baseline_df["sales"] - baseline_df["baseline"]).abs()
mae = error.mean()
wape = error.sum() / baseline_df["sales"].sum() * 100
print("baseline MAE:", mae)
print("baseline WAPE:", wape)