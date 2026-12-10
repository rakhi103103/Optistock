
import uuid
from datetime import datetime, timedelta
from typing import Optional

import numpy as np
import pandas as pd

from fastapi import APIRouter, Depends, Query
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
)
from src.forecasting.business import forecast_business


router = APIRouter(prefix="/api")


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
    is_read = Column(Integer, default=0)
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
    created_at = Column(DateTime, default=datetime.utcnow)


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
    updated_at = Column(DateTime, default=datetime.utcnow)


class UserInvitation(Base):
    __tablename__ = "user_invitations"

    id = Column(String, primary_key=True)
    business_id = Column(String, ForeignKey("businesses.id"), index=True)
    email = Column(String(254), nullable=False)
    role = Column(String(20), default="staff")
    invitation_token = Column(String, unique=True, nullable=False)
    status = Column(String(20), default="pending")
    created_at = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)



# ============================================================
# COMMON HELPERS
# ============================================================

def fail(status, message):
    from fastapi import HTTPException
    raise HTTPException(status_code=status, detail=message)


def get_ready_data(db, user):
    upload = ready_upload(db, user)

    if not upload:
        fail(404, "Upload and validate your business sales data first.")

    data = read_business_data(upload)

    return upload, data


def get_assumptions(db, business_id):
    settings = db.query(BusinessAssumption).filter(
        BusinessAssumption.business_id == business_id
    ).first()

    if not settings:
        settings = BusinessAssumption(
            id=str(uuid.uuid4()),
            business_id=business_id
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
        "updated_at": item.updated_at.isoformat()
    }


def build_forecast(data, horizon):
    try:
        result = forecast_business(data, horizon)
    except ValueError as error:
        fail(422, str(error))
    except Exception as error:
        print("Business forecast error:", repr(error))
        fail(500, "Could not calculate the business forecast.")

    return pd.DataFrame(result["forecast"])


def get_forecast_for_inventory(data, horizon):
    forecast = build_forecast(data, horizon)

    if forecast.empty:
        fail(422, "The ML model returned no forecast records.")

    forecast["date"] = pd.to_datetime(forecast["date"])

    return forecast


def inventory_risk(item, forecast, safety_days, lead_time):
    selected = forecast[
        (forecast["store_nbr"] == item.store_nbr)
        & (forecast["family"] == item.family)
    ].sort_values("date")

    if selected.empty:
        return None

    available_days = len(selected)
    average_daily_demand = float(
        selected["predicted_sales"].mean()
    )

    covered_days = min(lead_time, available_days)

    expected_demand = float(
        selected.head(covered_days)["predicted_sales"].sum()
    )

    safety_stock = average_daily_demand * safety_days

    days_remaining = (
        float(item.current_stock) / average_daily_demand
        if average_daily_demand > 0
        else None
    )

    sufficient = available_days >= lead_time

    reorder_quantity = (
        max(0, expected_demand + safety_stock - item.current_stock)
        if sufficient
        else None
    )

    if days_remaining is None:
        risk = "low"
    elif days_remaining <= lead_time:
        risk = "high"
    elif days_remaining <= lead_time + safety_days:
        risk = "medium"
    else:
        risk = "low"

    return {
        "inventory_id": item.id,
        "store_nbr": item.store_nbr,
        "family": item.family,
        "current_stock": round(float(item.current_stock), 2),
        "average_daily_demand": round(average_daily_demand, 2),
        "expected_demand": round(expected_demand, 2),
        "safety_stock": round(safety_stock, 2),
        "days_of_stock_remaining": (
            round(days_remaining, 2)
            if days_remaining is not None else None
        ),
        "reorder_quantity": (
            round(reorder_quantity, 2)
            if reorder_quantity is not None else None
        ),
        "inventory_risk": risk,
        "forecast_horizon_insufficient": not sufficient
    }


def create_alert(db, business_id, key, alert_type, severity, title, message):
    existing = db.query(Alert).filter(
        Alert.business_id == business_id,
        Alert.alert_key == key
    ).first()

    if existing:
        existing.severity = severity
        existing.title = title
        existing.message = message
        return existing

    alert = Alert(
        id=str(uuid.uuid4()),
        business_id=business_id,
        alert_key=key,
        alert_type=alert_type,
        severity=severity,
        title=title,
        message=message
    )

    db.add(alert)
    return alert


def require_owner(user):
    if user.role != "owner":
        fail(403, "Only the business owner can perform this action.")


# ============================================================
# INVENTORY RISK
# ============================================================

@router.get("/inventory/risk")
def get_inventory_risk(
    horizon: int = Query(16, ge=1, le=16),
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    _, data = get_ready_data(db, user)

    settings = get_assumptions(db, user.business_id)
    forecast = get_forecast_for_inventory(data, horizon)

    items = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).all()

    results = []

    for item in items:
        result = inventory_risk(
            item,
            forecast,
            settings.safety_stock_days,
            settings.default_lead_time_days
        )

        if result:
            results.append(result)

            if result["inventory_risk"] in ("high", "medium"):
                create_alert(
                    db,
                    user.business_id,
                    f"inventory:{item.id}",
                    "inventory_risk",
                    result["inventory_risk"],
                    f"{result['inventory_risk'].title()} stock risk",
                    (
                        f"{item.family} at store {item.store_nbr} "
                        f"has approximately "
                        f"{result['days_of_stock_remaining']} days of stock remaining."
                    )
                )

    db.commit()

    return {
        "business_id": user.business_id,
        "items_analyzed": len(results),
        "results": results
    }


# ============================================================
# REORDER RECOMMENDATIONS
# ============================================================

@router.get("/reorder/recommendations")
def get_reorder_recommendations(
    horizon: int = Query(16, ge=1, le=16),
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    _, data = get_ready_data(db, user)

    settings = get_assumptions(db, user.business_id)
    forecast = get_forecast_for_inventory(data, horizon)

    items = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).all()

    results = []

    for item in items:
        result = inventory_risk(
            item,
            forecast,
            settings.safety_stock_days,
            settings.default_lead_time_days
        )

        if not result or result["reorder_quantity"] is None:
            continue

        if result["reorder_quantity"] <= 0:
            continue

        existing = db.query(ReorderRecommendation).filter(
            ReorderRecommendation.business_id == user.business_id,
            ReorderRecommendation.inventory_id == item.id,
            ReorderRecommendation.status == "pending"
        ).first()

        if existing:
            existing.current_stock = result["current_stock"]
            existing.expected_demand = result["expected_demand"]
            existing.safety_stock = result["safety_stock"]
            existing.reorder_quantity = result["reorder_quantity"]
            recommendation = existing
        else:
            recommendation = ReorderRecommendation(
                id=str(uuid.uuid4()),
                business_id=user.business_id,
                inventory_id=item.id,
                store_nbr=item.store_nbr,
                family=item.family,
                current_stock=result["current_stock"],
                expected_demand=result["expected_demand"],
                safety_stock=result["safety_stock"],
                reorder_quantity=result["reorder_quantity"]
            )
            db.add(recommendation)

        results.append({
            "recommendation_id": recommendation.id,
            "inventory_id": item.id,
            "store_nbr": item.store_nbr,
            "family": item.family,
            "current_stock": result["current_stock"],
            "expected_demand": result["expected_demand"],
            "safety_stock": result["safety_stock"],
            "reorder_quantity": result["reorder_quantity"],
            "status": recommendation.status
        })

    db.commit()

    return {
        "recommendations": results,
        "count": len(results)
    }


class DecisionBody(BaseModel):
    decision: str
    note: str = ""


@router.post("/reorder/{recommendation_id}/decision")
def decide_reorder(
    recommendation_id: str,
    body: DecisionBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    decision = body.decision.strip().lower()

    if decision not in ("approved", "rejected", "ordered"):
        fail(422, "Decision must be approved, rejected or ordered.")

    recommendation = db.query(ReorderRecommendation).filter(
        ReorderRecommendation.id == recommendation_id,
        ReorderRecommendation.business_id == user.business_id
    ).first()

    if not recommendation:
        fail(404, "Reorder recommendation not found.")

    recommendation.status = decision
    recommendation.decision_note = body.note
    db.commit()

    return {
        "status": "updated",
        "recommendation_id": recommendation.id,
        "decision": decision
    }


# ============================================================
# DEAD STOCK
# ============================================================

@router.get("/dead-stock")
def get_dead_stock(
    zero_sales_days: int = Query(10, ge=1, le=365),
    lookback_days: int = Query(30, ge=1, le=365),
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    _, data = get_ready_data(db, user)

    data["date"] = pd.to_datetime(data["date"])
    cutoff = data["date"].max() - pd.Timedelta(days=lookback_days - 1)

    recent = data[data["date"] >= cutoff]

    results = []

    inventory = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).all()

    for item in inventory:
        group = recent[
            (recent["store_nbr"] == item.store_nbr)
            & (recent["family"] == item.family)
        ]

        if group.empty:
            continue

        daily = group.groupby("date")["sales"].sum()
        zero_days = int((daily == 0).sum())

        if zero_days >= zero_sales_days and item.current_stock > 0:
            results.append({
                "inventory_id": item.id,
                "store_nbr": item.store_nbr,
                "family": item.family,
                "current_stock": item.current_stock,
                "zero_sales_days": zero_days,
                "average_daily_sales": round(float(daily.mean()), 2),
                "status": "possible_dead_stock"
            })

    return {
        "lookback_period_days": lookback_days,
        "zero_sales_threshold": zero_sales_days,
        "possible_dead_stock_items": len(results),
        "results": results,
        "warning": (
            "This is a sales-based indicator. It does not prove that "
            "the product is unsellable or obsolete."
        )
    }


# ============================================================
# DYNAMIC PRICING RECOMMENDATIONS
# ============================================================

@router.get("/pricing/recommendations")
def get_pricing_recommendations(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    settings = get_assumptions(db, user.business_id)

    items = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).all()

    results = []

    for item in items:
        cost = float(item.unit_cost or 0)
        current_price = float(item.selling_price or 0)

        # A recommendation cannot be calculated without both values.
        if cost <= 0 or current_price <= 0:
            continue

        if cost >= current_price:
            continue

        current_margin = (
            (current_price - cost) / current_price
        ) * 100

        target_margin = settings.target_margin_pct

        if target_margin >= 100:
            continue

        target_price = cost / (1 - target_margin / 100)

        maximum_change = settings.maximum_price_change_pct / 100

        minimum_price = current_price * (1 - maximum_change)
        maximum_price = current_price * (1 + maximum_change)

        recommended_price = min(
            max(target_price, minimum_price),
            maximum_price
        )

        recommended_margin = (
            (recommended_price - cost) / recommended_price
        ) * 100

        reason = (
            "Price calculated from unit cost and target margin. "
            "Demand elasticity has not been estimated."
        )

        existing = db.query(PricingRecommendation).filter(
            PricingRecommendation.business_id == user.business_id,
            PricingRecommendation.inventory_id == item.id,
            PricingRecommendation.status == "pending"
        ).first()

        if existing:
            existing.current_price = current_price
            existing.unit_cost = cost
            existing.recommended_price = round(recommended_price, 2)
            existing.current_margin_pct = round(current_margin, 2)
            existing.recommended_margin_pct = round(recommended_margin, 2)
            existing.reason = reason
            recommendation = existing
        else:
            recommendation = PricingRecommendation(
                id=str(uuid.uuid4()),
                business_id=user.business_id,
                inventory_id=item.id,
                store_nbr=item.store_nbr,
                family=item.family,
                current_price=current_price,
                unit_cost=cost,
                recommended_price=round(recommended_price, 2),
                current_margin_pct=round(current_margin, 2),
                recommended_margin_pct=round(recommended_margin, 2),
                reason=reason
            )
            db.add(recommendation)

        results.append({
            "recommendation_id": recommendation.id,
            "inventory_id": item.id,
            "store_nbr": item.store_nbr,
            "family": item.family,
            "current_price": current_price,
            "unit_cost": cost,
            "recommended_price": round(recommended_price, 2),
            "current_margin_pct": round(current_margin, 2),
            "recommended_margin_pct": round(recommended_margin, 2),
            "reason": reason,
            "status": recommendation.status
        })

    db.commit()

    return {
        "recommendations": results,
        "count": len(results),
        "method": "cost_and_target_margin",
        "limitation": (
            "These are margin-based recommendations, not "
            "elasticity-trained demand-optimised prices."
        )
    }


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

    recommendation = db.query(PricingRecommendation).filter(
        PricingRecommendation.id == recommendation_id,
        PricingRecommendation.business_id == user.business_id
    ).first()

    if not recommendation:
        fail(404, "Pricing recommendation not found.")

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
        "status": "updated",
        "recommendation_id": recommendation.id,
        "decision": decision
    }


# ============================================================
# ALERTS
# ============================================================

@router.get("/alerts")
def get_alerts(
    unread_only: bool = False,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    query = db.query(Alert).filter(
        Alert.business_id == user.business_id
    )

    if unread_only:
        query = query.filter(Alert.is_read == 0)

    alerts = query.order_by(Alert.created_at.desc()).all()

    return [
        {
            "id": item.id,
            "type": item.alert_type,
            "severity": item.severity,
            "title": item.title,
            "message": item.message,
            "is_read": bool(item.is_read),
            "created_at": item.created_at.isoformat()
        }
        for item in alerts
    ]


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
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    records = db.query(Supplier).filter(
        Supplier.business_id == user.business_id
    ).order_by(Supplier.name).all()

    # Also show supplier names detected in the latest upload.
    upload = ready_upload(db, user)
    detected_names = []

    if upload:
        data = read_business_data(upload)

        if "supplier_name" in data.columns:
            detected_names = (
                data["supplier_name"]
                .dropna()
                .astype(str)
                .str.strip()
                .unique()
                .tolist()
            )

    saved_names = {item.name.lower() for item in records}

    result = [
        {
            "id": item.id,
            "name": item.name,
            "contact": item.contact,
            "email": item.email,
            "phone": item.phone,
            "source": "saved"
        }
        for item in records
    ]

    for name in detected_names:
        if name and name.lower() not in saved_names:
            result.append({
                "id": None,
                "name": name,
                "contact": None,
                "email": None,
                "phone": None,
                "source": "uploaded_data"
            })

    return result


# ============================================================
# WHAT-IF SIMULATION
# ============================================================

class WhatIfBody(BaseModel):
    store_nbr: int
    family: str
    stock_change_pct: float = Field(default=0, ge=-100, le=500)
    price_change_pct: float = Field(default=0, ge=-90, le=500)


@router.post("/what-if")
def run_what_if(
    body: WhatIfBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    _, data = get_ready_data(db, user)

    item = db.query(Inventory).filter(
        Inventory.business_id == user.business_id,
        Inventory.store_nbr == body.store_nbr,
        Inventory.family == body.family
    ).first()

    if not item:
        fail(404, "Inventory item not found.")

    forecast = get_forecast_for_inventory(data, 7)

    selected = forecast[
        (forecast["store_nbr"] == body.store_nbr)
        & (forecast["family"] == body.family)
    ]

    if selected.empty:
        fail(404, "No forecast exists for this product.")

    demand = float(selected["predicted_sales"].sum())

    simulated_stock = item.current_stock * (
        1 + body.stock_change_pct / 100
    )

    simulated_price = item.selling_price * (
        1 + body.price_change_pct / 100
    )

    # Do not invent a demand elasticity model.
    # Price changes are displayed as scenarios only.
    estimated_remaining_stock = simulated_stock - demand

    return {
        "store_nbr": body.store_nbr,
        "family": body.family,
        "forecast_demand": round(demand, 2),
        "original_stock": item.current_stock,
        "simulated_stock": round(simulated_stock, 2),
        "original_price": item.selling_price,
        "simulated_price": round(simulated_price, 2),
        "estimated_remaining_stock": round(
            estimated_remaining_stock, 2
        ),
        "price_demand_effect": None,
        "warning": (
            "The price scenario does not predict a demand change. "
            "A validated price-elasticity model is not yet available."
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
    forecast_horizon_days: int = Field(ge=1, le=16)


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
    recommendation_id: str,
    recommendation_type: str = Query(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    kind = recommendation_type.strip().lower()

    if kind == "reorder":
        item = db.query(ReorderRecommendation).filter(
            ReorderRecommendation.id == recommendation_id,
            ReorderRecommendation.business_id == user.business_id
        ).first()

        if not item:
            fail(404, "Reorder recommendation not found.")

        return {
            "type": "reorder",
            "family": item.family,
            "explanation": (
                f"The system calculated expected demand of "
                f"{item.expected_demand} units during the lead-time "
                f"period and added {item.safety_stock} units of safety "
                f"stock. Current stock is {item.current_stock}. "
                f"The resulting reorder quantity is "
                f"{item.reorder_quantity}."
            ),
            "inputs": {
                "current_stock": item.current_stock,
                "expected_demand": item.expected_demand,
                "safety_stock": item.safety_stock
            }
        }

    if kind == "pricing":
        item = db.query(PricingRecommendation).filter(
            PricingRecommendation.id == recommendation_id,
            PricingRecommendation.business_id == user.business_id
        ).first()

        if not item:
            fail(404, "Pricing recommendation not found.")

        return {
            "type": "pricing",
            "family": item.family,
            "explanation": item.reason,
            "inputs": {
                "unit_cost": item.unit_cost,
                "current_price": item.current_price,
                "recommended_price": item.recommended_price,
                "current_margin_pct": item.current_margin_pct,
                "recommended_margin_pct": item.recommended_margin_pct
            }
        }

    fail(422, "Recommendation type must be reorder or pricing.")


# ============================================================
# USER MANAGEMENT
# ============================================================

@router.get("/users")
def get_users(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    users = db.query(User).filter(
        User.business_id == user.business_id
    ).order_by(User.created_at).all()

    invitations = db.query(UserInvitation).filter(
        UserInvitation.business_id == user.business_id,
        UserInvitation.status == "pending"
    ).all()

    return {
        "users": [
            {
                "id": item.id,
                "full_name": item.full_name,
                "email": item.email,
                "role": item.role,
                "created_at": item.created_at.isoformat()
            }
            for item in users
        ],
        "pending_invitations": [
            {
                "id": item.id,
                "email": item.email,
                "role": item.role,
                "status": item.status,
                "created_at": item.created_at.isoformat()
            }
            for item in invitations
        ]
    }


class InviteBody(BaseModel):
    email: str
    role: str = "staff"


@router.post("/users/invite")
def invite_user(
    body: InviteBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_owner(user)

    email = body.email.strip().lower()
    role = body.role.strip().lower()

    if "@" not in email or len(email) > 254:
        fail(422, "Enter a valid email address.")

    if role not in ("staff", "manager"):
        fail(422, "Role must be staff or manager.")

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

    token = str(uuid.uuid4())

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
        "message": (
            "Invitation record created. Email delivery and invitation "
            "acceptance are not implemented yet."
        )
    }


class UserUpdateBody(BaseModel):
    role: str


@router.patch("/users/{user_id}")
def update_user(
    user_id: str,
    body: UserUpdateBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_owner(user)

    role = body.role.strip().lower()

    if role not in ("staff", "manager"):
        fail(422, "Role must be staff or manager.")

    target = db.query(User).filter(
        User.id == user_id,
        User.business_id == user.business_id
    ).first()

    if not target:
        fail(404, "User not found.")

    if target.role == "owner":
        fail(403, "The owner role cannot be changed.")

    if target.id == user.id:
        fail(403, "You cannot change your own role.")

    target.role = role
    db.commit()

    return {
        "status": "updated",
        "user_id": target.id,
        "role": target.role
    }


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
