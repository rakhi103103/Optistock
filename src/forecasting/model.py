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
    "horizon", "rm7_o", "rm28_o", "rm91_o", "nz28_o", "lag_dow_o", "dow4_o", "product_rm28_o", "store_rm28_o",
    "roll_mean_7", "dow_mean_4w", "lag_364", "roll_mean_56", "roll_mean_91", "expanding_mean",
    "nonzero_rate_28", "product_level_28", "store_level_28", "category_level_28",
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


# Candidate HistGradientBoostingRegressor configurations. The pipeline picks
# one on a validation window that lies before the test window.
CONFIGS = {
    "hgbr_squared_default": {"loss": "squared_error", "max_iter": 100, "learning_rate": 0.1},
    "hgbr_poisson_regularized": {"loss": "poisson", "max_iter": 200, "learning_rate": 0.07,
                                 "min_samples_leaf": 40, "l2_regularization": 1.0},
    "hgbr_poisson_shallow": {"loss": "poisson", "max_iter": 200, "learning_rate": 0.05,
                             "max_depth": 6, "min_samples_leaf": 100, "l2_regularization": 2.0},
}
DEFAULT_CONFIG = "hgbr_poisson_regularized"


def fit_model(train_df, config=None, slow_mover_rule=True):
    features = _feature_columns(train_df)
    params = dict(CONFIGS.get(config or "hgbr_squared_default", CONFIGS["hgbr_squared_default"]))
    model = HistGradientBoostingRegressor(
        categorical_features=_categorical_mask(train_df, features),
        random_state=0,
        early_stopping=False,
        **params,
    )
    model.fit(train_df[features], train_df["sales"])
    # Store the exact training schema on this fitted estimator so prediction
    # always uses the same feature order and never silently changes the model.
    model.optistock_feature_columns_ = features
    model.optistock_config_ = config or "hgbr_squared_default"
    model.optistock_slow_mover_rule_ = bool(slow_mover_rule)
    return model


def predict(model, frame):
    features = getattr(model, "optistock_feature_columns_", BASE_FEATURES)
    missing = [column for column in features if column not in frame.columns]
    if missing:
        raise ValueError("Prediction data is missing trained features: " + ", ".join(missing))
    prediction = np.clip(model.predict(frame[features]), 0, None)
    # Original slow-mover rule (series averaging < 1 unit/day use their 28-day
    # mean). Applied only when validation shows it helps for this business.
    rule_column = "rm28_o" if "rm28_o" in frame.columns else "roll_mean_28"
    if getattr(model, "optistock_slow_mover_rule_", True) and rule_column in frame.columns:
        roll = frame[rule_column].to_numpy(dtype=float)
        slow = np.nan_to_num(roll, nan=np.inf) < 1
        return np.where(slow, np.nan_to_num(roll, nan=0.0), prediction)
    return prediction
