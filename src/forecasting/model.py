import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

BASE_FEATURES = [
    "store_nbr", "family_code", "weekday", "month", "day_of_month",
    "onpromotion", "is_national_holiday", "lag_21", "lag_28", "roll_mean_28",
]

# These columns are included only when the uploaded business data actually
# contains useful variation. The model remains HistGradientBoostingRegressor.
OPTIONAL_FEATURES = ["current_price", "unit_cost", "pack_size", "product_category_code"]
CATEGORICAL_FEATURES = ["store_nbr", "family_code", "product_category_code"]
FEATURES = BASE_FEATURES


def _feature_columns(frame):
    missing = [column for column in BASE_FEATURES if column not in frame.columns]
    if missing:
        raise ValueError("Forecast feature data is missing: " + ", ".join(missing))

    optional = [
        column for column in OPTIONAL_FEATURES
        if column in frame.columns
        and frame[column].notna().any()
        and frame[column].nunique(dropna=True) > 1
    ]
    return BASE_FEATURES + optional


def fit_model(train_df):
    features = _feature_columns(train_df)
    model = HistGradientBoostingRegressor(
        max_iter=100,
        learning_rate=0.1,
        categorical_features=[name for name in CATEGORICAL_FEATURES if name in features],
        random_state=0,
    )
    model.fit(train_df[features], train_df["sales"])
    # Store the exact training schema on this fitted estimator so prediction
    # always uses the same feature order and never silently changes the model.
    model.optistock_feature_columns_ = features
    return model


def predict(model, frame):
    features = getattr(model, "optistock_feature_columns_", BASE_FEATURES)
    missing = [column for column in features if column not in frame.columns]
    if missing:
        raise ValueError("Prediction data is missing trained features: " + ", ".join(missing))
    prediction = model.predict(frame[features]).clip(min=0)
    # Retain the established slow-mover rule from the original model.
    if "roll_mean_28" in frame.columns:
        return np.where(frame["roll_mean_28"] < 1, frame["roll_mean_28"].fillna(0), prediction)
    return prediction
