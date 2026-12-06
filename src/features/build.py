import pandas as pd

HORIZON = 16  # we forecast up to 16 days ahead, so every clue must look at least 16 days back


def add_calendar_features(df):
    out = df.copy()
    out["weekday"] = out["date"].dt.day_of_week
    out["month"] = out["date"].dt.month
    out["day_of_month"] = out["date"].dt.day
    return out


def add_history_features(df):
    out = df.copy()
    out["series"] = out["store_nbr"].astype(str) + "_" + out["family"]

    # one column per store-family, one row per calendar day (missing days become empty)
    wide = out.pivot(index="date", columns="series", values="sales")
    wide = wide.reindex(pd.date_range(wide.index.min(), wide.index.max()))
    wide.index.name = "date"

    feats = {
        "lag_21": wide.shift(21),
        "lag_28": wide.shift(28),
        "roll_mean_28": wide.rolling(28, min_periods=14).mean().shift(HORIZON),
    }
    n_rows = len(out)
    for name, w in feats.items():
        long = w.stack().rename(name).reset_index()
        out = out.merge(long, on=["date", "series"], how="left")
    assert len(out) == n_rows, "a merge changed the number of rows"
    return out.drop(columns="series")


def add_holiday_flag(df, holiday_path):
    h = pd.read_csv(holiday_path)
    h["date"] = pd.to_datetime(h["date"])
    national = h[(h["locale"] == "National")
                 & (h["type"].isin(["Holiday", "Transfer", "Additional", "Bridge"]))
                 & (~h["transferred"])]
    days = pd.DataFrame({"date": national["date"].drop_duplicates(), "is_national_holiday": 1})
    out = df.merge(days, on="date", how="left")
    out["is_national_holiday"] = out["is_national_holiday"].fillna(0).astype(int)
    return out