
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
    ReorderRecommendation,
    PricingRecommendation,
    get_ready_data,
    get_assumptions,
    get_forecast_for_inventory,
    inventory_risk,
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
                unit_cost=0,
                selling_price=0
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
        if (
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
                    f"Current stock covers approximately "
                    f"{days_remaining} days of forecast demand. "
                    f"The overstock threshold is "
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

    if data is None or data.empty or not items:
        return []

    df = data.copy()

    df["date"] = pd.to_datetime(
        df["date"],
        errors="coerce"
    )

    df["sales"] = pd.to_numeric(
        df["sales"],
        errors="coerce"
    )

    df["store_nbr"] = pd.to_numeric(
        df["store_nbr"],
        errors="coerce"
    )

    df["family"] = df["family"].astype(str).str.strip()

    df = df.dropna(
        subset=["date", "sales", "store_nbr", "family"]
    )

    if df.empty:
        return []

    latest_upload_date = df["date"].max().normalize()

    lookback_start = (
        latest_upload_date
        - pd.Timedelta(days=DEAD_STOCK_LOOKBACK_DAYS - 1)
    )

    recent = df[
        df["date"] >= lookback_start
    ].copy()

    results = []

    for item in items:

        group = recent[
            (recent["store_nbr"] == item.store_nbr)
            & (recent["family"] == str(item.family))
        ]

        if group.empty:
            continue

        # Aggregate sales for dates actually present in the upload.
        daily_sales = (
            group.groupby(
                group["date"].dt.normalize()
            )["sales"]
            .sum()
            .sort_index()
        )

        if daily_sales.empty:
            continue

        # Use this product's latest observed date as the reference.
        # Missing product dates are not automatically treated as zero sales.
        reference_date = daily_sales.index.max()

        positive_sales_dates = daily_sales[
            daily_sales > 0
        ].index

        if len(positive_sales_dates) > 0:

            last_sale_date = positive_sales_dates.max()

            days_since_last_sale = (
                reference_date - last_sale_date
            ).days

        else:

            last_sale_date = None

            # No positive sales in the available product history.
            # Use the observed coverage period, not an invented 90 days.
            days_since_last_sale = (
                reference_date - daily_sales.index.min()
            ).days

        current_stock = safe_float(
            item.current_stock
        )

        if current_stock <= 0:
            continue

        if days_since_last_sale < DEAD_STOCK_DAYS_THRESHOLD:
            continue

        average_daily_sales = float(
            daily_sales.mean()
        )

        zero_sales_days = int(
            (daily_sales == 0).sum()
        )

        if average_daily_sales <= 0:
            suggested_action = "clearance_review"
        else:
            suggested_action = "discount_review"

        results.append({
            "inventory_id": item.id,
            "store_nbr": item.store_nbr,
            "family": item.family,
            "current_stock": round(current_stock, 2),

            "days_since_last_sale": int(
                days_since_last_sale
            ),

            "avg_daily_sales_90d": round(
                average_daily_sales,
                2
            ),

            "zero_sales_days": zero_sales_days,

            "last_sale_date": (
                last_sale_date.strftime("%Y-%m-%d")
                if last_sale_date is not None
                else None
            ),

            "suggested_action": suggested_action,

            "reason": (
                f"No positive sales recorded for "
                f"{days_since_last_sale} days in the available "
                f"product history, while {current_stock:g} units "
                f"remain in stock. Review discounting, stock transfer "
                f"or replenishment."
            ),

            "status": "possible_dead_stock"
        })

    return sorted(
        results,
        key=lambda row: row["days_since_last_sale"],
        reverse=True
    )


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

    for item in items:

        result = inventory_risk(
            item,
            forecast,
            settings.safety_stock_days,
            settings.default_lead_time_days
        )

        if not result:
            continue

        quantity = result["reorder_quantity"]

        if quantity is None or quantity <= 0:
            continue

        recommendation = db.query(
            ReorderRecommendation
        ).filter(
            ReorderRecommendation.business_id == business_id,
            ReorderRecommendation.inventory_id == item.id,
            ReorderRecommendation.status == "pending"
        ).first()

        if recommendation:

            recommendation.current_stock = result["current_stock"]
            recommendation.expected_demand = result["expected_demand"]
            recommendation.safety_stock = result["safety_stock"]
            recommendation.reorder_quantity = result["reorder_quantity"]

        else:

            recommendation = ReorderRecommendation(
                id=str(uuid.uuid4()),
                business_id=business_id,
                inventory_id=item.id,
                store_nbr=item.store_nbr,
                family=item.family,
                current_stock=result["current_stock"],
                expected_demand=result["expected_demand"],
                safety_stock=result["safety_stock"],
                reorder_quantity=result["reorder_quantity"],
                status="pending"
            )

            db.add(recommendation)


# ============================================================
# 5. PRICING RECOMMENDATION REFRESH
# ============================================================

def refresh_pricing_recommendations(
    db,
    business_id,
    items,
    settings
):

    target_margin = safe_float(
        settings.target_margin_pct
    )

    maximum_change = (
        safe_float(settings.maximum_price_change_pct) / 100
    )

    if target_margin <= 0 or target_margin >= 100:
        return

    for item in items:

        cost = safe_float(item.unit_cost)
        current_price = safe_float(item.selling_price)

        if cost <= 0 or current_price <= 0:
            continue

        if cost >= current_price:
            continue

        target_price = cost / (
            1 - target_margin / 100
        )

        minimum_price = current_price * (
            1 - maximum_change
        )

        maximum_price = current_price * (
            1 + maximum_change
        )

        recommended_price = min(
            max(target_price, minimum_price),
            maximum_price
        )

        if abs(recommended_price - current_price) < 0.01:
            continue

        current_margin = (
            (current_price - cost) / current_price
        ) * 100

        recommended_margin = (
            (recommended_price - cost) / recommended_price
        ) * 100

        reason = (
            "Price calculated using unit cost, target margin "
            "and maximum price-change settings. "
            "Demand elasticity has not been estimated."
        )

        recommendation = db.query(
            PricingRecommendation
        ).filter(
            PricingRecommendation.business_id == business_id,
            PricingRecommendation.inventory_id == item.id,
            PricingRecommendation.status == "pending"
        ).first()

        if recommendation:

            recommendation.current_price = current_price
            recommendation.unit_cost = cost

            recommendation.recommended_price = round(
                recommended_price,
                2
            )

            recommendation.current_margin_pct = round(
                current_margin,
                2
            )

            recommendation.recommended_margin_pct = round(
                recommended_margin,
                2
            )

            recommendation.reason = reason

        else:

            recommendation = PricingRecommendation(
                id=str(uuid.uuid4()),
                business_id=business_id,
                inventory_id=item.id,
                store_nbr=item.store_nbr,
                family=item.family,
                current_price=current_price,
                unit_cost=cost,
                recommended_price=round(
                    recommended_price,
                    2
                ),
                current_margin_pct=round(
                    current_margin,
                    2
                ),
                recommended_margin_pct=round(
                    recommended_margin,
                    2
                ),
                reason=reason,
                status="pending"
            )

            db.add(recommendation)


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
# 7. BUSINESS METRICS ENDPOINT
# ============================================================

@router.get("/business/metrics")
def get_business_metrics(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):

    # Latest validated upload belonging to this business.
    upload, data = get_ready_data(db, user)

    settings = get_assumptions(
        db,
        user.business_id
    )

    items = get_business_inventory(
        db,
        user.business_id
    )

    inventory_available = len(items) > 0

    forecast = None
    forecast_error = None

    # --------------------------------------------------------
    # Generate forecast with the existing ML model.
    # --------------------------------------------------------

    if inventory_available:

        requested_horizon = max(
            int(settings.default_lead_time_days or 7),
            int(settings.forecast_horizon_days or 7),
            1
        )

        horizon = min(requested_horizon, 16)

        try:

            forecast = get_forecast_for_inventory(
                data,
                horizon
            )

        except Exception as error:

            forecast_error = str(error)

            print(
                "Business metrics forecast unavailable:",
                repr(error)
            )

    forecast_available = (
        forecast is not None and not forecast.empty
    )

    # --------------------------------------------------------
    # Calculate stockout and overstock risks.
    # --------------------------------------------------------

    risk_data = {
        "stockout_results": [],
        "overstock_results": [],
        "high_risk_count": 0,
        "medium_risk_count": 0,
        "low_risk_count": 0,
        "items_without_forecast": 0
    }

    if inventory_available and forecast_available:

        risk_data = calculate_inventory_metrics(
            items,
            forecast,
            settings.safety_stock_days,
            settings.default_lead_time_days
        )

        # Refresh pending reorder recommendations.
        refresh_reorder_recommendations(
            db,
            user.business_id,
            items,
            forecast,
            settings
        )

    # --------------------------------------------------------
    # Calculate dead stock.
    # --------------------------------------------------------

    dead_stock_results = []

    if inventory_available:

        dead_stock_results = calculate_dead_stock(
            data,
            items
        )

    # --------------------------------------------------------
    # Refresh pricing recommendations.
    # --------------------------------------------------------

    if inventory_available:

        refresh_pricing_recommendations(
            db,
            user.business_id,
            items,
            settings
        )

    db.commit()

    # --------------------------------------------------------
    # Count pending decisions after refreshing recommendations.
    # --------------------------------------------------------

    pending = count_pending_decisions(
        db,
        user.business_id
    )

    # --------------------------------------------------------
    # Dashboard metrics.
    # --------------------------------------------------------

    stockout_count = (
        len(risk_data["stockout_results"])
        if inventory_available and forecast_available
        else None
    )

    overstock_count = (
        len(risk_data["overstock_results"])
        if inventory_available and forecast_available
        else None
    )

    dead_stock_count = (
        len(dead_stock_results)
        if inventory_available
        else None
    )

    return {
        "business_id": user.business_id,
        "upload_id": upload.id,
        "source": "business_upload",

        "kpis": {
            "stockout_risk_items": stockout_count,
            "overstock_risk_items": overstock_count,
            "dead_stock_items": dead_stock_count,
            "pending_decisions": pending["pending_decisions"],

            "high_stockout_risk_items": (
                risk_data["high_risk_count"]
                if inventory_available and forecast_available
                else None
            ),

            "medium_stockout_risk_items": (
                risk_data["medium_risk_count"]
                if inventory_available and forecast_available
                else None
            ),

            "low_stock_risk_items": (
                risk_data["low_risk_count"]
                if inventory_available and forecast_available
                else None
            ),

            "pending_reorders": pending["pending_reorders"],
            "pending_pricing": pending["pending_pricing"],

            "total_inventory_items": len(items)
        },

        "availability": {
            "inventory_available": inventory_available,
            "forecast_available": forecast_available,

            "stockout_calculation_available": (
                inventory_available and forecast_available
            ),

            "overstock_calculation_available": (
                inventory_available and forecast_available
            ),

            "dead_stock_calculation_available": inventory_available
        },

        "thresholds": {
            "overstock_days": OVERSTOCK_DAYS_THRESHOLD,
            "dead_stock_days": DEAD_STOCK_DAYS_THRESHOLD,
            "dead_stock_lookback_days": DEAD_STOCK_LOOKBACK_DAYS,
            "lead_time_days": settings.default_lead_time_days,
            "safety_stock_days": settings.safety_stock_days
        },

        "details": {
            "stockout_risks": risk_data["stockout_results"],
            "overstock_risks": risk_data["overstock_results"],
            "dead_stock": dead_stock_results
        },

        "forecast_error": forecast_error,

        "messages": (
            []
            if inventory_available
            else [
                "No inventory records are available. "
                "The uploaded file must contain current_stock values "
                "or inventory must be entered manually."
            ]
        )
    }
