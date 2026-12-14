import pandas as pd

HORIZON = 16  # we forecast up to 16 days ahead, so every clue must look at least 16 days back


def add_calendar_features(df):
    out = df.copy()
    out["weekday"] = out["date"].dt.day_of_week
    out["month"] = out["date"].dt.month
    out["day_of_month"] = out["date"].dt.day
    return out


def add_history_features(df, extended=False):
    """Lagged demand features that never look inside the forecast horizon.

    Base features (always): lag_21, lag_28, roll_mean_28 (shifted 16 days).
    Extended features (business pipeline only, each still >= 16 days old):
      roll_mean_7  - mean of the 7 days ending 16 days earlier
      dow_mean_4w  - mean of the same weekday 21/28/35/42 days earlier
      lag_364      - same weekday one year earlier (only when history allows)
    """
    out = df.copy()
    out["series"] = out["store_nbr"].astype(str) + "_" + out["family"].astype(str)

    # one column per store-family, one row per calendar day (missing days become empty)
    wide = out.pivot(index="date", columns="series", values="sales")
    wide = wide.reindex(pd.date_range(wide.index.min(), wide.index.max()))
    wide.index.name = "date"

    feats = {
        "lag_21": wide.shift(21),
        "lag_28": wide.shift(28),
        "roll_mean_28": wide.rolling(28, min_periods=14).mean().shift(HORIZON),
    }
    if extended:
        feats["roll_mean_7"] = wide.rolling(7, min_periods=4).mean().shift(HORIZON)
        feats["dow_mean_4w"] = (
            pd.concat([wide.shift(k) for k in (21, 28, 35, 42)]).groupby(level=0).mean()
        )
        feats["roll_mean_56"] = wide.rolling(56, min_periods=21).mean().shift(HORIZON)
        if len(wide) > 120:
            feats["roll_mean_91"] = wide.rolling(91, min_periods=45).mean().shift(HORIZON)
        feats["expanding_mean"] = wide.expanding(min_periods=14).mean().shift(HORIZON)
        sold = (wide > 0).astype(float).where(wide.notna())
        feats["nonzero_rate_28"] = sold.rolling(28, min_periods=14).mean().shift(HORIZON)
        if len(wide) > 400:
            feats["lag_364"] = wide.shift(364)

    n_rows = len(out)
    for name, w in feats.items():
        w = w.copy()
        w.index.name = "date"
        w.columns.name = "series"
        long = w.stack(future_stack=True).dropna().rename(name).reset_index()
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
