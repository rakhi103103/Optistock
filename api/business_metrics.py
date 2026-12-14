
import uuid

import pandas as pd

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from api.saas import (
    User,
    Inventory,
    get_db,
    current_user,
)

from api.intelligence import (
    Alert,
    ReorderRecommendation,
    PricingRecommendation,
    get_ready_data,
    get_assumptions,
    inventory_risk,
    create_alert,
)


router = APIRouter(prefix="/api")


# ============================================================
# CONFIGURATION
# ============================================================

OVERSTOCK_DAYS_THRESHOLD = 30
DEAD_STOCK_DAYS_THRESHOLD = 30
DEAD_STOCK_LOOKBACK_DAYS = 90


# ============================================================
# COMMON HELPERS
# ============================================================

def safe_float(value, default=0.0):
    try:
        if pd.isna(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def get_business_inventory(db, business_id):
    return (
        db.query(Inventory)
        .filter(Inventory.business_id == business_id)
        .order_by(Inventory.store_nbr, Inventory.family)
        .all()
    )


# ============================================================
# 1. SYNC UPLOADED STOCK INTO INVENTORY DATABASE
# ============================================================

def sync_inventory_from_uploaded_data(db, business_id, data):
    """
    Transfer current stock from a validated business upload
    into the Inventory table.

    For each store and product family, use the latest dated
    row that has a non-null current_stock value.

    Missing stock values never overwrite existing inventory.
    """

    if data is None or data.empty:
        return {
            "synced": 0,
            "message": "No uploaded data available."
        }

    if "current_stock" not in data.columns:
        return {
            "synced": 0,
            "message": "The uploaded file has no current_stock column."
        }

    required = {"store_nbr", "family", "date", "current_stock"}

    if not required.issubset(data.columns):
        return {
            "synced": 0,
            "message": "Required inventory columns are missing."
        }

    df = data.copy()

    df["date"] = pd.to_datetime(
        df["date"],
        errors="coerce"
    )

    df["store_nbr"] = pd.to_numeric(
        df["store_nbr"],
        errors="coerce"
    )

    df["current_stock"] = pd.to_numeric(
        df["current_stock"],
        errors="coerce"
    )

    df["family"] = df["family"].astype(str).str.strip()

    df = df.dropna(
        subset=["date", "store_nbr", "family", "current_stock"]
    )

    if df.empty:
        return {
            "synced": 0,
            "message": "No valid current stock values were found."
        }

    df["store_nbr"] = df["store_nbr"].astype(int)

    # Support both mapped selling_price and current_price.
    price_column = None

    if "selling_price" in df.columns:
        price_column = "selling_price"
    elif "current_price" in df.columns:
        price_column = "current_price"

    if "unit_cost" in df.columns:
        df["unit_cost"] = pd.to_numeric(
            df["unit_cost"],
            errors="coerce"
        )

    if price_column:
        df[price_column] = pd.to_numeric(
            df[price_column],
            errors="coerce"
        )

    df = df.sort_values("date")

    synced = 0

    grouped = df.groupby(
        ["store_nbr", "family"],
        sort=False
    )

    for (store_nbr, family), group in grouped:

        # Latest row containing an actual stock value.
        latest_stock_row = group.dropna(
            subset=["current_stock"]
        ).iloc[-1]

        item = db.query(Inventory).filter(
            Inventory.business_id == business_id,
            Inventory.store_nbr == int(store_nbr),
            Inventory.family == str(family)
        ).first()

        if item is None:
            item = Inventory(
                id=str(uuid.uuid4()),
                business_id=business_id,
                store_nbr=int(store_nbr),
                family=str(family),
                current_stock=safe_float(
                    latest_stock_row["current_stock"]
                ),
                unit_cost=None,
                selling_price=None
            )

            db.add(item)

        else:
            item.current_stock = safe_float(
                latest_stock_row["current_stock"]
            )

        # Update cost only if the upload actually supplies it.
        if "unit_cost" in group.columns:

            cost_rows = group.dropna(
                subset=["unit_cost"]
            )

            if not cost_rows.empty:
                item.unit_cost = safe_float(
                    cost_rows.iloc[-1]["unit_cost"],
                    item.unit_cost or 0
                )

        # Update selling price only if the upload supplies it.
        if price_column:

            price_rows = group.dropna(
                subset=[price_column]
            )

            if not price_rows.empty:
                item.selling_price = safe_float(
                    price_rows.iloc[-1][price_column],
                    item.selling_price or 0
                )

        synced += 1

    db.commit()

    return {
        "synced": synced,
        "message": (
            f"Inventory updated for {synced} store-product combinations."
        )
    }


# ============================================================
# 2. STOCKOUT AND OVERSTOCK CALCULATIONS
# ============================================================

def calculate_inventory_metrics(
    items,
    forecast,
    safety_stock_days,
    lead_time_days
):
    stockout_results = []
    overstock_results = []

    high_risk_count = 0
    medium_risk_count = 0
    low_risk_count = 0
    items_without_forecast = 0

    for item in items:

        result = inventory_risk(
            item,
            forecast,
            safety_stock_days,
            lead_time_days
        )

        if result is None:
            items_without_forecast += 1
            continue

        risk = result["inventory_risk"]

        if risk == "high":
            high_risk_count += 1

        elif risk == "medium":
            medium_risk_count += 1

        else:
            low_risk_count += 1

        # High and medium both indicate stockout risk.
        if risk in ("high", "medium"):

            stockout_results.append({
                **result,
                "reason": (
                    "Available stock may not cover forecast demand "
                    "during the replenishment period."
                )
            })

        # Overstock is calculated independently.
        days_remaining = result["days_of_stock_remaining"]

        # Do not label zero-demand products as overstock
        # based on an infinite stock-cover calculation.
        no_forecast_demand = (
            result.get("average_daily_demand", 0) <= 0
            and result.get("current_stock", 0) > 0
        )

        if no_forecast_demand:
            overstock_results.append({
                **result,
                "excess_stock_days": None,
                "reason": (
                    "Current stock is available, but the model has no positive "
                    "forecast demand for this product. Review the sales history "
                    "and inventory before replenishing."
                )
            })
        elif (
            days_remaining is not None
            and days_remaining > OVERSTOCK_DAYS_THRESHOLD
        ):
            overstock_results.append({
                **result,
                "excess_stock_days": round(
                    days_remaining - OVERSTOCK_DAYS_THRESHOLD,
                    2
                ),
                "reason": (
                    f"Current stock covers approximately {days_remaining} days "
                    f"of forecast demand. The overstock threshold is "
                    f"{OVERSTOCK_DAYS_THRESHOLD} days."
                )
            })

    return {
        "stockout_results": stockout_results,
        "overstock_results": overstock_results,
        "high_risk_count": high_risk_count,
        "medium_risk_count": medium_risk_count,
        "low_risk_count": low_risk_count,
        "items_without_forecast": items_without_forecast
    }


# ============================================================
# 3. DEAD STOCK CALCULATION
# ============================================================

def calculate_dead_stock(data, items):
    """Identify stocked products with a long gap since their last recorded sale.

    Missing product dates are not automatically treated as zero-sales days.
    The last-sale calculation uses the full uploaded history, while the
    average-sales indicator uses the configured recent lookback window.
    """
    if data is None or data.empty or not items:
        return []
    if "sales_measure" in data.columns:
        measures = set(data["sales_measure"].dropna().astype(str).str.strip().str.lower().unique())
        if measures != {"units"}:
            return []

    required = {"date", "sales", "store_nbr", "family"}
    if not required.issubset(data.columns):
        return []

    df = data.copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()
    df["sales"] = pd.to_numeric(df["sales"], errors="coerce")
    df["store_nbr"] = pd.to_numeric(df["store_nbr"], errors="coerce")
    df["family"] = df["family"].astype("string").str.strip()
    df = df.dropna(subset=["date", "sales", "store_nbr", "family"])
    if df.empty:
        return []

    df["store_nbr"] = df["store_nbr"].astype(int)
    reference_date = df["date"].max()
    recent_start = reference_date - pd.Timedelta(days=DEAD_STOCK_LOOKBACK_DAYS - 1)
    recent = df[df["date"] >= recent_start]
    results = []

    for item in items:
        product_history = df[
            (df["store_nbr"] == item.store_nbr)
            & (df["family"] == str(item.family))
        ]
        if product_history.empty:
            continue

        recent_product = recent[
            (recent["store_nbr"] == item.store_nbr)
            & (recent["family"] == str(item.family))
        ]
        if recent_product.empty:
            recent_product = product_history[
                product_history["date"] >= recent_start
            ]

        daily_recent = (
            recent_product.groupby("date")["sales"]
            .sum()
            .sort_index()
        )
        positive_dates = product_history.loc[
            product_history["sales"] > 0, "date"
        ]
        last_sale_date = positive_dates.max() if not positive_dates.empty else None

        if last_sale_date is not None:
            days_since_last_sale = int((reference_date - last_sale_date).days)
        else:
            # No positive sale in the available history: report only the
            # observed product-history coverage, not an assumed 90/180 days.
            days_since_last_sale = int(
                (reference_date - product_history["date"].min()).days
            )

        current_stock = safe_float(item.current_stock)
        if current_stock <= 0 or days_since_last_sale < DEAD_STOCK_DAYS_THRESHOLD:
            continue

        average_daily_sales = (
            float(daily_recent.mean()) if not daily_recent.empty else 0.0
        )
        zero_sales_days = int((daily_recent == 0).sum())

        if days_since_last_sale > 120:
            suggested_action = "stop_reordering"
            action_text = "Pause replenishment and review a clearance or transfer."
        elif days_since_last_sale > 60:
            suggested_action = "discount"
            action_text = "Review a controlled discount to release cash and shelf space."
        elif days_since_last_sale > 40:
            suggested_action = "bundle"
            action_text = "Consider bundling with a related faster-moving product."
        elif current_stock < 30:
            suggested_action = "keep"
            action_text = "The remaining quantity is small; review before taking action."
        else:
            suggested_action = "review"
            action_text = "Review placement, seasonality and product condition before deciding."

        results.append({
            "inventory_id": item.id,
            "store_nbr": item.store_nbr,
            "family": item.family,
            "current_stock": round(current_stock, 2),
            "days_since_last_sale": days_since_last_sale,
            "avg_daily_sales_90d": round(average_daily_sales, 2),
            "zero_sales_days": zero_sales_days,
            "last_sale_date": last_sale_date.strftime("%Y-%m-%d") if last_sale_date is not None else None,
            "suggested_action": suggested_action,
            "reason": (
                f"No positive sale has been recorded for {days_since_last_sale} days "
                f"in the available history, while {current_stock:g} units remain. "
                f"{action_text}"
            ),
            "status": "possible_dead_stock"
        })

    return sorted(results, key=lambda row: row["days_since_last_sale"], reverse=True)


# ============================================================
# 4. REORDER RECOMMENDATION REFRESH
# ============================================================

def refresh_reorder_recommendations(
    db,
    business_id,
    items,
    forecast,
    settings
):
    """Refresh pending reorder suggestions without recreating decided ones."""
    for item in items:
        result = inventory_risk(
            item, forecast, settings.safety_stock_days, settings.default_lead_time_days
        )
        if not result:
            continue
        quantity = result["reorder_quantity"]
        if quantity is None or quantity <= 0:
            old_pending = db.query(ReorderRecommendation).filter(
                ReorderRecommendation.business_id == business_id,
                ReorderRecommendation.inventory_id == item.id,
                ReorderRecommendation.status == "pending"
            ).all()
            for old in old_pending:
                old.status = "superseded"
            continue

        minimum_order = safe_float(getattr(item, "minimum_order_quantity", None), 0)
        if minimum_order > 0:
            quantity = max(quantity, minimum_order)
        pack = safe_float(getattr(item, "pack_size", None), 0)
        if pack > 0:
            import math
            quantity = math.ceil(quantity / pack) * pack
        else:
            import math
            quantity = math.ceil(quantity)

        latest = db.query(ReorderRecommendation).filter(
            ReorderRecommendation.business_id == business_id,
            ReorderRecommendation.inventory_id == item.id
        ).order_by(ReorderRecommendation.created_at.desc()).first()

        if latest and latest.status == "pending":
            recommendation = latest
            recommendation.current_stock = result["current_stock"]
            recommendation.expected_demand = result["expected_demand"]
            recommendation.safety_stock = result["safety_stock"]
            recommendation.reorder_quantity = quantity
        elif (
            latest and latest.status != "pending"
            and abs(safe_float(latest.current_stock) - result["current_stock"]) < 0.01
            and abs(safe_float(latest.reorder_quantity) - quantity) < 0.01
        ):
            continue
        else:
            db.add(ReorderRecommendation(
                id=str(uuid.uuid4()), business_id=business_id, inventory_id=item.id,
                store_nbr=item.store_nbr, family=item.family,
                current_stock=result["current_stock"],
                expected_demand=result["expected_demand"],
                safety_stock=result["safety_stock"],
                reorder_quantity=quantity, status="pending"
            ))


def refresh_pricing_recommendations(
    db,
    business_id,
    items,
    settings
):
    """Refresh margin-based suggestions and preserve already-decided records."""
    target_margin = safe_float(settings.target_margin_pct)
    maximum_change = safe_float(settings.maximum_price_change_pct) / 100
    if target_margin <= 0 or target_margin >= 100 or maximum_change <= 0:
        return

    for item in items:
        cost = safe_float(item.unit_cost)
        current_price = safe_float(item.selling_price)
        if cost <= 0 or current_price <= 0:
            old_pending = db.query(PricingRecommendation).filter(
                PricingRecommendation.business_id == business_id,
                PricingRecommendation.inventory_id == item.id,
                PricingRecommendation.status == "pending"
            ).all()
            for old in old_pending:
                old.status = "superseded"
            continue

        current_margin = ((current_price - cost) / current_price) * 100
        if current_margin >= target_margin:
            old_pending = db.query(PricingRecommendation).filter(
                PricingRecommendation.business_id == business_id,
                PricingRecommendation.inventory_id == item.id,
                PricingRecommendation.status == "pending"
            ).all()
            for old in old_pending:
                old.status = "superseded"
            continue

        margin_floor = cost / (1 - target_margin / 100)
        minimum_price = max(margin_floor, current_price * (1 - maximum_change))
        maximum_price = current_price * (1 + maximum_change)
        if minimum_price > maximum_price:
            old_pending = db.query(PricingRecommendation).filter(
                PricingRecommendation.business_id == business_id,
                PricingRecommendation.inventory_id == item.id,
                PricingRecommendation.status == "pending"
            ).all()
            for old in old_pending:
                old.status = "superseded"
            continue

        recommended_price = min(max(margin_floor, minimum_price), maximum_price)
        if abs(recommended_price - current_price) < 0.01:
            old_pending = db.query(PricingRecommendation).filter(
                PricingRecommendation.business_id == business_id,
                PricingRecommendation.inventory_id == item.id,
                PricingRecommendation.status == "pending"
            ).all()
            for old in old_pending:
                old.status = "superseded"
            continue

        current_margin = ((current_price - cost) / current_price) * 100
        recommended_margin = ((recommended_price - cost) / recommended_price) * 100
        reason = (
            "Price calculated from unit cost, target margin and maximum price-change settings. "
            "Demand elasticity has not been estimated."
        )

        latest = db.query(PricingRecommendation).filter(
            PricingRecommendation.business_id == business_id,
            PricingRecommendation.inventory_id == item.id
        ).order_by(PricingRecommendation.created_at.desc()).first()

        if latest and latest.status == "pending":
            recommendation = latest
            recommendation.current_price = current_price
            recommendation.unit_cost = cost
            recommendation.recommended_price = round(recommended_price, 2)
            recommendation.current_margin_pct = round(current_margin, 2)
            recommendation.recommended_margin_pct = round(recommended_margin, 2)
            recommendation.reason = reason
        elif (
            latest and latest.status != "pending"
            and abs(safe_float(latest.current_price) - current_price) < 0.01
            and abs(safe_float(latest.unit_cost) - cost) < 0.01
            and abs(safe_float(latest.recommended_price) - recommended_price) < 0.01
        ):
            continue
        else:
            db.add(PricingRecommendation(
                id=str(uuid.uuid4()), business_id=business_id, inventory_id=item.id,
                store_nbr=item.store_nbr, family=item.family,
                current_price=current_price, unit_cost=cost,
                recommended_price=round(recommended_price, 2),
                current_margin_pct=round(current_margin, 2),
                recommended_margin_pct=round(recommended_margin, 2),
                reason=reason, status="pending"
            ))


# ============================================================
# 6. COMBINED PENDING DECISION COUNT
# ============================================================

def count_pending_decisions(db, business_id):

    pending_reorders = db.query(
        ReorderRecommendation
    ).filter(
        ReorderRecommendation.business_id == business_id,
        ReorderRecommendation.status == "pending"
    ).count()

    pending_pricing = db.query(
        PricingRecommendation
    ).filter(
        PricingRecommendation.business_id == business_id,
        PricingRecommendation.status == "pending"
    ).count()

    return {
        "pending_reorders": pending_reorders,
        "pending_pricing": pending_pricing,
        "pending_decisions": (
            pending_reorders + pending_pricing
        )
    }


# ============================================================
# 7. CENTRAL BUSINESS-INTELLIGENCE REFRESH (metrics + alerts)
# ============================================================

DEMAND_CHANGE_THRESHOLD_PCT = 50
MAX_ITEM_ALERTS_PER_TYPE = 200


def _deactivate_missing(db, business_id, alert_types, active_keys):
    stale = db.query(Alert).filter(
        Alert.business_id == business_id,
        Alert.alert_type.in_(list(alert_types)),
        Alert.is_active == 1,
    ).all()
    for alert in stale:
        if alert.alert_key not in active_keys:
            alert.is_active = 0


def _demand_change_signals(data, forecast, limit=MAX_ITEM_ALERTS_PER_TYPE):
    """Series whose next-7-day forecast differs strongly from the last 28 days."""
    if data is None or data.empty or forecast is None or forecast.empty:
        return []
    history = data.copy()
    history["date"] = pd.to_datetime(history["date"], errors="coerce")
    history["sales"] = pd.to_numeric(history["sales"], errors="coerce")
    history["store_nbr"] = pd.to_numeric(history["store_nbr"], errors="coerce")
    history = history.dropna(subset=["date", "sales", "store_nbr"])
    last = history["date"].max()
    recent = history[history["date"] > last - pd.Timedelta(days=28)]
    recent_avg = recent.groupby(["store_nbr", "family"])["sales"].sum() / 28.0
    first = forecast["date"].min()
    next_week = forecast[forecast["date"] < first + pd.Timedelta(days=7)]
    forecast_avg = next_week.groupby(["store_nbr", "family"])["predicted_sales"].mean()
    joined = pd.concat([recent_avg.rename("recent"), forecast_avg.rename("forecast")], axis=1).dropna()
    joined = joined[(joined["recent"] >= 1) | (joined["forecast"] >= 1)]
    joined = joined[joined["recent"] > 0]
    joined["change_pct"] = (joined["forecast"] - joined["recent"]) / joined["recent"] * 100
    joined = joined[joined["change_pct"].abs() >= DEMAND_CHANGE_THRESHOLD_PCT]
    joined = joined.reindex(joined["change_pct"].abs().sort_values(ascending=False).index).head(limit)
    return [
        {"store_nbr": int(store), "family": str(product), "recent": float(row.recent),
         "forecast": float(row.forecast), "change_pct": float(row.change_pct)}
        for (store, product), row in joined.iterrows()
    ]


def refresh_business_intelligence(db, user):
    """Recalculate every inventory signal from this business's own data.

    One forecast run, one inventory horizon and one alert policy feed the
    Dashboard, Alerts, Inventory Risk, Reorder, Dead Stock and Pricing pages.
    Alerts are created only when the supporting evidence exists and are
    deactivated when that evidence disappears.
    """
    from api.forecast_service import ForecastUnavailable, get_forecast_run, forecast_frame
    from api.intelligence import inventory_horizon, index_forecast, unit_sales_available

    upload, data = get_ready_data(db, user)
    settings = get_assumptions(db, user.business_id)
    items = get_business_inventory(db, user.business_id)
    inventory_available = len(items) > 0
    sales_history_available = upload is not None and data is not None and not data.empty
    units = unit_sales_available(data)
    horizon = inventory_horizon(settings)

    forecast = None
    forecast_error = None
    run = None
    if sales_history_available:
        try:
            run = get_forecast_run(db, upload)
            forecast = forecast_frame(run, horizon)
        except ForecastUnavailable as error:
            forecast_error = str(error)
    if sales_history_available and not units:
        forecast_error = forecast_error or (
            "Your sales target is revenue. Revenue forecasts are available, but stock-unit calculations "
            "(stockout, reorder, dead stock) need a quantity-sold column."
        )
    forecast_available = forecast is not None and not forecast.empty
    unit_forecast_available = forecast_available and units

    risk_data = {"stockout_results": [], "overstock_results": [], "high_risk_count": 0,
                 "medium_risk_count": 0, "low_risk_count": 0, "items_without_forecast": len(items)}
    if inventory_available and unit_forecast_available:
        indexed = index_forecast(forecast)
        risk_data = calculate_inventory_metrics(items, indexed, settings.safety_stock_days, settings.default_lead_time_days)
        refresh_reorder_recommendations(db, user.business_id, items, indexed, settings)

    observed_history_days = (
        int(pd.to_datetime(data["date"], errors="coerce").dropna().dt.normalize().nunique())
        if sales_history_available and "date" in data.columns else 0
    )
    dead_stock_available = inventory_available and units and observed_history_days >= DEAD_STOCK_DAYS_THRESHOLD
    dead_stock_results = calculate_dead_stock(data, items) if dead_stock_available else []

    if inventory_available:
        refresh_pricing_recommendations(db, user.business_id, items, settings)
    db.flush()

    # ---------------- alerts ----------------
    business_id = user.business_id
    keys = set()
    labels = {}
    if sales_history_available and "store_label" in data.columns:
        for row in data.dropna(subset=["store_label"]).drop_duplicates("store_nbr").itertuples(index=False):
            labels[int(row.store_nbr)] = str(row.store_label)

    def where(store):
        return labels.get(int(store), f"store {store}") if store is not None else "the business"

    def alert(key, kind, severity, title, message, store=None, product=None):
        keys.add(key)
        create_alert(db, business_id, key, kind, severity, title, message, store, product)

    for item in risk_data["stockout_results"][:MAX_ITEM_ALERTS_PER_TYPE]:
        cover = item.get("days_of_cover")
        cover_text = f"{cover:g} days of cover" if cover is not None else "no stock cover"
        alert(
            f"stockout:{item.get('inventory_id')}", "stockout",
            "critical" if item.get("inventory_risk") == "high" else "warning",
            "Stockout risk",
            f"{item.get('family')} at {where(item.get('store_nbr'))} has {cover_text} against a "
            f"{item.get('lead_time_days')}-day lead time plus {settings.safety_stock_days:g} safety day(s).",
            item.get("store_nbr"), item.get("family"),
        )
    for item in risk_data["overstock_results"][:MAX_ITEM_ALERTS_PER_TYPE]:
        alert(
            f"overstock:{item.get('inventory_id')}", "overstock", "warning", "Overstock review",
            item.get("reason") or f"Review stock coverage for {item.get('family')}.",
            item.get("store_nbr"), item.get("family"),
        )
    for item in dead_stock_results[:MAX_ITEM_ALERTS_PER_TYPE]:
        alert(
            f"dead_stock:{item.get('inventory_id')}", "dead_stock", "warning", "Possible dead stock",
            item.get("reason") or "Review long-unsold inventory.", item.get("store_nbr"), item.get("family"),
        )
    if unit_forecast_available:
        for signal in _demand_change_signals(data, forecast):
            direction = "increase" if signal["change_pct"] > 0 else "drop"
            alert(
                f"demand_change:{signal['store_nbr']}:{signal['family']}", "demand_change",
                "warning" if abs(signal["change_pct"]) >= 100 else "info",
                f"Unusual demand {direction}",
                f"{signal['family']} at {where(signal['store_nbr'])}: forecast demand for the next 7 days ({signal['forecast']:.2f}/day) differs by "
                f"{signal['change_pct']:+.0f}% from the last 28 days ({signal['recent']:.2f}/day).",
                signal["store_nbr"], signal["family"],
            )

    pending_pricing = db.query(PricingRecommendation).filter(
        PricingRecommendation.business_id == business_id,
        PricingRecommendation.status == "pending",
    ).all()
    for rec in pending_pricing[:MAX_ITEM_ALERTS_PER_TYPE]:
        alert(
            f"price:{rec.inventory_id}", "price", "info", "Pricing opportunity",
            f"{rec.family} at {where(rec.store_nbr)} earns {rec.current_margin_pct:.1f}% margin, below the "
            f"{settings.target_margin_pct:g}% target. Suggested price {rec.recommended_price:g} "
            f"(current {rec.current_price:g}).",
            rec.store_nbr, rec.family,
        )

    pending = count_pending_decisions(db, business_id)
    if pending["pending_reorders"]:
        alert(
            "reorder:pending", "reorder", "warning", "Reorder decisions waiting",
            f"{pending['pending_reorders']} reorder recommendation(s) are waiting for approval.",
        )

    if forecast_error and sales_history_available:
        alert("data_quality:forecast", "data_quality", "warning", "Forecast or stock analysis unavailable", forecast_error)
    if inventory_available and unit_forecast_available and risk_data.get("items_without_forecast"):
        alert(
            "data_quality:inventory_without_sales", "data_quality", "info", "Stock without sales history",
            f"{risk_data['items_without_forecast']} stocked item(s) have no matching sales history, so their "
            "demand risk cannot be calculated. Check that product IDs match between files.",
        )
    if sales_history_available and not inventory_available:
        alert(
            "data_quality:no_inventory", "data_quality", "info", "No current stock uploaded",
            "Sales history is available, but no current stock snapshot exists. Upload inventory to enable stockout, reorder and dead-stock analysis.",
        )

    managed_types = ["stockout", "overstock", "dead_stock", "demand_change", "price", "reorder", "data_quality"]
    _deactivate_missing(db, business_id, managed_types, keys)
    db.commit()

    return {
        "upload": upload, "data": data, "settings": settings, "items": items, "run": run,
        "risk_data": risk_data, "dead_stock_results": dead_stock_results,
        "inventory_available": inventory_available, "forecast_available": forecast_available,
        "unit_forecast_available": unit_forecast_available, "sales_history_available": sales_history_available,
        "dead_stock_available": dead_stock_available, "forecast_error": forecast_error,
        "pending": count_pending_decisions(db, business_id), "horizon": horizon,
    }


@router.get("/business/metrics")
def get_business_metrics(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    state = refresh_business_intelligence(db, user)
    items = state["items"]
    risk_data = state["risk_data"]
    settings = state["settings"]
    calc = state["inventory_available"] and state["unit_forecast_available"]
    run = state["run"] or {}

    return {
        "business_id": user.business_id,
        "upload_id": state["upload"].id if state["upload"] else None,
        "source": "business_upload" if state["upload"] else ("business_inventory" if items else "no_business_data"),
        "forecast_run_id": run.get("run_id"),
        "horizon_days": state["horizon"],
        "kpis": {
            "stockout_risk_items": len(risk_data["stockout_results"]) if calc else None,
            "overstock_risk_items": len(risk_data["overstock_results"]) if calc else None,
            "dead_stock_items": len(state["dead_stock_results"]) if state["dead_stock_available"] else None,
            "pending_decisions": state["pending"]["pending_decisions"],
            "high_stockout_risk_items": risk_data["high_risk_count"] if calc else None,
            "medium_stockout_risk_items": risk_data["medium_risk_count"] if calc else None,
            "low_stock_risk_items": risk_data["low_risk_count"] if calc else None,
            "items_without_sales_history": risk_data.get("items_without_forecast") if calc else None,
            "pending_reorders": state["pending"]["pending_reorders"],
            "pending_pricing": state["pending"]["pending_pricing"],
            "total_inventory_items": len(items),
            "model_wape": (run.get("evaluation") or {}).get("wape"),
            "baseline_wape": (run.get("evaluation") or {}).get("baseline_wape"),
        },
        "availability": {
            "inventory_available": state["inventory_available"],
            "forecast_available": state["forecast_available"],
            "stockout_calculation_available": calc,
            "overstock_calculation_available": calc,
            "dead_stock_calculation_available": state["dead_stock_available"],
            "sales_history_available": state["sales_history_available"],
            "pricing_calculation_available": any(safe_float(item.unit_cost) > 0 and safe_float(item.selling_price) > 0 for item in items),
        },
        "thresholds": {
            "overstock_days": OVERSTOCK_DAYS_THRESHOLD,
            "dead_stock_days": DEAD_STOCK_DAYS_THRESHOLD,
            "dead_stock_lookback_days": DEAD_STOCK_LOOKBACK_DAYS,
            "lead_time_days": settings.default_lead_time_days,
            "safety_stock_days": settings.safety_stock_days,
        },
        "details": {
            "stockout_risks": risk_data["stockout_results"][:50],
            "overstock_risks": risk_data["overstock_results"][:50],
            "dead_stock": state["dead_stock_results"][:50],
        },
        "forecast_error": state["forecast_error"],
        "messages": (
            ["No inventory records are available. Upload a current-stock file or enter inventory manually."]
            if not state["inventory_available"] else
            (["Inventory is available, but dated unit-sales history is needed for demand forecasts, stockout risk, reorder quantities and dead-stock analysis."]
             if not state["sales_history_available"] else [])
        ),
    }


# ============================================================
# BUSINESS-SPECIFIC MODEL PERFORMANCE
# ============================================================

@router.get("/business/performance")
def get_business_performance(
    family: str | None = None,
    store_nbr: int | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Latest stored model evaluation for this business (no retraining)."""
    from fastapi import HTTPException
    from api.forecast_service import ForecastUnavailable, evaluation_frame, get_forecast_run, metrics_for

    upload, data = get_ready_data(db, user)
    if upload is None or data is None or data.empty:
        raise HTTPException(status_code=422, detail="Model performance is unavailable until this business has validated sales history.")
    try:
        run = get_forecast_run(db, upload)
    except ForecastUnavailable as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    evaluation = run.get("evaluation", {})
    selected = evaluation_frame(run, store_nbr, family)
    if (family or store_nbr is not None) and selected.empty:
        raise HTTPException(status_code=404, detail="No evaluation data exists for this selection.")
    summary = metrics_for(selected) if (family or store_nbr is not None) else {
        "mae": evaluation.get("mae"), "wape": evaluation.get("wape"),
        "baseline_mae": evaluation.get("baseline_mae"), "baseline_wape": evaluation.get("baseline_wape"),
        "improvement_pct": evaluation.get("improvement_pct"),
    }
    daily = (
        selected.groupby("date", as_index=False)[["actual_sales", "forecast_sales", "baseline_sales"]].sum()
        if not selected.empty else pd.DataFrame(columns=["date", "actual_sales", "forecast_sales", "baseline_sales"])
    )
    return {
        "source": "business_upload",
        "upload_id": upload.id,
        "run_id": run.get("run_id"),
        "generated_at": run.get("generated_at"),
        "model": run.get("model"),
        "sales_measure": run.get("sales_measure"),
        "summary": {
            **summary,
            "test_start": evaluation.get("test_start"),
            "test_end": evaluation.get("test_end"),
            "test_days": evaluation.get("test_days"),
            "history_days": run.get("history_days"),
            "training_rows": run.get("training_rows"),
            "evaluation_rows": run.get("evaluation_rows_count"),
            "band_coverage_pct": evaluation.get("band_coverage_pct"),
            "baseline_method": evaluation.get("baseline_method"),
            "model_name": run.get("model"),
        },
        "series": [
            {"date": pd.Timestamp(row.date).strftime("%Y-%m-%d"), "actual_sales": round(float(row.actual_sales), 2),
             "forecast_sales": round(float(row.forecast_sales), 2), "baseline_sales": round(float(row.baseline_sales), 2)}
            for row in daily.itertuples(index=False)
        ],
        "by_family": sorted(run.get("by_family", []), key=lambda r: (r.get("wape") is None, -(r.get("wape") or 0))),
        "feature_importance": run.get("feature_importance", []),
        "features_used": run.get("features_used", []),
        "data_quality": run.get("data_quality", {}),
        "assumptions": run.get("assumptions", []),
        "warnings": [w for w in run.get("warnings", []) if not str(w).startswith("Days ")],
    }
