
import uuid
from datetime import datetime, timedelta
from typing import Optional

import numpy as np
import pandas as pd

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import (
    Column, DateTime, ForeignKey, Integer, String, Text, Float,
    UniqueConstraint
)
from sqlalchemy.orm import Session

from api.saas import (
    Base,
    engine,
    User,
    Business,
    Inventory,
    Upload,
    get_db,
    current_user,
    get_business,
    ready_upload,
    read_business_data,
    ensure_columns,
    normalize_role,
    require_roles,
    require_writer,
    session_response,
    password_hash,
)
from src.forecasting.business import forecast_business


router = APIRouter(prefix="/api")
class DecisionBody(BaseModel):
    decision: str = Field(min_length=1, max_length=20)
    note: Optional[str] = Field(default=None, max_length=1000)


# ============================================================
# DATABASE TABLES
# ============================================================

class ReorderRecommendation(Base):
    __tablename__ = "reorder_recommendations"

    id = Column(String, primary_key=True)
    business_id = Column(String, ForeignKey("businesses.id"), index=True)
    inventory_id = Column(String, ForeignKey("inventory.id"))
    store_nbr = Column(Integer)
    family = Column(String(150))
    current_stock = Column(Float)
    expected_demand = Column(Float)
    safety_stock = Column(Float)
    reorder_quantity = Column(Float)
    status = Column(String(30), default="pending")
    decision_note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class PricingRecommendation(Base):
    __tablename__ = "pricing_recommendations"

    id = Column(String, primary_key=True)
    business_id = Column(String, ForeignKey("businesses.id"), index=True)
    inventory_id = Column(String, ForeignKey("inventory.id"))
    store_nbr = Column(Integer)
    family = Column(String(150))
    current_price = Column(Float)
    unit_cost = Column(Float)
    recommended_price = Column(Float)
    current_margin_pct = Column(Float)
    recommended_margin_pct = Column(Float)
    reason = Column(Text)
    status = Column(String(30), default="pending")
    decision_note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Alert(Base):
    __tablename__ = "business_alerts"

    id = Column(String, primary_key=True)
    business_id = Column(String, ForeignKey("businesses.id"), index=True)
    alert_key = Column(String(250), nullable=False)
    alert_type = Column(String(50))
    severity = Column(String(20))
    title = Column(String(200))
    message = Column(Text)
    store_nbr = Column(Integer, nullable=True)
    family = Column(String(150), nullable=True)
    is_read = Column(Integer, default=0)
    is_active = Column(Integer, default=1)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("business_id", "alert_key"),
    )


class Supplier(Base):
    __tablename__ = "business_suppliers"

    id = Column(String, primary_key=True)
    business_id = Column(String, ForeignKey("businesses.id"), index=True)
    name = Column(String(150), nullable=False)
    contact = Column(String(150), nullable=True)
    email = Column(String(254), nullable=True)
    phone = Column(String(40), nullable=True)
    avg_lead_time_days = Column(Float, nullable=True)
    lead_time_std_days = Column(Float, nullable=True)
    on_time_rate_pct = Column(Float, nullable=True)
    delivery_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)


class SupplierProductLink(Base):
    __tablename__ = "business_supplier_products"

    id = Column(String, primary_key=True)
    business_id = Column(String, ForeignKey("businesses.id"), index=True, nullable=False)
    supplier_id = Column(String, ForeignKey("business_suppliers.id"), index=True, nullable=False)
    product_id = Column(String(150), nullable=False)
    lead_time_days = Column(Integer, nullable=True)
    minimum_order_quantity = Column(Float, nullable=True)
    is_primary = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("business_id", "supplier_id", "product_id"),
    )


class BusinessAssumption(Base):
    __tablename__ = "business_assumptions"

    id = Column(String, primary_key=True)
    business_id = Column(
        String, ForeignKey("businesses.id"), unique=True, index=True
    )
    safety_stock_days = Column(Float, default=2)
    default_lead_time_days = Column(Integer, default=7)
    target_margin_pct = Column(Float, default=25)
    maximum_price_change_pct = Column(Float, default=10)
    forecast_horizon_days = Column(Integer, default=7)
    currency_code = Column(String(3), default="INR")
    currency_symbol = Column(String(8), default="₹")
    updated_at = Column(DateTime, default=datetime.utcnow)


class UserInvitation(Base):
    __tablename__ = "user_invitations"

    id = Column(String, primary_key=True)
    business_id = Column(String, ForeignKey("businesses.id"), index=True)
    email = Column(String(254), nullable=False)
    role = Column(String(20), default="viewer")
    invitation_token = Column(String, unique=True, nullable=False)
    status = Column(String(20), default="pending")
    created_at = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)

# Safe additive migrations (SQLite and PostgreSQL). Existing records are kept.
ensure_columns("business_suppliers", {
    "avg_lead_time_days": "FLOAT",
    "lead_time_std_days": "FLOAT",
    "on_time_rate_pct": "FLOAT",
    "delivery_count": "INTEGER NOT NULL DEFAULT 0",
})
ensure_columns("business_supplier_products", {
    "is_primary": "INTEGER NOT NULL DEFAULT 0",
})
ensure_columns("business_assumptions", {
    "currency_code": "VARCHAR(3) NOT NULL DEFAULT 'INR'",
    "currency_symbol": "VARCHAR(8) NOT NULL DEFAULT '₹'",
})
ensure_columns("business_alerts", {
    "store_nbr": "INTEGER",
    "family": "VARCHAR(150)",
    "is_active": "INTEGER NOT NULL DEFAULT 1",
})
with engine.begin() as _connection:
    _connection.exec_driver_sql("UPDATE user_invitations SET role = 'viewer' WHERE role = 'staff'")


# ============================================================
# COMMON HELPERS
# ============================================================

def fail(status, message):
    from fastapi import HTTPException
    raise HTTPException(status_code=status, detail=message)


def get_ready_data(db, user):
    """Return validated sales history when present; inventory-only is valid."""
    upload = ready_upload(db, user)
    if not upload:
        return None, pd.DataFrame(columns=["date", "store_nbr", "family", "sales", "sales_measure"])
    data = read_business_data(upload)
    return upload, data


def get_assumptions(db, business_id):
    settings = db.query(BusinessAssumption).filter(
        BusinessAssumption.business_id == business_id
    ).first()

    if not settings:
        business = db.query(Business).filter(Business.id == business_id).first()
        currency_defaults = {
            "IN": ("INR", "₹"), "CN": ("CNY", "¥"), "JP": ("JPY", "¥"),
            "US": ("USD", "$"), "GB": ("GBP", "£"), "CA": ("CAD", "$"), "AU": ("AUD", "$"),
        }
        code, symbol = currency_defaults.get(getattr(business, "country_code", "IN"), ("INR", "₹"))
        settings = BusinessAssumption(
            id=str(uuid.uuid4()),
            business_id=business_id,
            currency_code=code,
            currency_symbol=symbol,
        )
        db.add(settings)
        db.commit()
        db.refresh(settings)

    return settings


def assumptions_response(item):
    return {
        "safety_stock_days": item.safety_stock_days,
        "default_lead_time_days": item.default_lead_time_days,
        "target_margin_pct": item.target_margin_pct,
        "maximum_price_change_pct": item.maximum_price_change_pct,
        "forecast_horizon_days": item.forecast_horizon_days,
        "currency_code": item.currency_code or "INR",
        "currency_symbol": item.currency_symbol or "₹",
        "updated_at": item.updated_at.isoformat()
    }


def unit_sales_available(data):
    if data is None or data.empty or "sales_measure" not in data.columns:
        return False
    measures = set(data["sales_measure"].dropna().astype(str).str.strip().str.lower().unique())
    return measures == {"units"}


def require_unit_sales(data):
    if data is None or "sales_measure" not in data.columns:
        fail(422, "Inventory demand calculations require sales measured in units. Please upload and map a quantity-sold column.")
    if not unit_sales_available(data):
        fail(422, "Inventory demand calculations require unit sales. Your uploaded forecast target is revenue, which cannot be treated as stock units.")


def inventory_horizon(settings):
    """One horizon for every stock calculation so all pages agree.

    Covers the business lead time plus safety days, at least the model's
    16-day evaluated window, at most the 28-day maximum.
    """
    from src.forecasting.business import MAX_FORECAST_HORIZON, MODEL_HORIZON
    lead = int(settings.default_lead_time_days or 7)
    safety = int(np.ceil(float(settings.safety_stock_days or 0)))
    return int(min(MAX_FORECAST_HORIZON, max(MODEL_HORIZON, lead + safety)))


def get_forecast_for_inventory(db, upload, data, horizon):
    """Unit-demand forecast rows from the shared forecast run."""
    from api.forecast_service import ForecastUnavailable, forecast_frame, get_forecast_run, operational_start

    require_unit_sales(data)
    try:
        run = get_forecast_run(db, upload)
    except ForecastUnavailable as error:
        fail(422, str(error))
    forecast = forecast_frame(run, horizon, start=operational_start(run))
    if forecast.empty:
        fail(422, "The ML model returned no forecast records.")
    return forecast


class ForecastSeries:
    """Sorted dates and non-negative daily predictions for one store/product."""
    __slots__ = ("dates", "values")

    def __init__(self, dates, values):
        self.dates = dates
        self.values = values


def index_forecast(forecast):
    """(store_nbr, family) -> ForecastSeries, built once per request."""
    if isinstance(forecast, dict):
        return forecast
    frame = forecast.sort_values(["store_nbr", "family", "date"])
    values = pd.to_numeric(frame["predicted_sales"], errors="coerce").fillna(0).clip(lower=0).to_numpy(dtype=float)
    dates = pd.to_datetime(frame["date"]).dt.date.to_numpy()
    keys = list(zip(frame["store_nbr"].astype(int), frame["family"].astype(str)))
    index = {}
    start = 0
    for position in range(1, len(keys) + 1):
        if position == len(keys) or keys[position] != keys[start]:
            index[keys[start]] = ForecastSeries(dates[start:position], values[start:position])
            start = position
    return index


def _logistic(x):
    return 100 / (1 + np.exp(-np.clip(x, -60, 60)))


def _risk_score(value):
    return int(max(0, min(100, round(float(value)))))


def _risk_level(stockout_score, overstock_score):
    score = max(stockout_score, overstock_score)
    if score >= 67:
        return "high"
    if score >= 34:
        return "medium"
    return "low"


def inventory_risk(item, forecast, safety_days, lead_time):
    series = index_forecast(forecast).get((int(item.store_nbr), str(item.family))) if not isinstance(forecast, dict) \
        else forecast.get((int(item.store_nbr), str(item.family)))
    if series is None or len(series.values) == 0:
        return None
    daily = series.values
    available_days = len(daily)
    effective_lead = int(item.lead_time_days or lead_time or 7)
    safety_days = max(0.0, float(safety_days or 0))
    current_stock = max(0.0, float(item.current_stock or 0))
    average_daily_demand = float(np.mean(daily)) if available_days else 0.0
    covered_days = min(effective_lead, available_days)
    expected_demand = float(np.sum(daily[:covered_days]))
    safety_stock = average_daily_demand * safety_days
    days_remaining = (
        current_stock / average_daily_demand
        if average_daily_demand > 0 else None
    )
    sufficient = available_days >= effective_lead
    reorder_quantity = (
        max(0.0, expected_demand + safety_stock - current_stock)
        if sufficient else None
    )

    if average_daily_demand <= 0:
        stockout_score = 0 if current_stock > 0 else 100
        overstock_score = 100 if current_stock > 0 else 0
    else:
        cover = days_remaining or 0.0
        stockout_score = _risk_score(_logistic((effective_lead + safety_days - cover) / 2.0))
        overstock_score = _risk_score(_logistic((cover - 30.0) / 5.0))

    risk = _risk_level(stockout_score, overstock_score)
    stockout_risk_level = (
        "high" if stockout_score >= 67
        else "medium" if stockout_score >= 34
        else "low"
    )
    stockout_date = None
    if current_stock <= 0 and available_days:
        stockout_date = series.dates[0]
    elif current_stock > 0:
        cumulative = np.cumsum(daily)
        hit = np.flatnonzero(cumulative >= current_stock)
        if len(hit):
            stockout_date = series.dates[int(hit[0])]

    reorder_date = (
        stockout_date - timedelta(days=effective_lead)
        if stockout_date is not None else None
    )
    if reorder_date is not None and reorder_date < series.dates[0]:
        reorder_date = series.dates[0]

    reason_parts = []
    if days_remaining is None:
        reason_parts.append("No positive forecast demand is available for this product.")
    else:
        reason_parts.append(f"Current stock covers approximately {days_remaining:.1f} days of forecast demand.")
        if days_remaining <= effective_lead + safety_days:
            reason_parts.append("Coverage is at or below lead time plus safety-stock days.")
        elif days_remaining > 30:
            reason_parts.append("Stock coverage exceeds the 30-day overstock review threshold.")
    if not item.lead_time_days:
        reason_parts.append("Lead time uses the business default and is an assumption.")

    return {
        "inventory_id": item.id,
        "store_nbr": int(item.store_nbr),
        "family": str(item.family),
        "current_stock": round(current_stock, 2),
        "avg_daily_forecast": round(average_daily_demand, 2),
        "average_daily_demand": round(average_daily_demand, 2),
        "expected_demand": round(expected_demand, 2),
        "safety_stock": round(safety_stock, 2),
        "days_of_cover": round(days_remaining, 2) if days_remaining is not None else None,
        "days_of_stock_remaining": round(days_remaining, 2) if days_remaining is not None else None,
        "lead_time_days": effective_lead,
        "stockout_risk": stockout_score,
        "overstock_risk": overstock_score,
        "risk_level": risk,
        "inventory_risk": stockout_risk_level,
        "reorder_quantity": round(reorder_quantity, 2) if reorder_quantity is not None else None,
        "reorder_qty": round(reorder_quantity, 2) if reorder_quantity is not None else None,
        "expected_stockout_date": stockout_date.isoformat() if stockout_date else None,
        "reorder_date": reorder_date.isoformat() if reorder_date else None,
        "pack_size": item.pack_size,
        "confidence_level": "low",
        "is_assumed": not bool(item.lead_time_days),
        "forecast_horizon_insufficient": not sufficient,
        "reason": " ".join(reason_parts)
    }


def create_alert(
    db, business_id, key, alert_type, severity, title, message,
    store_nbr=None, family=None, existing_by_key=None
):
    if existing_by_key is not None:
        existing = existing_by_key.get(key)
    else:
        existing = db.query(Alert).filter(
            Alert.business_id == business_id,
            Alert.alert_key == key
        ).first()
    if existing:
        was_inactive = not bool(existing.is_active)
        existing.severity = severity
        existing.title = title
        existing.message = message
        existing.store_nbr = store_nbr
        existing.family = family
        existing.is_active = 1
        if was_inactive:
            existing.is_read = 0
        return existing

    alert = Alert(
        id=str(uuid.uuid4()),
        business_id=business_id,
        alert_key=key,
        alert_type=alert_type,
        severity=severity,
        title=title,
        message=message,
        store_nbr=store_nbr,
        family=family,
        is_active=1
    )
    db.add(alert)
    if existing_by_key is not None:
        existing_by_key[key] = alert
    return alert


def paginate_rows(rows, query, filter_keys=()):
    result = list(rows)
    for key in filter_keys:
        value = query.get(key)
        if value is not None and value != "":
            result = [row for row in result if str(row.get(key)) == str(value)]
    search = str(query.get("search") or "").strip().lower()[:100]
    if search:
        result = [
            row for row in result
            if any(value is not None and not isinstance(value, (dict, list)) and search in str(value).lower()
                   for value in row.values())
        ]
    sort_by = query.get("sort_by")
    sort_dir = -1 if str(query.get("sort_dir", "desc")).lower() == "desc" else 1
    if sort_by and result and sort_by in result[0]:
        result.sort(
            key=lambda row: (row.get(sort_by) is None, row.get(sort_by)),
            reverse=(sort_dir == -1)
        )
    page_size = min(100, max(1, int(query.get("page_size") or 25)))
    page = max(1, int(query.get("page") or 1))
    start = (page - 1) * page_size
    return {
        "items": result[start:start + page_size],
        "total_items": len(result),
        "page": page,
        "page_size": page_size
    }
@router.post("/reorder/{recommendation_id}/decision")
def decide_reorder(
    recommendation_id: str,
    body: DecisionBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    decision = body.decision.strip().lower()

    if decision not in ("approved", "rejected"):
        fail(422, "Decision must be approved or rejected.")

    require_roles(user, "owner", "manager", action="decide reorder recommendations")

    recommendation = db.query(ReorderRecommendation).filter(
        ReorderRecommendation.id == recommendation_id,
        ReorderRecommendation.business_id == user.business_id
    ).first()

    if not recommendation:
        fail(404, "Reorder recommendation not found.")

    if recommendation.status != "pending":
        fail(409, "This reorder recommendation has already been decided.")

    recommendation.status = decision
    recommendation.decision_note = body.note

    db.commit()

    return {
        "status": decision,
        "recommendation_id": recommendation.id,
        "decision": decision,
        "note": recommendation.decision_note
    }

def require_owner(user):
    if normalize_role(user.role) != "owner":
        fail(403, "Only the business owner can perform this action.")


# ============================================================
# INVENTORY RISK
# ============================================================

def series_confidence(db, upload):
    """Per store/product confidence from the shared run's evaluation window."""
    from api.forecast_service import confidence_from_wape, get_forecast_run, ForecastUnavailable
    try:
        run = get_forecast_run(db, upload)
    except ForecastUnavailable:
        return {}
    rows = pd.DataFrame(run.get("evaluation_rows") or [])
    if rows.empty:
        return {}
    rows["abs_error"] = (rows["actual_sales"] - rows["forecast_sales"]).abs()
    grouped = rows.groupby(["store_nbr", "family"]).agg(actual=("actual_sales", "sum"), error=("abs_error", "sum"))
    return {
        (int(store), str(product)): confidence_from_wape(
            float(values.error / values.actual * 100) if values.actual > 0 else None
        )
        for (store, product), values in grouped.iterrows()
    }


@router.get("/inventory/risk")
def get_inventory_risk(
    horizon: Optional[int] = Query(None, ge=1, le=28),
    store_nbr: Optional[int] = None,
    family: Optional[str] = None,
    risk_level: Optional[str] = None,
    risk_type: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    sort_by: Optional[str] = None,
    sort_dir: str = "desc",
    search: Optional[str] = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    """Stockout/overstock risk for every stocked product of this business.

    Alerts are refreshed centrally by the business-intelligence refresh (see
    api.business_metrics) so this read-only page cannot disagree with it.
    """
    pagination = {"page": page, "page_size": page_size, "sort_by": sort_by, "sort_dir": sort_dir, "search": search}
    upload, data = get_ready_data(db, user)
    items = db.query(Inventory).filter(Inventory.business_id == user.business_id).all()
    if not items:
        return {**paginate_rows([], pagination), "business_id": user.business_id, "items_analyzed": 0, "availability": {"available": False, "reason": "Upload or enter current inventory before calculating stock risk."}}
    if upload is None or data.empty:
        return {**paginate_rows([], pagination), "business_id": user.business_id, "items_analyzed": 0, "availability": {"available": False, "reason": "Inventory records are available, but demand-risk calculations need validated unit-sales history."}}
    settings = get_assumptions(db, user.business_id)
    effective_horizon = horizon or inventory_horizon(settings)
    try:
        forecast = index_forecast(get_forecast_for_inventory(db, upload, data, effective_horizon))
    except HTTPException as error:
        reason = error.detail if isinstance(error.detail, str) else "Forecast unavailable."
        return {**paginate_rows([], pagination), "business_id": user.business_id, "items_analyzed": 0, "availability": {"available": False, "reason": reason}}
    confidence = series_confidence(db, upload)

    results = []
    without_forecast = 0
    for item in items:
        result = inventory_risk(item, forecast, settings.safety_stock_days, settings.default_lead_time_days)
        if not result:
            without_forecast += 1
            continue
        result["confidence_level"] = confidence.get((int(item.store_nbr), str(item.family)), "low")
        results.append(result)

    if store_nbr is not None:
        results = [row for row in results if row["store_nbr"] == store_nbr]
    if family:
        results = [row for row in results if row["family"] == family]
    if risk_level:
        results = [row for row in results if row["risk_level"] == risk_level.lower()]
    if risk_type == "stockout":
        results = [row for row in results if row["stockout_risk"] >= 34]
    elif risk_type == "overstock":
        results = [row for row in results if row["overstock_risk"] >= 34]

    return {
        **paginate_rows(results, {**pagination, "sort_by": sort_by or ("overstock_risk" if risk_type == "overstock" else "stockout_risk")}),
        "business_id": user.business_id,
        "items_analyzed": len(results),
        "items_without_sales_history": without_forecast,
        "horizon_days": effective_horizon,
        "availability": {
            "available": True,
            "reason": (
                f"{without_forecast} stocked item(s) have no matching sales history, so their demand risk cannot be calculated."
                if without_forecast else None
            ),
        },
    }


# ============================================================
# REORDER RECOMMENDATIONS
# ============================================================


@router.get("/reorder/recommendations")
def get_reorder_recommendations(
    horizon: Optional[int] = Query(None, ge=1, le=28),
    store_nbr: Optional[int] = None,
    family: Optional[str] = None,
    status: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    sort_by: Optional[str] = None,
    sort_dir: str = "asc",
    search: Optional[str] = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    upload, data = get_ready_data(db, user)

    inventory = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).all()

    pagination = {
        "page": page,
        "page_size": page_size,
        "sort_by": sort_by,
        "sort_dir": sort_dir,
        "search": search
    }

    if not inventory:
        return {
            **paginate_rows([], pagination),
            "availability": {
                "available": False,
                "reason": "Upload or enter current inventory before calculating reorder quantities."
            }
        }

    if upload is None or data.empty:
        return {
            **paginate_rows([], pagination),
            "availability": {
                "available": False,
                "reason": "Reorder quantities require validated unit-sales history and a trained demand forecast."
            }
        }

    settings = get_assumptions(db, user.business_id)
    effective_horizon = horizon or inventory_horizon(settings)

    try:
        forecast_lookup = index_forecast(get_forecast_for_inventory(db, upload, data, effective_horizon))
    except HTTPException as error:
        return {
            **paginate_rows([], pagination),
            "availability": {
                "available": False,
                "reason": error.detail if isinstance(error.detail, str) else "Forecast unavailable."
            }
        }
    confidence = series_confidence(db, upload)

    inventory_ids = [item.id for item in inventory]

    # Fetch recommendation history in one query instead of querying
    # the database separately for every inventory item.
    existing_recommendations = (
        db.query(ReorderRecommendation)
        .filter(
            ReorderRecommendation.business_id == user.business_id,
            ReorderRecommendation.inventory_id.in_(inventory_ids)
        )
        .order_by(ReorderRecommendation.created_at.desc())
        .all()
    )

    recommendations_by_inventory = {}

    for recommendation in existing_recommendations:
        recommendations_by_inventory.setdefault(
            recommendation.inventory_id, []
        ).append(recommendation)

    rows = []

    for item in inventory:

        item_forecast = forecast_lookup.get(
            (int(item.store_nbr), str(item.family))
        )

        if item_forecast is None:
            risk = None
        else:
            risk = inventory_risk(
                item,
                forecast_lookup,
                settings.safety_stock_days,
                settings.default_lead_time_days
            )

        item_history = recommendations_by_inventory.get(
            item.id, []
        )

        latest = item_history[0] if item_history else None

        pending_old = [
            record for record in item_history
            if record.status == "pending"
        ]

        if (
            not risk
            or risk["reorder_quantity"] is None
            or risk["reorder_quantity"] <= 0
        ):
            for old in pending_old:
                old.status = "superseded"
            continue

        quantity = float(risk["reorder_quantity"])

        minimum_order = (
            float(item.minimum_order_quantity)
            if item.minimum_order_quantity
            and item.minimum_order_quantity > 0
            else None
        )

        pack_size = (
            float(item.pack_size)
            if item.pack_size and item.pack_size > 0
            else None
        )

        if minimum_order:
            quantity = max(quantity, minimum_order)

        if pack_size:
            quantity = float(
                np.ceil(quantity / pack_size) * pack_size
            )
        else:
            quantity = float(np.ceil(quantity))

        if latest and latest.status == "pending":
            recommendation = latest
            recommendation.current_stock = risk["current_stock"]
            recommendation.expected_demand = risk["expected_demand"]
            recommendation.safety_stock = risk["safety_stock"]
            recommendation.reorder_quantity = quantity

        elif (
            latest
            and latest.status != "pending"
            and abs(
                float(latest.current_stock or 0)
                - risk["current_stock"]
            ) < 0.01
            and abs(
                float(latest.reorder_quantity or 0)
                - quantity
            ) < 0.01
        ):
            recommendation = latest

        else:
            recommendation = ReorderRecommendation(
                id=str(uuid.uuid4()),
                business_id=user.business_id,
                inventory_id=item.id,
                store_nbr=item.store_nbr,
                family=item.family,
                current_stock=risk["current_stock"],
                expected_demand=risk["expected_demand"],
                safety_stock=risk["safety_stock"],
                reorder_quantity=quantity,
                status="pending"
            )

            db.add(recommendation)

            # Keep the in-memory history current during this request.
            recommendations_by_inventory.setdefault(
                item.id, []
            ).insert(0, recommendation)

        rows.append({
            "recommendation_id": recommendation.id,
            "inventory_id": item.id,
            "store_nbr": item.store_nbr,
            "family": item.family,
            "reorder_qty": round(quantity, 2),
            "reorder_date": risk["reorder_date"],
            "expected_stockout_date": risk["expected_stockout_date"],
            "pack_size": pack_size,
            "minimum_order_quantity": minimum_order,
            "current_stock": risk["current_stock"],
            "expected_demand": risk["expected_demand"],
            "lead_time_days": risk["lead_time_days"],
            "supplier_name": item.supplier_name,
            "confidence_level": confidence.get((int(item.store_nbr), str(item.family)), "low"),
            "reason": (
                risk["reason"]
                + f" Reorder quantity includes "
                + f"{risk['safety_stock']:.2f} units of safety stock."
            ),
            "status": recommendation.status,
            "decision": (
                recommendation.status
                if recommendation.status != "pending"
                else None
            ),
            "note": recommendation.decision_note,
            "is_assumed": risk["is_assumed"]
        })

    db.commit()

    if store_nbr is not None:
        rows = [
            row for row in rows
            if row["store_nbr"] == store_nbr
        ]

    if family:
        rows = [
            row for row in rows
            if row["family"] == family
        ]

    if status:
        rows = [
            row for row in rows
            if row["status"] == status
        ]

    return {
        **paginate_rows(
            rows,
            {
                **pagination,
                "sort_by": sort_by or "reorder_date"
            }
        ),
        "horizon_days": effective_horizon,
        "availability": {"available": True, "reason": None},
    }



# ============================================================
# DEAD STOCK
# ============================================================

@router.get("/dead-stock")
def get_dead_stock(
    store_nbr: Optional[int] = None,
    family: Optional[str] = None,
    suggested_action: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    sort_by: Optional[str] = None,
    sort_dir: str = "desc",
    search: Optional[str] = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    upload, data = get_ready_data(db, user)
    inventory = db.query(Inventory).filter(Inventory.business_id == user.business_id).all()
    from api.business_metrics import calculate_dead_stock
    measures = set(data["sales_measure"].dropna().astype(str).str.strip().str.lower().unique()) if "sales_measure" in data.columns else set()
    unit_sales_available = upload is not None and not data.empty and measures == {"units"}
    results = calculate_dead_stock(data, inventory) if unit_sales_available else []
    active_keys = set()
    for row in results:
        key = f"dead_stock:{row['inventory_id']}"
        active_keys.add(key)
        create_alert(db, user.business_id, key, "dead_stock", "warning", "Possible dead stock", row["reason"], row["store_nbr"], row["family"])
    old = db.query(Alert).filter(Alert.business_id == user.business_id, Alert.alert_type == "dead_stock", Alert.is_active == 1).all()
    for alert in old:
        if alert.alert_key not in active_keys:
            alert.is_active = 0
    db.commit()

    if store_nbr is not None:
        results = [row for row in results if row["store_nbr"] == store_nbr]
    if family:
        results = [row for row in results if row["family"] == family]
    if suggested_action:
        results = [row for row in results if row["suggested_action"] == suggested_action]
    return {**paginate_rows(results, {"page": page, "page_size": page_size, "sort_by": sort_by or "days_since_last_sale", "sort_dir": sort_dir, "search": search}), "availability": {"available": unit_sales_available, "reason": None if unit_sales_available else "Dead-stock analysis requires dated unit-sales history. Revenue totals and current stock alone cannot prove that a product is unsold."}, "warning": "Dead-stock status is a sales-history indicator, not proof that a product is obsolete."}


# ============================================================
# DYNAMIC PRICING RECOMMENDATIONS
# ============================================================

@router.get("/pricing/recommendations")
def get_pricing_recommendations(
    store_nbr: Optional[int] = None,
    family: Optional[str] = None,
    status: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    sort_by: Optional[str] = None,
    sort_dir: str = "desc",
    search: Optional[str] = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    settings = get_assumptions(db, user.business_id)
    items = db.query(Inventory).filter(Inventory.business_id == user.business_id).all()
    target_margin = float(settings.target_margin_pct or 25)
    max_change = float(settings.maximum_price_change_pct or 10) / 100
    rows = []

    for item in items:
        cost = float(item.unit_cost or 0)
        current_price = float(item.selling_price or 0)
        if cost <= 0 or current_price <= 0 or target_margin <= 0 or target_margin >= 100:
            pending_old = db.query(PricingRecommendation).filter(
                PricingRecommendation.business_id == user.business_id,
                PricingRecommendation.inventory_id == item.id,
                PricingRecommendation.status == "pending"
            ).all()
            for old in pending_old:
                old.status = "superseded"
            continue
        current_margin = ((current_price - cost) / current_price) * 100
        if current_margin >= target_margin:
            pending_old = db.query(PricingRecommendation).filter(
                PricingRecommendation.business_id == user.business_id,
                PricingRecommendation.inventory_id == item.id,
                PricingRecommendation.status == "pending"
            ).all()
            for old in pending_old:
                old.status = "superseded"
            continue

        margin_floor = cost / (1 - target_margin / 100)
        min_allowed = max(margin_floor, current_price * (1 - max_change))
        max_allowed = current_price * (1 + max_change)
        if min_allowed > max_allowed:
            continue
        recommended = min(max(margin_floor, min_allowed), max_allowed)
        current_margin = ((current_price - cost) / current_price) * 100
        new_margin = ((recommended - cost) / recommended) * 100
        reason = (
            "Recommended price is calculated from actual unit cost, the configured target margin "
            "and the maximum allowed price movement. Demand elasticity has not been estimated, "
            "so expected demand change is not claimed."
        )

        latest = db.query(PricingRecommendation).filter(
            PricingRecommendation.business_id == user.business_id,
            PricingRecommendation.inventory_id == item.id
        ).order_by(PricingRecommendation.created_at.desc()).first()
        if latest and latest.status == "pending":
            recommendation = latest
            recommendation.current_price = current_price
            recommendation.unit_cost = cost
            recommendation.recommended_price = round(recommended, 2)
            recommendation.current_margin_pct = round(current_margin, 2)
            recommendation.recommended_margin_pct = round(new_margin, 2)
            recommendation.reason = reason
        elif latest and latest.status != "pending" and abs(float(latest.current_price or 0) - current_price) < 0.01 and abs(float(latest.unit_cost or 0) - cost) < 0.01 and abs(float(latest.recommended_price or 0) - recommended) < 0.01:
            recommendation = latest
        else:
            recommendation = PricingRecommendation(
                id=str(uuid.uuid4()), business_id=user.business_id, inventory_id=item.id,
                store_nbr=item.store_nbr, family=item.family, current_price=current_price,
                unit_cost=cost, recommended_price=round(recommended, 2),
                current_margin_pct=round(current_margin, 2),
                recommended_margin_pct=round(new_margin, 2), reason=reason, status="pending"
            )
            db.add(recommendation)

        rows.append({
            "recommendation_id": recommendation.id,
            "store_nbr": item.store_nbr,
            "family": item.family,
            "current_price": round(current_price, 2),
            "recommended_price": round(recommended, 2),
            "unit_cost": round(cost, 2),
            "min_allowed_price": round(min_allowed, 2),
            "max_allowed_price": round(max_allowed, 2),
            "current_margin_pct": round(current_margin, 2),
            "new_margin_pct": round(new_margin, 2),
            "expected_demand_change_pct": None,
            "confidence_level": "low",
            "reason": reason,
            "status": recommendation.status,
            "decision": recommendation.status if recommendation.status != "pending" else None,
            "note": recommendation.decision_note,
            "is_assumed": False
        })

    db.commit()
    cost_inputs_available = any(float(item.unit_cost or 0) > 0 and float(item.selling_price or 0) > 0 for item in items)
    if store_nbr is not None:
        rows = [row for row in rows if row["store_nbr"] == store_nbr]
    if family:
        rows = [row for row in rows if row["family"] == family]
    if status:
        rows = [row for row in rows if row["status"] == status]
    return {**paginate_rows(rows, {"page": page, "page_size": page_size, "sort_by": sort_by or "recommended_price", "sort_dir": sort_dir, "search": search}), "availability": {"available": cost_inputs_available, "reason": None if cost_inputs_available else "Dynamic pricing requires an actual unit_cost and current selling price for the same product. A selling price alone is not a cost."}, "method": "cost_and_target_margin", "limitation": "Demand elasticity is not estimated; expected demand change is therefore unavailable."}


@router.post("/pricing/{recommendation_id}/decision")
def decide_pricing(
    recommendation_id: str,
    body: DecisionBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    decision = body.decision.strip().lower()

    if decision not in ("approved", "rejected", "applied"):
        fail(422, "Decision must be approved, rejected or applied.")
    require_owner(user)

    recommendation = db.query(PricingRecommendation).filter(
        PricingRecommendation.id == recommendation_id,
        PricingRecommendation.business_id == user.business_id
    ).first()

    if not recommendation:
        fail(404, "Pricing recommendation not found.")
    if recommendation.status != "pending":
        fail(409, "This pricing recommendation has already been decided.")

    recommendation.status = decision
    recommendation.decision_note = body.note

    if decision == "applied":
        item = db.query(Inventory).filter(
            Inventory.id == recommendation.inventory_id,
            Inventory.business_id == user.business_id
        ).first()

        if item:
            item.selling_price = recommendation.recommended_price
            item.updated_at = datetime.utcnow()

    db.commit()

    return {
        "status": decision,
        "recommendation_id": recommendation.id,
        "decision": decision,
        "note": recommendation.decision_note
    }


# ============================================================
# ALERTS
# ============================================================

@router.get("/alerts")
def get_alerts(
    severity: Optional[str] = None,
    is_read: Optional[bool] = None,
    type: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    sort_by: Optional[str] = None,
    sort_dir: str = "desc",
    search: Optional[str] = None,
    refresh: bool = True,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    if refresh:
        # Make sure alerts reflect the latest data even if the Dashboard was
        # not opened first. Uses the cached forecast run, so this is cheap.
        try:
            from api.business_metrics import refresh_business_intelligence
            refresh_business_intelligence(db, user)
        except HTTPException:
            db.rollback()
        except Exception as error:
            db.rollback()
            print("Alert refresh skipped:", repr(error))
    query = db.query(Alert).filter(
        Alert.business_id == user.business_id,
        Alert.is_active == 1
    )
    if severity:
        query = query.filter(Alert.severity == severity)
    if is_read is not None:
        query = query.filter(Alert.is_read == (1 if is_read else 0))
    if type:
        query = query.filter(Alert.alert_type == type)
    alerts = query.order_by(Alert.created_at.desc()).all()
    rows = [
        {
            "alert_id": item.id,
            "type": item.alert_type,
            "severity": item.severity,
            "title": item.title,
            "message": item.message,
            "store_nbr": item.store_nbr,
            "family": item.family,
            "is_read": bool(item.is_read),
            "created_at": item.created_at.isoformat()
        }
        for item in alerts
    ]
    return paginate_rows(rows, {"page": page, "page_size": page_size, "sort_by": sort_by or "created_at", "sort_dir": sort_dir, "search": search})


@router.post("/alerts/{alert_id}/read")
def mark_alert_read(
    alert_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    alert = db.query(Alert).filter(
        Alert.id == alert_id,
        Alert.business_id == user.business_id
    ).first()

    if not alert:
        fail(404, "Alert not found.")

    alert.is_read = 1
    db.commit()

    return {"status": "read", "alert_id": alert.id}


# ============================================================
# SUPPLIERS
# ============================================================

@router.get("/suppliers")
def get_suppliers(
    risk_level: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    sort_by: Optional[str] = None,
    sort_dir: str = "asc",
    search: Optional[str] = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    records = db.query(Supplier).filter(
        Supplier.business_id == user.business_id
    ).order_by(Supplier.name).all()
    results = []
    for supplier in records:
        links = db.query(SupplierProductLink).filter(
            SupplierProductLink.business_id == user.business_id,
            SupplierProductLink.supplier_id == supplier.id,
        ).all()
        lead_times = [int(link.lead_time_days) for link in links if link.lead_time_days is not None and link.lead_time_days > 0]
        results.append({
            "supplier_id": supplier.id,
            "supplier_name": supplier.name,
            "contact": supplier.contact,
            "email": supplier.email,
            "phone": supplier.phone,
            "products_count": len({link.product_id for link in links}),
            "avg_lead_time_days": supplier.avg_lead_time_days if supplier.avg_lead_time_days is not None else (round(sum(lead_times) / len(lead_times), 1) if lead_times else None),
            "lead_time_std_days": supplier.lead_time_std_days,
            "on_time_rate_pct": supplier.on_time_rate_pct,
            "delivery_count": int(supplier.delivery_count or 0),
            "risk_level": ("high" if supplier.on_time_rate_pct is not None and supplier.on_time_rate_pct < 80 else "medium" if supplier.on_time_rate_pct is not None and supplier.on_time_rate_pct < 90 else "low" if supplier.on_time_rate_pct is not None else None),
            "is_assumed": False,
            "source": "uploaded_supplier_records",
        })
    if risk_level:
        results = [row for row in results if row.get("risk_level") == risk_level.lower()]
    return {**paginate_rows(results, {"page": page, "page_size": page_size, "sort_by": sort_by or "supplier_name", "sort_dir": sort_dir, "search": search}), "availability": {"available": bool(records), "delivery_performance_available": any(row.get("delivery_count", 0) for row in results), "reason": None if records else "Upload and approve supplier records to view supplier details. Delivery reliability requires receipt history."}}


# ============================================================
# WHAT-IF SIMULATION
# ============================================================

class WhatIfBody(BaseModel):
    store_nbr: int = Field(ge=1)
    family: str = Field(min_length=1, max_length=150)
    horizon_days: int = Field(default=7, ge=1, le=28)
    price_change_pct: float = Field(default=0, ge=-30, le=30)
    demand_change_pct: float = Field(default=0, ge=-50, le=50)
    supplier_delay_days: int = Field(default=0, ge=0, le=14)


@router.post("/what-if")
def run_what_if(
    body: WhatIfBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_roles(user, "owner", "manager", action="run What-If simulations")
    upload, data = get_ready_data(db, user)
    if upload is None or data.empty:
        fail(422, "What-If simulations require validated unit-sales history and a trained business forecast. Inventory-only data is not enough.")
    item = db.query(Inventory).filter(
        Inventory.business_id == user.business_id,
        Inventory.store_nbr == body.store_nbr,
        Inventory.family == body.family
    ).first()
    # A product with sales history but no stock record can still be simulated
    # for demand, revenue and profit; stock-based results are then left empty
    # rather than inventing a stock quantity.
    settings = get_assumptions(db, user.business_id)
    forecast = get_forecast_for_inventory(db, upload, data, body.horizon_days)
    selected = forecast[
        (forecast["store_nbr"] == body.store_nbr)
        & (forecast["family"].astype(str) == body.family)
    ].sort_values("date")
    if selected.empty:
        fail(404, "No forecast exists for this product in the selected horizon.")

    predicted = pd.to_numeric(selected["predicted_sales"], errors="coerce").fillna(0).clip(lower=0)
    baseline_units = float(predicted.sum())
    history = data[
        (pd.to_numeric(data["store_nbr"], errors="coerce") == body.store_nbr)
        & (data["family"].astype(str) == body.family)
    ].sort_values("date")

    def latest_from_history(column):
        if column not in history.columns:
            return 0.0
        values = pd.to_numeric(history[column], errors="coerce").dropna()
        return float(values.iloc[-1]) if not values.empty else 0.0

    stock_known = item is not None and item.current_stock is not None
    current_stock = max(0.0, float(item.current_stock or 0)) if stock_known else None
    current_price = float(item.selling_price or 0) if item and item.selling_price else latest_from_history("current_price")
    unit_cost = float(item.unit_cost or 0) if item and item.unit_cost else latest_from_history("unit_cost")
    pack_size = float(item.pack_size) if item and item.pack_size else None
    base_lead = int((item.lead_time_days if item else None) or settings.default_lead_time_days or 7)
    scenario_lead = base_lead + body.supplier_delay_days
    safety_days = float(settings.safety_stock_days or 0)

    def metrics(units, price, lead):
        average_daily = units / max(1, body.horizon_days)
        revenue = units * price if price > 0 else None
        profit = units * (price - unit_cost) if price > 0 and unit_cost > 0 else None
        if current_stock is None:
            return {
                "total_forecast_units": round(units, 2),
                "expected_revenue": round(revenue, 2) if revenue is not None else None,
                "expected_profit": round(profit, 2) if profit is not None else None,
                "stockout_risk": None, "overstock_risk": None, "days_of_cover": None, "reorder_qty": None,
            }
        cover = current_stock / average_daily if average_daily > 0 else None
        lead_demand = average_daily * lead
        safety_stock = average_daily * safety_days
        reorder_qty = max(0.0, lead_demand + safety_stock - current_stock)
        if pack_size and pack_size > 0:
            reorder_qty = float(np.ceil(reorder_qty / pack_size) * pack_size)
        else:
            reorder_qty = float(np.ceil(reorder_qty))
        if average_daily <= 0:
            stockout_score = 0 if current_stock > 0 else 100
            overstock_score = 100 if current_stock > 0 else 0
        else:
            stockout_score = _risk_score(_logistic((lead + safety_days - cover) / 2.0))
            overstock_score = _risk_score(_logistic((cover - 30.0) / 5.0))
        revenue = units * price if price > 0 else None
        profit = units * (price - unit_cost) if price > 0 and unit_cost > 0 else None
        return {
            "total_forecast_units": round(units, 2),
            "expected_revenue": round(revenue, 2) if revenue is not None else None,
            "expected_profit": round(profit, 2) if profit is not None else None,
            "stockout_risk": stockout_score,
            "overstock_risk": overstock_score,
            "days_of_cover": round(cover, 2) if cover is not None else None,
            "reorder_qty": round(reorder_qty, 2),
        }

    baseline_price = current_price
    scenario_price = current_price * (1 + body.price_change_pct / 100) if current_price > 0 else 0
    # Demand change is an explicit user-entered scenario assumption. Price changes
    # do not alter demand because a validated elasticity model is not available.
    scenario_units = baseline_units * (1 + body.demand_change_pct / 100)
    baseline = metrics(baseline_units, baseline_price, base_lead)
    scenario = metrics(scenario_units, scenario_price, scenario_lead)

    return {
        "store_nbr": body.store_nbr,
        "family": body.family,
        "horizon_days": body.horizon_days,
        "inputs": {
            "store_nbr": body.store_nbr,
            "family": body.family,
            "horizon_days": body.horizon_days,
            "price_change_pct": body.price_change_pct,
            "demand_change_pct": body.demand_change_pct,
            "supplier_delay_days": body.supplier_delay_days,
        },
        "baseline": baseline,
        "scenario": scenario,
        "is_assumed": bool(body.demand_change_pct or body.supplier_delay_days or not (item and item.lead_time_days)),
        "inventory_available": stock_known,
        "stock_note": None if stock_known else (
            "No current stock record exists for this product at this store, so stock cover, risk and reorder "
            "quantity cannot be calculated. Upload a stock file or add the item in Inventory to see them."
        ),
        "assumptions": {
            "demand_change_pct": body.demand_change_pct,
            "supplier_delay_days": body.supplier_delay_days,
            "lead_time_days": base_lead,
            "lead_time_is_default": not bool(item and item.lead_time_days),
            "price_elasticity_applied": False
        },
        "warning": (
            "Demand change is the scenario percentage you entered. Price changes do not automatically change forecast demand because OptiStock does not yet have a validated price-elasticity model. Revenue and profit are unavailable when selling price or unit cost is missing."
        )
    }


# ============================================================
# BUSINESS ASSUMPTIONS
# ============================================================

class AssumptionsBody(BaseModel):
    safety_stock_days: float = Field(ge=0, le=365)
    default_lead_time_days: int = Field(ge=1, le=365)
    target_margin_pct: float = Field(gt=0, lt=90)
    maximum_price_change_pct: float = Field(gt=0, le=50)
    forecast_horizon_days: int = Field(ge=1, le=28)
    currency_code: str = Field(default="INR", min_length=3, max_length=3)
    currency_symbol: str = Field(default="₹", min_length=1, max_length=8)


@router.get("/assumptions")
def read_assumptions(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    settings = get_assumptions(db, user.business_id)
    return assumptions_response(settings)


@router.put("/assumptions")
def update_assumptions(
    body: AssumptionsBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_writer(user, "edit business assumptions")
    settings = get_assumptions(db, user.business_id)

    for field, value in body.model_dump().items():
        setattr(settings, field, value)

    settings.updated_at = datetime.utcnow()
    db.commit()

    return {
        "status": "updated",
        "assumptions": assumptions_response(settings)
    }


# ============================================================
# EXPLANATIONS
# ============================================================

@router.get("/explain")
def explain_recommendation(
    store_nbr: int,
    family: str,
    date: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    """Explain one forecast point with the actual trained model.

    * top_factors: local occlusion attribution — each input is replaced by its
      typical training value and the model is re-run; the change in the
      forecast is that input's contribution to this prediction.
    * global_importance: held-out permutation importance from the evaluation.
    Neither is presented as proof of causation.
    """
    from api.forecast_service import (
        ForecastUnavailable, explain_point, forecast_frame, get_forecast_run,
        evaluation_frame, metrics_for, confidence_from_wape,
    )
    try:
        target_date = pd.to_datetime(date, errors="raise").normalize()
    except Exception:
        fail(422, "A valid date in YYYY-MM-DD format is required.")

    upload, data = get_ready_data(db, user)
    if upload is None:
        fail(422, "Explanations need validated sales history and a trained forecast.")
    try:
        run = get_forecast_run(db, upload)
    except ForecastUnavailable as error:
        fail(422, str(error))
    selected = forecast_frame(run, None, store_nbr, family)
    selected = selected[selected["date"].dt.normalize() == target_date]
    if selected.empty:
        fail(404, "No forecast point exists for this store, product and date.")

    row = selected.iloc[0]
    predicted = float(row["predicted_sales"])
    factors = explain_point(run, user.business_id, store_nbr, family, target_date)
    if not factors:
        # The model file can be missing on hosts with ephemeral disks; rebuild once.
        try:
            run = get_forecast_run(db, upload, force=True)
            factors = explain_point(run, user.business_id, store_nbr, family, target_date)
        except ForecastUnavailable:
            factors = []
    labels = {
        "lag_21": "Sales 3 weeks earlier", "lag_28": "Sales 4 weeks earlier",
        "roll_mean_28": "Average daily sales (28 days, 16+ days ago)",
        "roll_mean_7": "Average daily sales (7 days, 16+ days ago)",
        "dow_mean_4w": "Same weekday average (weeks 3-6 before)", "lag_364": "Same weekday last year",
        "weekday": "Day of week", "month": "Month", "day_of_month": "Day of month",
        "store_code": "Store", "family_code": "Product", "onpromotion": "Promotion",
        "current_price": "Selling price", "price_ratio": "Price vs usual price",
        "unit_cost": "Unit cost", "pack_size": "Pack size", "product_category_code": "Product category",
        "is_national_holiday": "National holiday",
        "horizon": "Days ahead", "rm7_o": "Last 7 days average", "rm28_o": "Last 28 days average",
        "rm91_o": "Last 91 days average", "nz28_o": "Share of days with a sale",
        "lag_dow_o": "Same weekday, latest week", "dow4_o": "Same weekday, last 4 weeks",
        "product_rm28_o": "Product level across stores", "store_rm28_o": "Store level",
        "expanding_mean": "Long-run average", "roll_mean_56": "56-day average (16+ days ago)",
        "roll_mean_91": "91-day average (16+ days ago)", "nonzero_rate_28": "Sale frequency (16+ days ago)",
        "product_level_28": "Product level (16+ days ago)", "store_level_28": "Store level (16+ days ago)",
        "category_level_28": "Category level (16+ days ago)",
    }
    for factor in factors:
        factor["label"] = labels.get(factor["feature"], factor["feature"])
    importance = [
        {**item, "label": labels.get(item["feature"], item["feature"])}
        for item in (run.get("feature_importance") or [])[:8]
    ]

    history = data[
        (pd.to_numeric(data["store_nbr"], errors="coerce") == store_nbr)
        & (data["family"].astype(str) == family)
    ].copy()
    history["date"] = pd.to_datetime(history["date"], errors="coerce")
    history["sales"] = pd.to_numeric(history["sales"], errors="coerce")
    recent_average = None
    if not history.empty:
        last = pd.to_datetime(data["date"], errors="coerce").max()
        window = history[history["date"] > last - pd.Timedelta(days=28)]
        recent_average = float(window["sales"].sum()) / 28.0

    series_metrics = metrics_for(evaluation_frame(run, store_nbr, family))
    unit = run.get("sales_measure") or "units"
    store_text = f"store {store_nbr}"
    if "store_label" in history.columns and history["store_label"].notna().any():
        store_text = str(history["store_label"].dropna().iloc[0])
    parts = [
        f"OptiStock's HistGradientBoostingRegressor forecasts {predicted:.2f} {unit} of {family} "
        f"at {store_text} on {target_date.date()} (band {float(row['lower_bound']):.2f}–{float(row['upper_bound']):.2f})."
    ]
    if recent_average is not None:
        parts.append(f"Over the last 28 days of uploaded history this product averaged {recent_average:.2f} per day (zero days included).")
    if factors:
        top = factors[0]
        parts.append(
            f"For this prediction the strongest input was '{top['label']}' (value {top['value']}), which "
            f"{'raised' if top['contribution'] > 0 else 'lowered'} the forecast by about {abs(top['contribution']):.2f} "
            "compared with its typical value."
        )
    if series_metrics.get("wape") is not None:
        parts.append(f"On the 16-day hold-out test this series had a WAPE of {series_metrics['wape']:.1f}%.")
    return {
        "store_nbr": store_nbr,
        "family": family,
        "date": target_date.strftime("%Y-%m-%d"),
        "predicted_sales": round(predicted, 2),
        "lower_bound": round(float(row["lower_bound"]), 2),
        "upper_bound": round(float(row["upper_bound"]), 2),
        "baseline_sales": round(float(row["baseline_sales"]), 2),
        "explanation_text": " ".join(parts),
        "top_factors": factors,
        "global_importance": importance,
        "series_metrics": series_metrics,
        "confidence_level": confidence_from_wape(series_metrics.get("wape")),
        "feature_attribution_available": bool(factors),
        "method": "local_occlusion_with_trained_model",
    }


# ============================================================
# USER MANAGEMENT
# ============================================================

def _user_row(item):
    return {
        "id": item.id,
        "user_id": item.id,
        "full_name": item.full_name,
        "email": item.email,
        "role": normalize_role(item.role),
        "is_active": bool(item.is_active if item.is_active is not None else 1),
        "last_login_at": item.last_login_at.isoformat() if item.last_login_at else None,
        "created_at": item.created_at.isoformat() if item.created_at else None,
    }


@router.get("/users")
def get_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    sort_by: Optional[str] = None,
    sort_dir: str = "asc",
    search: Optional[str] = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_roles(user, "owner", action="manage users")
    users = db.query(User).filter(
        User.business_id == user.business_id
    ).order_by(User.created_at).all()

    invitations = db.query(UserInvitation).filter(
        UserInvitation.business_id == user.business_id,
        UserInvitation.status == "pending"
    ).all()

    rows = [_user_row(item) for item in users]
    return {
        **paginate_rows(rows, {"page": page, "page_size": page_size, "sort_by": sort_by or "full_name", "sort_dir": sort_dir, "search": search}),
        # Backwards-compatible keys.
        "users": rows,
        "pending_invitations": [
            {
                "id": item.id,
                "email": item.email,
                "role": normalize_role(item.role),
                "status": item.status,
                "invitation_token": item.invitation_token,
                "created_at": item.created_at.isoformat()
            }
            for item in invitations
        ]
    }


class InviteBody(BaseModel):
    email: str
    role: str = "viewer"


@router.post("/users/invite")
def invite_user(
    body: InviteBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_owner(user)

    email = body.email.strip().lower()
    role = normalize_role(body.role)

    if "@" not in email or len(email) > 254:
        fail(422, "Enter a valid email address.")

    if role not in ("viewer", "manager"):
        fail(422, "Role must be manager or viewer.")

    existing_user = db.query(User).filter(
        User.email == email
    ).first()

    if existing_user:
        fail(409, "This email already belongs to a registered user.")

    existing_invite = db.query(UserInvitation).filter(
        UserInvitation.business_id == user.business_id,
        UserInvitation.email == email,
        UserInvitation.status == "pending"
    ).first()

    if existing_invite:
        fail(409, "A pending invitation already exists.")

    token = uuid.uuid4().hex + uuid.uuid4().hex

    invitation = UserInvitation(
        id=str(uuid.uuid4()),
        business_id=user.business_id,
        email=email,
        role=role,
        invitation_token=token
    )

    db.add(invitation)
    db.commit()

    return {
        "status": "invitation_created",
        "invitation_id": invitation.id,
        "email": email,
        "role": role,
        "invitation_token": token,
        "accept_path": f"/accept-invite?token={token}",
        "message": (
            "Invitation created. OptiStock does not send email itself: share the "
            "invitation link with this person so they can set their password."
        )
    }


@router.get("/auth/invitation/{token}")
def read_invitation(token: str, db: Session = Depends(get_db)):
    invitation = db.query(UserInvitation).filter(
        UserInvitation.invitation_token == token,
        UserInvitation.status == "pending",
    ).first()
    if not invitation:
        fail(404, "This invitation is invalid, already used or withdrawn.")
    business = db.query(Business).filter(Business.id == invitation.business_id).first()
    return {
        "email": invitation.email,
        "role": normalize_role(invitation.role),
        "retailer_name": business.name if business else None,
    }


class AcceptInviteBody(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    full_name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=8, max_length=128)


@router.post("/auth/accept-invite")
def accept_invitation(body: AcceptInviteBody, db: Session = Depends(get_db)):
    invitation = db.query(UserInvitation).filter(
        UserInvitation.invitation_token == body.token,
        UserInvitation.status == "pending",
    ).first()
    if not invitation:
        fail(404, "This invitation is invalid, already used or withdrawn.")
    if db.query(User).filter(User.email == invitation.email).first():
        fail(409, "This email already belongs to a registered user.")
    business = db.query(Business).filter(Business.id == invitation.business_id).first()
    if not business:
        fail(404, "The inviting business no longer exists.")
    new_user = User(
        id=str(uuid.uuid4()),
        business_id=invitation.business_id,
        full_name=body.full_name.strip(),
        email=invitation.email,
        password_hash=password_hash.hash(body.password),
        role=normalize_role(invitation.role),
        is_active=1,
        last_login_at=datetime.utcnow(),
    )
    invitation.status = "accepted"
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return session_response(new_user, business)


class UserUpdateBody(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None


@router.patch("/users/{user_id}")
def update_user(
    user_id: str,
    body: UserUpdateBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_owner(user)

    target = db.query(User).filter(
        User.id == user_id,
        User.business_id == user.business_id
    ).first()

    if not target:
        fail(404, "User not found.")

    if normalize_role(target.role) == "owner":
        fail(403, "The owner account cannot be changed here.")

    if target.id == user.id:
        fail(403, "You cannot change your own account here.")

    if body.role is None and body.is_active is None:
        fail(422, "Provide a role or an active status to change.")

    if body.role is not None:
        role = normalize_role(body.role)
        if role not in ("viewer", "manager"):
            fail(422, "Role must be manager or viewer.")
        target.role = role

    if body.is_active is not None:
        target.is_active = 1 if body.is_active else 0

    db.commit()
    return _user_row(target)


# ============================================================
# BUSINESS CALENDAR
# ============================================================

@router.get("/calendar")
def business_calendar(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    _, data = get_ready_data(db, user)

    data["date"] = pd.to_datetime(data["date"])

    if start_date:
        start = pd.to_datetime(start_date, errors="coerce")
        if pd.isna(start):
            fail(422, "Invalid start_date.")
        data = data[data["date"] >= start]

    if end_date:
        end = pd.to_datetime(end_date, errors="coerce")
        if pd.isna(end):
            fail(422, "Invalid end_date.")
        data = data[data["date"] <= end]

    daily = (
        data.groupby("date")["sales"]
        .sum()
        .reset_index()
        .sort_values("date")
    )

    return {
        "days": [
            {
                "date": row.date.strftime("%Y-%m-%d"),
                "total_sales": round(float(row.sales), 2)
            }
            for row in daily.itertuples()
        ]
    }
