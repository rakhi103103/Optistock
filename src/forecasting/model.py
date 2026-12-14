"""OptiStock demand model: HistGradientBoostingRegressor.

The estimator is unchanged from the original project. What changed is how the
feature list is chosen:

* Base features are always present (calendar + lagged history).
* Optional features are used only when the uploaded business data actually
  contains them with real variation.
* Categorical encoding is used only when a feature has at most 255 distinct
  values. scikit-learn's HistGradientBoostingRegressor rejects categorical
  features with higher cardinality, which previously made training fail for
  any business with more than 255 products. Higher-cardinality identifiers are
  passed as ordinal codes instead (valid for tree models).
"""
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

BASE_FEATURES = [
    "store_code", "family_code", "weekday", "month", "day_of_month",
    "onpromotion", "is_national_holiday", "lag_21", "lag_28", "roll_mean_28",
]

# Used only when the data supports them (present, non-empty, non-constant).
OPTIONAL_FEATURES = [
    "roll_mean_7", "dow_mean_4w", "lag_364",
    "current_price", "price_ratio", "unit_cost", "pack_size", "product_category_code",
]
CATEGORICAL_CANDIDATES = ["store_code", "family_code", "product_category_code"]
MAX_CATEGORICAL_CARDINALITY = 255

# Kept for backwards compatibility with older imports.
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


def _categorical_mask(frame, features):
    categorical = []
    for name in features:
        if name not in CATEGORICAL_CANDIDATES:
            categorical.append(False)
            continue
        values = frame[name].dropna()
        ok = (
            not values.empty
            and values.min() >= 0
            and values.max() < MAX_CATEGORICAL_CARDINALITY
            and values.nunique() <= MAX_CATEGORICAL_CARDINALITY
        )
        categorical.append(bool(ok))
    return categorical


def fit_model(train_df):
    features = _feature_columns(train_df)
    model = HistGradientBoostingRegressor(
        max_iter=100,
        learning_rate=0.1,
        categorical_features=_categorical_mask(train_df, features),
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
    prediction = np.clip(model.predict(frame[features]), 0, None)
    # Retain the established slow-mover rule from the original model.
    if "roll_mean_28" in frame.columns:
        roll = frame["roll_mean_28"].to_numpy(dtype=float)
        slow = np.nan_to_num(roll, nan=np.inf) < 1
        return np.where(slow, np.nan_to_num(roll, nan=0.0), prediction)
    return prediction
