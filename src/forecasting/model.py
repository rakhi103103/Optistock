import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

FEATURES = ["store_nbr", "family_code", "weekday", "month", "day_of_month",
            "onpromotion", "is_national_holiday", "lag_21", "lag_28", "roll_mean_28"]


def fit_model(train_df):
    model = HistGradientBoostingRegressor(max_iter=100, learning_rate=0.1,
                                          categorical_features=["store_nbr", "family_code"], random_state=0)
    model.fit(train_df[FEATURES], train_df["sales"])
    return model


def predict(model, df):
    p = model.predict(df[FEATURES]).clip(min=0)
    # slow-mover rule: if the 28-day average was below 1 unit per day, use that average
    return np.where(df["roll_mean_28"] < 1, df["roll_mean_28"], p)