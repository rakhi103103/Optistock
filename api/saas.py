import json
import io
import os
import sys
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone

import jwt
import numpy as np
import pandas as pd
from src.forecasting.business import forecast_business

from fastapi import (
    APIRouter, BackgroundTasks, Depends, File, Form,
    HTTPException, UploadFile
)
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from pwdlib import PasswordHash
from sqlalchemy import (
    Column, DateTime, ForeignKey, Integer,
    String, Text, Float, create_engine
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session


# --------------------------------------------------
# CONFIGURATION (environment-driven, see api/config.py)
# --------------------------------------------------

from api import config as settings
from sqlalchemy import inspect as sa_inspect, Boolean

BASE_DIR = settings.BASE_DIR
DATA_DIR = settings.DATA_DIR
UPLOAD_DIR = settings.UPLOAD_DIR
DATABASE_URL = settings.DATABASE_URL
SECRET_KEY = settings.SECRET_KEY
ALGORITHM = "HS256"
TOKEN_MINUTES = settings.TOKEN_MINUTES

engine = create_engine(
    DATABASE_URL,
    # SQLite: wait up to 30 s for a lock instead of failing with
    # "database is locked" when several requests write at once (slow hosts).
    connect_args={"check_same_thread": False, "timeout": 30} if settings.IS_SQLITE else {},
    pool_pre_ping=True,
)

if settings.IS_SQLITE:
    from sqlalchemy import event as _sa_event

    @_sa_event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        try:
            # WAL lets readers continue while one request writes.
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False
)

Base = declarative_base()
router = APIRouter(prefix="/api")

password_hash = PasswordHash.recommended()
security = HTTPBearer(auto_error=False)

VALID_ROLES = ("owner", "manager", "viewer")


def normalize_role(role):
    """Map legacy role names onto the roles the frontend understands."""
    value = str(role or "").strip().lower()
    return "viewer" if value in {"staff", "viewer", "read_only", "readonly"} else value


def ensure_columns(table_name, columns):
    """Additive, dialect-agnostic migration: add missing columns only.

    Existing rows and tables are never dropped or rewritten, so an existing
    SQLite or PostgreSQL database upgrades in place on startup.
    """
    inspector = sa_inspect(engine)
    if table_name not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns(table_name)}
    with engine.begin() as connection:
        for name, ddl in columns.items():
            if name not in existing:
                connection.exec_driver_sql(f"ALTER TABLE {table_name} ADD COLUMN {name} {ddl}")


# --------------------------------------------------
# DATABASE TABLES
# --------------------------------------------------

class Business(Base):
    __tablename__ = "businesses"

    id = Column(String, primary_key=True)
    name = Column(String(100), nullable=False)
    country_code = Column(String(2), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True)
    business_id = Column(
        String, ForeignKey("businesses.id"), nullable=False
    )
    full_name = Column(String(80), nullable=False)
    email = Column(String(254), unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    role = Column(String(20), default="owner")
    is_active = Column(Integer, nullable=False, default=1)
    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class DatasetBatch(Base):
    __tablename__ = "dataset_batches"

    id = Column(String, primary_key=True)
    business_id = Column(
        String, ForeignKey("businesses.id"), nullable=False, index=True
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    country_code = Column(String(2), nullable=False)
    city = Column(String(100), nullable=True)
    status = Column(String(20), default="uploaded")
    created_at = Column(DateTime, default=datetime.utcnow)

class Upload(Base):
    __tablename__ = "uploads"

    id = Column(String, primary_key=True)
    business_id = Column(
        String, ForeignKey("businesses.id"), nullable=False, index=True
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    file_name = Column(String, nullable=False)
    country_code = Column(String(2), nullable=False)
    city = Column(String(100), nullable=False)
    original_path = Column(Text, nullable=False)
    mapped_path = Column(Text, nullable=True)
    status = Column(String(20), default="uploaded")
    rows_accepted = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    dataset_id = Column(String, nullable=True, index=True)
    file_role = Column(String(30), default="unknown")
    detected_columns = Column(Text, nullable=True)


class Inventory(Base):
    __tablename__ = "inventory"

    id = Column(String, primary_key=True)
    business_id = Column(
        String, ForeignKey("businesses.id"), nullable=False, index=True
    )
    store_nbr = Column(Integer, nullable=False)
    family = Column(String(150), nullable=False)
    current_stock = Column(Float, default=0)
    unit_cost = Column(Float, nullable=True)
    selling_price = Column(Float, nullable=True)
    lead_time_days = Column(Integer, nullable=True)
    pack_size = Column(Float, nullable=True)
    minimum_order_quantity = Column(Float, nullable=True)
    supplier_name = Column(String(150), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


class StockMovement(Base):
    __tablename__ = "stock_movements"

    id = Column(String, primary_key=True)
    business_id = Column(
        String, ForeignKey("businesses.id"), nullable=False, index=True
    )
    inventory_id = Column(
        String, ForeignKey("inventory.id"), nullable=False
    )
    movement_type = Column(String(30), nullable=False)
    quantity = Column(Float, nullable=False)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)

# Safely upgrade existing databases (SQLite or PostgreSQL) without deleting data.
ensure_columns("uploads", {
    "rows_accepted": "INTEGER NOT NULL DEFAULT 0",
    "dataset_id": "VARCHAR",
    "file_role": "VARCHAR(30) NOT NULL DEFAULT 'unknown'",
    "detected_columns": "TEXT",
})
ensure_columns("inventory", {
    "lead_time_days": "INTEGER",
    "pack_size": "FLOAT",
    "minimum_order_quantity": "FLOAT",
    "supplier_name": "VARCHAR(150)",
})
ensure_columns("users", {
    "is_active": "INTEGER NOT NULL DEFAULT 1",
    "last_login_at": "TIMESTAMP",
})
# The UI's read-only role is "viewer"; older databases stored "staff".
with engine.begin() as _connection:
    _connection.exec_driver_sql("UPDATE users SET role = 'viewer' WHERE role = 'staff'")

# --------------------------------------------------
# DATABASE HELPERS
# --------------------------------------------------

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def fail(status, message):
    raise HTTPException(status_code=status, detail=message)


def get_business(db, user):
    business = db.query(Business).filter(
        Business.id == user.business_id
    ).first()

    if not business:
        fail(404, "Business not found.")

    return business


def create_token(user):
    now = datetime.now(timezone.utc)

    payload = {
        "sub": user.id,
        "business_id": user.business_id,
        "role": normalize_role(user.role),
        "iat": now,
        "exp": now + timedelta(minutes=TOKEN_MINUTES)
    }

    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def user_response(user, business):
    return {
        "id": user.id,
        "user_id": user.id,
        "business_id": user.business_id,
        "full_name": user.full_name,
        "email": user.email,
        "role": normalize_role(user.role),
        "is_active": bool(user.is_active if user.is_active is not None else 1),
        "retailer_name": business.name,
        "country_code": business.country_code
    }


def current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db)
):
    if not credentials:
        fail(401, "Please log in.")

    try:
        payload = jwt.decode(
            credentials.credentials,
            SECRET_KEY,
            algorithms=[ALGORITHM]
        )
    except jwt.InvalidTokenError:
        fail(401, "Session invalid or expired.")

    user = db.query(User).filter(
        User.id == payload.get("sub")
    ).first()

    if not user:
        fail(401, "User not found.")

    if user.is_active is not None and not int(user.is_active):
        fail(401, "This account has been deactivated. Contact your business owner.")

    # A token must belong to the business it was issued for.
    if payload.get("business_id") and payload.get("business_id") != user.business_id:
        fail(401, "Session invalid or expired.")

    user.role = normalize_role(user.role)
    return user


def require_roles(user, *roles, action="perform this action"):
    """Server-side role enforcement. The frontend only hides controls."""
    if normalize_role(user.role) not in roles:
        fail(403, f"Your role ({normalize_role(user.role)}) cannot {action}.")


def require_writer(user, action="change business data"):
    require_roles(user, "owner", "manager", action=action)





def ready_upload(db, user):
    """
    Return the latest successfully processed sales dataset
    belonging to the authenticated business.

    Never fall back to an unprocessed source CSV.
    """

    candidates = (
        db.query(Upload)
        .join(
            DatasetBatch,
            Upload.dataset_id == DatasetBatch.id
        )
        .filter(
            Upload.business_id == user.business_id,
            DatasetBatch.business_id == user.business_id,
            DatasetBatch.status == "processed",
            Upload.status == "ready",
            Upload.file_role == "sales_history",
            Upload.file_name == "Processed sales dataset"
        )
        .order_by(
            DatasetBatch.created_at.desc(),
            Upload.created_at.desc()
        )
        .limit(20)
        .all()
    )
    # A record whose file is gone (server disk reset on a host with temporary
    # storage) cannot be used; take the newest one whose file still exists.
    for upload in candidates:
        if upload.mapped_path and os.path.isfile(upload.mapped_path):
            return upload
    return None


def processed_upload_files_missing(db, user) -> bool:
    """True when the business has processed uploads but none of their files exist."""
    exists = (
        db.query(Upload.id)
        .join(DatasetBatch, Upload.dataset_id == DatasetBatch.id)
        .filter(
            Upload.business_id == user.business_id,
            DatasetBatch.status == "processed",
            Upload.status == "ready",
            Upload.file_role == "sales_history",
            Upload.file_name == "Processed sales dataset",
        )
        .first()
    )
    return exists is not None and ready_upload(db, user) is None





def read_business_data(upload):
    if not upload or not upload.mapped_path:
        fail(404, "No validated business data found.")

    if not os.path.isfile(upload.mapped_path):
        fail(409, DATA_FILES_MISSING_MESSAGE)
    try:
        return pd.read_csv(upload.mapped_path)
    except Exception as error:
        print(f"Could not read business data file {upload.mapped_path}: {error!r}", file=sys.stderr, flush=True)
        fail(500, "Could not read business data.")


DATA_FILES_MISSING_MESSAGE = (
    "Your processed data files are no longer on the server (its disk was reset by a restart or "
    "redeploy). Please upload your data again."
)


def read_supporting_files(db, sales_upload, user):
    """
    Load supporting files from the same folder upload
    as the selected sales-history dataset.
    """

    support_data = {
        "transactions": None,
        "holiday_calendar": None,
        "oil_prices": None,
        "store_info": None,
        "inventory": None,
        "pricing": None,
    }

    # A single-file upload has no dataset batch.
    if not sales_upload.dataset_id:
        return support_data

    supporting_uploads = (
        db.query(Upload)
        .filter(
            Upload.business_id == user.business_id,
            Upload.dataset_id == sales_upload.dataset_id,
            Upload.status == "ready",
            Upload.file_role.in_([
                "transactions",
                "holiday_calendar",
                "oil_prices",
                "store_info",
                "inventory",
                "pricing",
            ]),
        )
        .all()
    )

    for upload in supporting_uploads:
        try:
            path = upload.mapped_path or upload.original_path

            if not path or not os.path.exists(path):
                print(
                    f"Supporting file missing: "
                    f"{upload.file_name}"
                )
                continue

            df = read_tabular_file(path)

            support_data[upload.file_role] = df

        except Exception as error:
            print(
                f"Could not read supporting file "
                f"{upload.file_name}: {error}"
            )

    return support_data



# --------------------------------------------------
# SUPPORTED DATA FILE READER
# --------------------------------------------------

SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".xls", ".json", ".tsv"}


def read_tabular_file(path):
    extension = Path(path).suffix.lower()

    if extension == ".csv":
        df = pd.read_csv(path)

    elif extension == ".xlsx":
        df = pd.read_excel(path, engine="openpyxl")

    elif extension == ".xls":
        df = pd.read_excel(path, engine="xlrd")

    elif extension == ".json":
        df = pd.read_json(path)

    elif extension == ".tsv":
        df = pd.read_csv(path, sep="\t")

    else:
        raise ValueError(
            "Unsupported file format. Upload CSV, XLSX, XLS, JSON or TSV."
        )

    if not isinstance(df, pd.DataFrame) or df.empty:
        raise ValueError("The uploaded file contains no usable data.")

    df.columns = [str(column).strip() for column in df.columns]

    if len(set(df.columns)) != len(df.columns):
        raise ValueError("The file contains duplicate column names.")

    return df



# --------------------------------------------------
# FLEXIBLE COLUMN RECOGNITION
# --------------------------------------------------

import re


def normalize_column_name(column):
    """
    Convert different column naming styles into
    a consistent format for matching.

    Examples:
        Product Name  -> productname
        product_name  -> productname
        PRODUCT-NAME  -> productname
    """
    value = str(column).strip().lower()
    return re.sub(r"[^a-z0-9]", "", value)


COLUMN_ALIASES = {
    "date": [
        "date",
        "sale_date",
        "sales_date",
        "transaction_date",
        "order_date",
        "invoice_date",
        "timestamp",
    ],

    "family": [
        "family",
        "product",
        "product_name",
        "product_id",
        "product_description",
        "item",
        "item_name",
        "item_id",
        "category",
        "sku",
        "stock_code",
        "description",
    ],

    "product_category": [
        "product_category",
        "category",
        "product_type",
        "department",
        "merchandise_group",
    ],

    # Actual quantity sold, not money.
    "quantity_sold": [
        "quantity",
        "qty",
        "units",
        "units_sold",
        "quantity_sold",
        "sales_quantity",
        "sold_quantity",
        "number_of_units",
    ],

    # Actual monetary sales value.
    "revenue": [
        "revenue",
        "sales_amount",
        "total_sales_amount",
        "total_revenue",
        "gross_sales",
        "net_sales",
        "sales_value",
    ],

    # Generic sales: its meaning must be confirmed.
    "sales_value": [
        "sales",
        "sales_value",
        "total_sales",
    ],

    # Backwards-compatible canonical target used by the mapping workflow.
    "sales": [
        "sales",
        "sales_value",
        "total_sales",
    ],

    "store_nbr": [
        "store_nbr",
        "store",
        "store_id",
        "shop_id",
        "branch_id",
        "branch",
        "location_id",
        "outlet_id",
    ],

    "current_stock": [
        "current_stock",
        "stock",
        "stock_quantity",
        "inventory",
        "available_stock",
        "closing_stock",
        "on_hand",
        "quantity_on_hand",
    ],

    "current_price": [
        "current_price",
        "selling_price",
        "unit_price",
        "retail_price",
        "sale_price",
        "price",
    ],

    "unit_cost": [
        "unit_cost",
        "purchase_price",
        "cost",
        "cost_price",
        "buying_price",
        "unit_purchase_cost",
    ],

    "onpromotion": [
        "onpromotion",
        "on_promotion",
        "promotion",
        "promotional_units",
        "promotion_flag",
        "is_promoted",
        "discount",
        "discount_percentage",
    ],

    "pack_size": [
        "pack_size",
        "package_size",
        "units_per_pack",
        "items_per_pack",
    ],

    "lead_time_days": [
        "lead_time_days",
        "lead_time",
        "delivery_days",
        "supplier_lead_time",
    ],

    "supplier_name": [
        "supplier_name",
        "supplier",
        "vendor",
        "vendor_name",
    ],

    "transactions": [
        "transactions",
        "transaction_count",
        "total_transactions",
        "number_of_transactions",
    ],

    "city": [
        "city",
        "town",
        "location",
        "store_city",
        "branch_city",
    ],

    "state": [
        "state",
        "province",
        "region",
    ],

    "type": [
        "type",
        "store_type",
        "holiday_type",
    ],

    "cluster": [
        "cluster",
    ],

    "locale": [
        "locale",
        "holiday_locale",
    ],

    "description": [
        "description",
        "holiday_name",
        "event_name",
    ],

    "transferred": [
        "transferred",
        "is_transferred",
    ],

    "dcoilwtico": [
        "dcoilwtico",
        "oil_price",
        "oil",
    ],
}


def recognize_columns(columns):
    """
    Match uploaded column names to OptiStock's
    internal field names.

    Returns:
        {
            "date": "Transaction Date",
            "family": "Item Name",
            ...
        }

    Original column names are preserved as values.
    """
    lookup = {}

    for original_column in columns:
        normalized = normalize_column_name(original_column)

        # Preserve all matching source columns so that
        # ambiguous mappings can be handled later.
        lookup.setdefault(normalized, []).append(original_column)

    recognized = {}

    for target, aliases in COLUMN_ALIASES.items():
        matches = []

        for alias in aliases:
            normalized_alias = normalize_column_name(alias)

            for original_column in lookup.get(normalized_alias, []):
                if original_column not in matches:
                    matches.append(original_column)

        if matches:
            recognized[target] = matches

    return recognized


def detect_file_role(df):
    """
    Detect the purpose of a file using flexible column
    recognition.

    Store, promotion, stock, price and cost columns
    are not mandatory for sales-history detection.
    """

    recognized = recognize_columns(df.columns)

    has_date = "date" in recognized
    has_product = "family" in recognized

    has_sales_measure = any(
        field in recognized
        for field in [
            "quantity_sold",
            "revenue",
            "sales_value",
            "sales",
        ]
    )

    if has_date and has_product and has_sales_measure:
        return "sales_history"

    if has_date and "transactions" in recognized:
        return "transactions"

    if (
        has_date
        and "type" in recognized
        and (
            "locale" in recognized
            or "description" in recognized
        )
    ):
        return "holiday_calendar"

    if has_date and "dcoilwtico" in recognized:
        return "oil_prices"

    if (
        "store_nbr" in recognized
        and any(
            field in recognized
            for field in ["city", "state", "cluster"]
        )
    ):
        return "store_info"

    if has_product and "current_stock" in recognized:
        return "inventory"

    if has_product and "current_price" in recognized:
        return "pricing"

    return "unknown"


def sync_inventory_snapshot(db, user, mapped, source_name="uploaded inventory snapshot"):
    """
    Synchronize a validated stock snapshot into this business's inventory.

    A store identifier is required. The function never invents a store number.
    If a dated sales-history file contains repeated snapshots, only the latest
    non-null stock value for each store/product pair is applied. Changes are
    recorded as stock movements so imported snapshots remain auditable.
    """
    if mapped is None or mapped.empty:
        return {"synced": 0, "skipped": 0, "message": "No inventory rows were supplied."}

    required = {"family", "current_stock", "store_nbr"}
    missing = required - set(mapped.columns)
    if missing:
        return {
            "synced": 0,
            "skipped": len(mapped),
            "message": "Inventory was not synchronized because these fields are missing: " + ", ".join(sorted(missing)) + ".",
        }

    stock_data = mapped.copy()
    stock_data["family"] = stock_data["family"].astype("string").str.strip()
    stock_data["store_nbr"] = pd.to_numeric(stock_data["store_nbr"], errors="coerce")
    stock_data["current_stock"] = pd.to_numeric(stock_data["current_stock"], errors="coerce")

    invalid = (
        stock_data["family"].isna()
        | stock_data["family"].eq("")
        | stock_data["store_nbr"].isna()
        | stock_data["current_stock"].isna()
        | ~np.isfinite(stock_data["store_nbr"].fillna(0))
        | ~np.isfinite(stock_data["current_stock"].fillna(0))
        | (stock_data["store_nbr"] <= 0)
        | (stock_data["store_nbr"] % 1 != 0)
        | (stock_data["current_stock"] < 0)
    )
    if invalid.any():
        fail(422, "Inventory snapshot contains missing or invalid product, store, or stock values.")

    stock_data["store_nbr"] = stock_data["store_nbr"].astype(int)

    for field in ["unit_cost", "current_price", "selling_price", "lead_time_days", "pack_size", "minimum_order_quantity"]:
        if field in stock_data.columns:
            stock_data[field] = pd.to_numeric(stock_data[field], errors="coerce")
            invalid_values = stock_data[field].dropna()
            if not np.isfinite(invalid_values).all() or (invalid_values < 0).any():
                fail(422, f"{field} contains invalid or negative values.")

    # Select the latest dated row for each store/product combination.
    if "date" in stock_data.columns:
        stock_data["date"] = pd.to_datetime(stock_data["date"], errors="coerce")
        stock_data = stock_data.dropna(subset=["date"]).sort_values("date")
        stock_data = stock_data.drop_duplicates(["store_nbr", "family"], keep="last")
    elif stock_data.duplicated(subset=["store_nbr", "family"]).any():
        fail(422, "Inventory snapshot contains duplicate store/product rows. Keep one row per product per store.")

    synced = 0
    movements = 0
    for _, row in stock_data.iterrows():
        item = db.query(Inventory).filter(
            Inventory.business_id == user.business_id,
            Inventory.store_nbr == int(row["store_nbr"]),
            Inventory.family == str(row["family"])
        ).first()

        new_stock = float(row["current_stock"])
        if item is None:
            item = Inventory(
                id=str(uuid.uuid4()),
                business_id=user.business_id,
                store_nbr=int(row["store_nbr"]),
                family=str(row["family"]),
                current_stock=new_stock,
                unit_cost=None,
                selling_price=None
            )
            db.add(item)
            delta = new_stock
        else:
            delta = new_stock - float(item.current_stock or 0)
            item.current_stock = new_stock
            item.updated_at = datetime.utcnow()

        if "unit_cost" in stock_data.columns and pd.notna(row.get("unit_cost")):
            item.unit_cost = float(row["unit_cost"])
        if "current_price" in stock_data.columns and pd.notna(row.get("current_price")):
            item.selling_price = float(row["current_price"])
        elif "selling_price" in stock_data.columns and pd.notna(row.get("selling_price")):
            item.selling_price = float(row["selling_price"])
        if "lead_time_days" in stock_data.columns and pd.notna(row.get("lead_time_days")):
            lead = float(row["lead_time_days"])
            if lead < 1 or not lead.is_integer():
                fail(422, "lead_time_days must be a positive whole number.")
            item.lead_time_days = int(lead)
        if "pack_size" in stock_data.columns and pd.notna(row.get("pack_size")):
            pack = float(row["pack_size"])
            if pack <= 0:
                fail(422, "pack_size must be greater than zero.")
            item.pack_size = pack
        if "supplier_name" in stock_data.columns and pd.notna(row.get("supplier_name")):
            item.supplier_name = str(row["supplier_name"]).strip()[:150]

        if abs(delta) > 1e-9:
            db.add(StockMovement(
                id=str(uuid.uuid4()),
                business_id=user.business_id,
                inventory_id=item.id,
                movement_type="stock_in" if delta > 0 else "stock_out",
                quantity=abs(delta),
                note=f"Stock snapshot imported from {source_name}."
            ))
            movements += 1
        synced += 1

    return {
        "synced": synced,
        "movements_recorded": movements,
        "message": f"Inventory synchronized for {synced} store-product combinations."
    }


def normalize_inventory_upload(path):
    """Convert an inventory support file to canonical OptiStock columns."""
    raw = read_tabular_file(path)
    recognized = recognize_columns(raw.columns)

    def source(field):
        matches = recognized.get(field) or []
        return matches[0] if matches else None

    mapping = {
        "store_nbr": source("store_nbr"),
        "family": source("family"),
        "current_stock": source("current_stock"),
        "unit_cost": source("unit_cost"),
        "current_price": source("current_price"),
        "lead_time_days": source("lead_time_days"),
        "pack_size": source("pack_size"),
        "supplier_name": source("supplier_name"),
    }
    if not mapping["store_nbr"]:
        return None, "No store/branch column was supplied. OptiStock will not assume a store number."
    if not mapping["family"] or not mapping["current_stock"]:
        return None, "The inventory file must identify each product and its current stock."

    normalized = pd.DataFrame(index=raw.index)
    for target, column in mapping.items():
        if column:
            normalized[target] = raw[column]
    return normalized, None


def normalize_pricing_upload(path):
    """Convert a pricing support file without inventing stock quantities."""
    raw = read_tabular_file(path)
    recognized = recognize_columns(raw.columns)

    def source(field):
        matches = recognized.get(field) or []
        return matches[0] if matches else None

    store_col = source("store_nbr")
    family_col = source("family")
    price_col = source("current_price")
    if not store_col:
        return None, "No store/branch column was supplied. OptiStock will not assume a store number."
    if not family_col or not price_col:
        return None, "The pricing file must identify the store, product and current selling price."

    normalized = pd.DataFrame({
        "store_nbr": raw[store_col],
        "family": raw[family_col],
        "current_price": raw[price_col],
    })
    for field in ["unit_cost", "supplier_name"]:
        column = source(field)
        if column:
            normalized[field] = raw[column]
    return normalized, None


def sync_pricing_snapshot(db, user, mapped, source_name="uploaded pricing file"):
    """Update price/cost attributes only for existing inventory records."""
    if mapped is None or mapped.empty:
        return {"updated": 0, "skipped": 0, "message": "No pricing rows were supplied."}
    required = {"store_nbr", "family", "current_price"}
    missing = required - set(mapped.columns)
    if missing:
        return {"updated": 0, "skipped": len(mapped), "message": "Missing pricing fields: " + ", ".join(sorted(missing))}

    df = mapped.copy()
    df["store_nbr"] = pd.to_numeric(df["store_nbr"], errors="coerce")
    df["family"] = df["family"].astype("string").str.strip()
    df["current_price"] = pd.to_numeric(df["current_price"], errors="coerce")
    invalid = (
        df["store_nbr"].isna() | (df["store_nbr"] <= 0) | (df["store_nbr"] % 1 != 0)
        | df["family"].isna() | df["family"].eq("")
        | df["current_price"].isna() | (df["current_price"] < 0)
    )
    if invalid.any():
        fail(422, "Pricing file contains invalid store, product or price values.")
    df["store_nbr"] = df["store_nbr"].astype(int)
    if "unit_cost" in df.columns:
        df["unit_cost"] = pd.to_numeric(df["unit_cost"], errors="coerce")
        if (df["unit_cost"].dropna() < 0).any():
            fail(422, "Unit cost cannot be negative.")
    if df.duplicated(["store_nbr", "family"]).any():
        fail(422, "Pricing file contains duplicate store/product records.")

    updated = 0
    skipped = 0
    for _, row in df.iterrows():
        item = db.query(Inventory).filter(
            Inventory.business_id == user.business_id,
            Inventory.store_nbr == int(row["store_nbr"]),
            Inventory.family == str(row["family"])
        ).first()
        if item is None:
            # Do not create an inventory row with an invented stock balance.
            skipped += 1
            continue
        item.selling_price = float(row["current_price"])
        if "unit_cost" in df.columns and pd.notna(row.get("unit_cost")):
            item.unit_cost = float(row["unit_cost"])
        if "supplier_name" in df.columns and pd.notna(row.get("supplier_name")):
            item.supplier_name = str(row["supplier_name"]).strip()[:150]
        item.updated_at = datetime.utcnow()
        updated += 1

    return {
        "updated": updated,
        "skipped": skipped,
        "message": f"Pricing attributes updated for {updated} existing inventory items from {source_name}."
    }

# --------------------------------------------------
# AUTHENTICATION
# --------------------------------------------------

class RegisterBody(BaseModel):
    full_name: str
    email: EmailStr
    password: str
    retailer_name: str
    country_code: str


class LoginBody(BaseModel):
    email: EmailStr
    password: str


def session_response(user, business):
    return {
        "access_token": create_token(user),
        "token_type": "bearer",
        "expires_in_seconds": TOKEN_MINUTES * 60,
        "user": user_response(user, business)
    }


@router.post("/auth/register")
def register(body: RegisterBody, db: Session = Depends(get_db)):
    email = str(body.email).strip().lower()

    if db.query(User).filter(User.email == email).first():
        fail(409, "Email already registered.")

    if not 8 <= len(body.password) <= 128:
        fail(422, "Password must be 8 to 128 characters.")

    if len(body.full_name.strip()) < 2:
        fail(422, "Enter your full name.")

    if len(body.retailer_name.strip()) < 2:
        fail(422, "Enter a valid business name.")

    country = body.country_code.strip().upper()

    if len(country) != 2:
        fail(422, "Invalid country code.")

    business = Business(
        id=str(uuid.uuid4()),
        name=body.retailer_name.strip(),
        country_code=country
    )

    user = User(
        id=str(uuid.uuid4()),
        business_id=business.id,
        full_name=body.full_name.strip(),
        email=email,
        password_hash=password_hash.hash(body.password),
        role="owner"
    )

    db.add(business)
    db.add(user)
    db.commit()
    db.refresh(user)

    return session_response(user, business)


@router.post("/auth/login")
def login(body: LoginBody, db: Session = Depends(get_db)):
    email = str(body.email).strip().lower()

    user = db.query(User).filter(User.email == email).first()

    if not user or not password_hash.verify(
        body.password, user.password_hash
    ):
        fail(401, "Incorrect email or password.")

    if user.is_active is not None and not int(user.is_active):
        fail(403, "This account has been deactivated. Contact your business owner.")

    user.last_login_at = datetime.utcnow()
    db.commit()
    db.refresh(user)
    return session_response(user, get_business(db, user))


@router.post("/auth/logout")
def logout():
    return {"status": "ok"}


@router.get("/auth/me")
def me(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    business = get_business(db, user)
    upload = ready_upload(db, user)

    data = user_response(user, business)
    data["has_ready_upload"] = upload is not None
    data["latest_upload_id"] = upload.id if upload else None
    data["has_ready_inventory"] = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).count() > 0
    data["has_business_data"] = data["has_ready_upload"] or data["has_ready_inventory"]
    data["data_files_missing"] = upload is None and processed_upload_files_missing(db, user)
    data["data_files_missing_message"] = DATA_FILES_MISSING_MESSAGE if data["data_files_missing"] else None

    return {"user": data}


# --------------------------------------------------
# MARKETS
# --------------------------------------------------

@router.get("/markets")
def markets():
    return {
        "markets": [
            {
                "country_code": "IN",
                "country_name": "India",
                "currency_code": "INR",
                "currency_symbol": "₹",
                "cities": [
                    "Mumbai", "Thane", "Navi Mumbai", "Pune",
                    "Delhi", "Bengaluru", "Hyderabad", "Chennai",
                    "Kolkata", "Ahmedabad"
                ]
            },
            {
                "country_code": "CN",
                "country_name": "China",
                "currency_code": "CNY",
                "currency_symbol": "¥",
                "cities": [
                    "Beijing", "Shanghai", "Guangzhou", "Shenzhen",
                    "Chengdu", "Chongqing", "Hangzhou", "Wuhan",
                    "Xi'an", "Nanjing", "Tianjin", "Suzhou"
                ]
            },
            {
                "country_code": "JP",
                "country_name": "Japan",
                "currency_code": "JPY",
                "currency_symbol": "¥",
                "cities": [
                    "Tokyo", "Osaka", "Kyoto", "Yokohama",
                    "Nagoya", "Sapporo", "Fukuoka", "Kobe",
                    "Hiroshima", "Sendai"
                ]
            },
            {
                "country_code": "US",
                "country_name": "United States",
                "currency_code": "USD",
                "currency_symbol": "$",
                "cities": [
                    "New York", "Los Angeles", "Chicago",
                    "Houston", "San Francisco"
                ]
            },
            {
                "country_code": "GB",
                "country_name": "United Kingdom",
                "currency_code": "GBP",
                "currency_symbol": "£",
                "cities": [
                    "London", "Manchester", "Birmingham", "Liverpool"
                ]
            },
            {
                "country_code": "CA",
                "country_name": "Canada",
                "currency_code": "CAD",
                "currency_symbol": "$",
                "cities": [
                    "Toronto", "Vancouver", "Montreal", "Ottawa"
                ]
            },
            {
                "country_code": "AU",
                "country_name": "Australia",
                "currency_code": "AUD",
                "currency_symbol": "$",
                "cities": [
                    "Sydney", "Melbourne", "Brisbane", "Perth"
                ]
            }
        ]
    }


# --------------------------------------------------
# MULTI-FORMAT DATA UPLOAD
# --------------------------------------------------


@router.post("/upload")
async def upload_csv(
    file: UploadFile = File(...),
    country_code: str = Form(...),
    city: str = Form(""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_writer(user, "upload or change business data")
    if not file.filename:
        fail(400, "Please select a file.")

    extension = Path(file.filename).suffix.lower()

    if extension not in SUPPORTED_EXTENSIONS:
        fail(
            400,
            "Supported formats: CSV, XLSX, XLS, JSON and TSV."
        )

    country_code = country_code.strip().upper()
    city = (city or "").strip()

    if len(country_code) != 2:
        fail(422, "Select a valid country.")

    content = await file.read()

    if not content:
        fail(400, "The uploaded file is empty.")

    if len(content) > settings.MAX_FILE_MB * 1024 * 1024:
        fail(413, f"File exceeds the {settings.MAX_FILE_MB} MB limit.")

    upload_id = str(uuid.uuid4())
    dataset_id = str(uuid.uuid4())

    folder = UPLOAD_DIR / user.business_id
    folder.mkdir(parents=True, exist_ok=True)

    original_path = folder / f"{upload_id}_original{extension}"

    try:
        original_path.write_bytes(content)
        df = read_tabular_file(original_path)

    except ValueError as error:
        if original_path.exists():
            original_path.unlink()
        fail(400, str(error))

    except Exception as error:
        print("File reading error:", repr(error))

        if original_path.exists():
            original_path.unlink()

        fail(
            400,
            "Could not read this file. Check its format and contents."
        )

    try:
        detected_role = detect_file_role(df)

        batch = DatasetBatch(
            id=dataset_id,
            business_id=user.business_id,
            user_id=user.id,
            country_code=country_code,
            city=city or "Multiple",
            status="uploaded"
        )

        record = Upload(
            id=upload_id,
            business_id=user.business_id,
            user_id=user.id,
            file_name=Path(file.filename).name,
            country_code=country_code,
            city=city or "Multiple",
            original_path=str(original_path),
            status="uploaded",
            dataset_id=dataset_id,
            file_role=detected_role or "unknown",
            detected_columns=json.dumps(
                [str(column) for column in df.columns]
            )
        )

        db.add(batch)
        db.add(record)
        db.commit()

    except Exception as error:
        db.rollback()

        if original_path.exists():
            original_path.unlink()

        print("Upload database error:", repr(error))

        fail(
            500,
            "The file was read, but its upload record could not be saved."
        )

    
    date_min = None
    date_max = None

    recognized = recognize_columns(df.columns)

    # recognize_columns() returns a list of matching source headings.
    # Use one actual source column at a time; selecting duplicate headings
    # by name can return a DataFrame instead of a Series.
    date_matches = recognized.get("date", [])
    store_matches = recognized.get("store_nbr", [])
    family_matches = recognized.get("family", [])

    date_column = date_matches[0] if date_matches else None
    store_column = store_matches[0] if store_matches else None
    family_column = family_matches[0] if family_matches else None

    def first_column_values(column_name):
        if column_name is None:
            return None
        for position, heading in enumerate(df.columns):
            if heading == column_name:
                return df.iloc[:, position]
        return None

    date_values = first_column_values(date_column)
    if date_values is not None:
        dates = pd.to_datetime(
            date_values,
            errors="coerce"
        ).dropna()

        if not dates.empty:
            date_min = dates.min().strftime("%Y-%m-%d")
            date_max = dates.max().strftime("%Y-%m-%d")

    store_values = first_column_values(store_column)
    family_values = first_column_values(family_column)


    return {
        "upload_id": upload_id,
        "dataset_id": dataset_id,
        "file_name": record.file_name,
        "file_type": extension,
        "file_role": record.file_role,
        "rows": len(df),
        "date_min": date_min,
        "date_max": date_max,
        "stores_count": (
            int(store_values.nunique())
            if store_values is not None else 0
        ),
        "families_count": (
            int(family_values.nunique())
            if family_values is not None else 0
        ),
        "missing_values": int(df.isna().sum().sum()),
        "warnings": [],
        "columns_detected": list(df.columns),
        "sample_rows": df.head(5).replace(
            {np.nan: None}
        ).to_dict(orient="records"),
        "late_opening_stores": []
    }


@router.post("/upload/folder")
async def upload_folder(
    files: list[UploadFile] = File(...),
    country_code: str = Form(...),
    city: str = Form(""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_writer(user, "upload or change business data")
    if not files:
        fail(400, "Please select at least one file.")

    country_code = country_code.strip().upper()
    city = (city or "").strip()

    if len(country_code) != 2:
        fail(422, "Select a valid country.")

    if len(files) > settings.MAX_FILES_PER_BATCH:
        fail(413, f"You can upload a maximum of {settings.MAX_FILES_PER_BATCH} files at once.")

    dataset_id = str(uuid.uuid4())
    folder = UPLOAD_DIR / user.business_id / dataset_id
    folder.mkdir(parents=True, exist_ok=True)

    batch = DatasetBatch(
        id=dataset_id,
        business_id=user.business_id,
        user_id=user.id,
        country_code=country_code,
        city=city or None,
        status="uploaded"
    )

    db.add(batch)

    uploaded_files = []
    total_size = 0

    try:
        for file in files:
            if not file.filename:
                fail(400, "One of the selected files has no filename.")

            filename = Path(file.filename).name
            extension = Path(filename).suffix.lower()

            if extension not in SUPPORTED_EXTENSIONS:
                fail(
                    400,
                    f"Unsupported file format: {filename}"
                )

            content = await file.read()

            if not content:
                fail(400, f"{filename} is empty.")

            total_size += len(content)

            if len(content) > settings.MAX_FILE_MB * 1024 * 1024:
                fail(413, f"{filename} exceeds the {settings.MAX_FILE_MB} MB per-file limit.")

            if total_size > settings.MAX_BATCH_MB * 1024 * 1024:
                fail(413, f"The total folder upload exceeds {settings.MAX_BATCH_MB} MB.")

            upload_id = str(uuid.uuid4())
            original_path = folder / f"{upload_id}{extension}"

            original_path.write_bytes(content)

            try:
                df = read_tabular_file(original_path)
            except Exception as error:
                raise ValueError(
                    f"Could not read {filename}: {error}"
                )

            role = detect_file_role(df)

            record = Upload(
                id=upload_id,
                business_id=user.business_id,
                user_id=user.id,
                file_name=filename,
                country_code=country_code,
                city=city or "Multiple",
                original_path=str(original_path),
                status="uploaded",
                dataset_id=dataset_id,
                file_role=role,
                detected_columns=json.dumps(list(df.columns))
            )

            db.add(record)

            uploaded_files.append({
                "upload_id": upload_id,
                "file_name": filename,
                "file_role": role,
                "rows": len(df),
                "columns": list(df.columns),
                "sample_rows": df.head(3).replace(
                    {np.nan: None}
                ).to_dict(orient="records")
            })

        db.commit()

    except ValueError as error:
        db.rollback()

        for path in folder.iterdir():
            if path.is_file():
                path.unlink()

        folder.rmdir()
        fail(400, str(error))

    except HTTPException:
        db.rollback()

        for path in folder.iterdir():
            if path.is_file():
                path.unlink()

        folder.rmdir()
        raise

    except Exception as error:
        db.rollback()
        print("Folder upload error:", repr(error))

        for path in folder.iterdir():
            if path.is_file():
                path.unlink()

        folder.rmdir()
        fail(500, "Folder upload failed. Please try again.")

    return {
        "dataset_id": dataset_id,
        "status": "uploaded",
        "files_uploaded": len(uploaded_files),
        "files": uploaded_files,
        "message": "Folder uploaded. Review the detected file types next."
    }

# --------------------------------------------------
# COLUMN MAPPING AND VALIDATION
# --------------------------------------------------


class MappingBody(BaseModel):
    upload_id: str

    # Maps our standard field names to the
    # actual column names in the uploaded file.
    mapping: dict[str, str | None] = Field(default_factory=dict)

    # The user must clarify what a generic "sales"
    # column represents.
    sales_measure: str | None = None

    # Required when the uploaded file has no
    # store/branch column.
    single_location_confirmed: bool = False



@router.get("/upload/dataset/{dataset_id}")

def review_dataset(
    dataset_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    batch = (
        db.query(DatasetBatch)
        .filter(
            DatasetBatch.id == dataset_id,
            DatasetBatch.business_id == user.business_id
        )
        .first()
    )

    if not batch:
        raise HTTPException(
            status_code=404,
            detail="Dataset batch not found."
        )

    uploads = (
        db.query(Upload)
        .filter(
            Upload.dataset_id == dataset_id,
            Upload.business_id == user.business_id
        )
        .all()
    )

    files = []

    for upload in uploads:
        # Do not show the generated processed file as an original upload.
        if upload.file_name == "Processed sales dataset":
            continue

        try:
            detected_columns = (
                json.loads(upload.detected_columns)
                if upload.detected_columns
                else []
            )
        except (TypeError, json.JSONDecodeError):
            detected_columns = []

        files.append({
            "upload_id": upload.id,
            "file_name": upload.file_name,
            "file_role": upload.file_role or "unknown",
            "status": upload.status,
            "rows_accepted": upload.rows_accepted,
            "detected_columns": detected_columns,
            "has_original_file": bool(
                upload.original_path
                and os.path.exists(upload.original_path)
            ),
            "has_mapped_file": bool(
                upload.mapped_path
                and os.path.exists(upload.mapped_path)
            )
        })

    return {
        "dataset_id": dataset_id,
        "dataset_status": batch.status,
        "total_files": len(files),
        "files": files
    }


def build_mapped_sales_frame(
    df,
    mapping,
    sales_measure=None,
    single_location_confirmed=False
):
    """
    Convert an uploaded sales file into OptiStock's
    standard format without inventing optional data.

    Required:
        date, family, sales

    Also requires either:
        - a real store/branch column, or
        - explicit confirmation that this is one location.
    """

    recognized = recognize_columns(df.columns)

    # Resolve the selected source columns.
    def get_source(target):
        selected = mapping.get(target)

        if selected:
            if selected not in df.columns:
                raise ValueError(
                    f"Selected column '{selected}' for "
                    f"'{target}' does not exist."
                )
            return selected

        matches = recognized.get(target) or []
        return matches[0] if matches else None

    date_col = get_source("date")
    family_col = get_source("family")
    store_col = get_source("store_nbr")

    quantity_col = get_source("quantity_sold")
    revenue_col = get_source("revenue")
    generic_sales_col = get_source("sales")

    if not date_col:
        raise ValueError("A date column is required.")

    if not family_col:
        raise ValueError("A product or family column is required.")

    # Determine which column represents the forecast target.
    measure = (sales_measure or "").strip().lower()

    if measure not in {"units", "revenue"}:
        if quantity_col and not revenue_col and not generic_sales_col:
            measure = "units"
        elif revenue_col and not quantity_col and not generic_sales_col:
            measure = "revenue"
        else:
            raise ValueError(
                "Please confirm whether the selected sales "
                "column represents units sold or revenue."
            )

    if measure == "units":
        sales_col = quantity_col or generic_sales_col
    else:
        sales_col = revenue_col or generic_sales_col

    if not sales_col:
        raise ValueError(
            f"No suitable column was selected for {measure}."
        )

    # Never silently invent a store or branch.
    if not store_col and not single_location_confirmed:
        raise ValueError(
            "No store or branch column was found. "
            "Confirm that this file represents one business location."
        )

    result = pd.DataFrame(index=df.index)

    result["date"] = pd.to_datetime(
        df[date_col],
        errors="coerce"
    )

    result["family"] = (
        df[family_col]
        .astype("string")
        .str.strip()
    )

    if store_col:
        result["store_nbr"] = pd.to_numeric(
            df[store_col],
            errors="coerce"
        )
    else:
        # Only used after explicit single-location confirmation.
        result["store_nbr"] = 1

    result["sales"] = pd.to_numeric(
        df[sales_col],
        errors="coerce"
    )

    result["sales_measure"] = measure

    # Preserve optional fields only when actually supplied.
    optional_mapping = {
        "onpromotion": ["onpromotion", "promotion"],
        "revenue": ["revenue", "sales_value"],
        "current_stock": ["current_stock"],
        "current_price": ["current_price"],
        "unit_cost": ["unit_cost"],
        "lead_time_days": ["lead_time_days"],
        "pack_size": ["pack_size"],
        "supplier_name": ["supplier_name"],
        "product_category": ["product_category", "category"],
    }

    for target, candidates in optional_mapping.items():
        source = mapping.get(target)

        if source and source not in df.columns:
            raise ValueError(
                f"Selected optional column '{source}' does not exist."
            )

        if not source:
            for candidate in candidates:
                matches = recognized.get(candidate) or []
                source = matches[0] if matches else None
                if source:
                    break

        if source:
            result[target] = df[source]

    # Validate essential records.
    invalid = (
        result["date"].isna()
        | result["family"].isna()
        | result["family"].eq("")
        | result["store_nbr"].isna()
        | result["sales"].isna()
    )

    if invalid.any():
        raise ValueError(
            f"{int(invalid.sum())} rows contain invalid date, "
            "product, store, or sales values. Correct the data "
            "before processing."
        )


    if (result["store_nbr"] <= 0).any():
        raise ValueError(
            "Store or branch identifiers must be positive numbers."
        )

    if not np.isfinite(result["sales"]).all():
        raise ValueError("Sales contains infinite or invalid values.")

    result["store_nbr"] = result["store_nbr"].astype(int)

    return result.reset_index(drop=True)


@router.post("/upload/dataset/{dataset_id}/map")
def map_dataset_files(
    dataset_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_writer(user, "upload or change business data")
    batch = (
        db.query(DatasetBatch)
        .filter(
            DatasetBatch.id == dataset_id,
            DatasetBatch.business_id == user.business_id
        )
        .first()
    )

    if not batch:
        raise HTTPException(
            status_code=404,
            detail="Dataset batch not found."
        )

    uploads = (
        db.query(Upload)
        .filter(
            Upload.dataset_id == dataset_id,
            Upload.business_id == user.business_id
        )
        .all()
    )

    if not uploads:
        raise HTTPException(
            status_code=404,
            detail="No uploaded files were found in this dataset."
        )

    results = []
    sales_history_found = False
    requires_review = False

    for upload in uploads:
        if not upload.original_path or not os.path.exists(
            upload.original_path
        ):
            upload.status = "needs_review"
            requires_review = True

            results.append({
                "upload_id": upload.id,
                "file_name": upload.file_name,
                "file_role": upload.file_role or "unknown",
                "status": "needs_review",
                "reason": "Original file could not be found."
            })
            continue

        try:
            df = read_tabular_file(upload.original_path)
            role = detect_file_role(df)

            upload.file_role = role
            upload.detected_columns = json.dumps(
                [str(column) for column in df.columns]
            )

            # Supporting files are kept separate from sales history.
            if role in {
                "transactions",
                "holiday_calendar",
                "oil_prices",
                "store_info",
                "inventory",
                "pricing"
            }:
                upload.mapped_path = upload.original_path
                upload.status = "ready"

                results.append({
                    "upload_id": upload.id,
                    "file_name": upload.file_name,
                    "file_role": role,
                    "status": "ready",
                    "rows_accepted": len(df),
                    "message": "Supporting file recognized and preserved."
                })
                continue

            if role != "sales_history":
                upload.status = "needs_review"
                upload.mapped_path = None
                requires_review = True

                results.append({
                    "upload_id": upload.id,
                    "file_name": upload.file_name,
                    "file_role": role or "unknown",
                    "status": "needs_review",
                    "reason": (
                        "OptiStock could not confidently identify "
                        "this file's purpose."
                    )
                })
                continue

            sales_history_found = True

            recognized = recognize_columns(df.columns)

            def first_match(field):
                matches = recognized.get(field) or []
                return matches[0] if matches else None

            quantity_col = first_match("quantity_sold")
            revenue_col = first_match("revenue")
            generic_sales_col = first_match("sales")
            store_col = first_match("store_nbr")

            # Prefer an explicitly named quantity column.
            # Revenue is retained as an optional field.
            if quantity_col:
                measure = "units"
            elif revenue_col:
                measure = "revenue"
            else:
                measure = None

            reasons = []

            if not measure and generic_sales_col:
                reasons.append(
                    "Please confirm whether the generic sales "
                    "column represents units or revenue."
                )

            if not store_col:
                reasons.append(
                    "No store or branch column was found. "
                    "Please confirm whether this is a single-location file."
                )

            if reasons:
                upload.status = "needs_review"
                upload.mapped_path = None
                requires_review = True

                results.append({
                    "upload_id": upload.id,
                    "file_name": upload.file_name,
                    "file_role": "sales_history",
                    "status": "needs_review",
                    "reasons": reasons,
                    "mapping_options": {
                        "date": first_match("date"),
                        "family": first_match("family"),
                        "quantity_sold": quantity_col,
                        "revenue": revenue_col,
                        "sales": generic_sales_col,
                        "store_nbr": store_col
                    },
                    "available_sales_measures": (
                        ["units", "revenue"]
                        if generic_sales_col
                        else []
                    ),
                    "requires_single_location_confirmation": (
                        store_col is None
                    )
                })
                continue

            # Build a mapping from recognized canonical fields.
            mapping = {
                "date": first_match("date"),
                "family": first_match("family"),
                "store_nbr": store_col,
                "quantity_sold": quantity_col,
                "revenue": revenue_col,
                "sales": generic_sales_col
            }

            mapped_df = build_mapped_sales_frame(
                df=df,
                mapping=mapping,
                sales_measure=measure,
                single_location_confirmed=False
            )

            mapped_path = os.path.join(
                UPLOAD_DIR, user.business_id,
                f"{upload.id}_mapped.csv"
            )

            os.makedirs(os.path.dirname(mapped_path), exist_ok=True)
            mapped_df.to_csv(mapped_path, index=False)

            upload.mapped_path = mapped_path
            upload.status = "ready"
            upload.rows_accepted = len(mapped_df)

            results.append({
                "upload_id": upload.id,
                "file_name": upload.file_name,
                "file_role": "sales_history",
                "status": "ready",
                "sales_measure": measure,
                "rows_accepted": len(mapped_df),
                "message": "Sales history mapped automatically."
            })

        except ValueError as exc:
            upload.status = "needs_review"
            upload.mapped_path = None
            requires_review = True

            results.append({
                "upload_id": upload.id,
                "file_name": upload.file_name,
                "file_role": upload.file_role or "unknown",
                "status": "needs_review",
                "reason": str(exc)
            })

        except Exception as exc:
            db.rollback()
            raise HTTPException(
                status_code=500,
                detail=(
                    f"Error while mapping {upload.file_name}: {str(exc)}"
                )
            )

    useful_support_found = any(
        upload.file_role in {"inventory", "pricing"}
        and upload.status == "ready"
        for upload in uploads
    )
    if not sales_history_found and not useful_support_found:
        requires_review = True

    batch.status = "needs_review" if requires_review else "mapped"

    db.commit()

    return {
        "dataset_id": dataset_id,
        "status": batch.status,
        "sales_history_found": sales_history_found,
        "requires_review": requires_review,
        "files_processed": len(results),
        "files": results,
        "message": (
            "Some files need your confirmation before processing."
            if requires_review
            else "All files were mapped successfully."
        )
    }


@router.post("/upload/mapping")
def confirm_mapping(
    body: MappingBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_writer(user, "upload or change business data")
    upload = (
        db.query(Upload)
        .filter(
            Upload.id == body.upload_id,
            Upload.business_id == user.business_id
        )
        .first()
    )

    if not upload:
        raise HTTPException(
            status_code=404,
            detail="Upload not found."
        )

    if not upload.original_path or not os.path.exists(upload.original_path):
        raise HTTPException(
            status_code=404,
            detail="Original uploaded file could not be found."
        )

    try:
        # Read the original file, not a previously mapped version.
        df = read_tabular_file(upload.original_path)

        # Build the standard sales-history structure.
        mapped_df = build_mapped_sales_frame(
            df=df,
            mapping=body.mapping,
            sales_measure=body.sales_measure,
            single_location_confirmed=body.single_location_confirmed
        )

        # Save the mapped file separately.
        mapped_path = os.path.join(
            UPLOAD_DIR, user.business_id,
            f"{upload.id}_mapped.csv"
        )
        os.makedirs(os.path.dirname(mapped_path), exist_ok=True)

        mapped_df.to_csv(mapped_path, index=False)

        # Update the upload record only after successful validation.
        upload.mapped_path = mapped_path
        upload.file_role = "sales_history"
        upload.status = "ready"
        upload.rows_accepted = len(mapped_df)
        upload.detected_columns = json.dumps(
            [str(column) for column in df.columns]
        )

        db.commit()
        db.refresh(upload)

        return {
            "status": "ready",
            "message": "Sales file mapped and validated successfully.",
            "upload_id": upload.id,
            "file_role": upload.file_role,
            "sales_measure": body.sales_measure or mapped_df[
                "sales_measure"
            ].iloc[0],
            "rows_accepted": len(mapped_df),
            "columns": list(mapped_df.columns)
        }

    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Could not process the uploaded file: {str(exc)}"
        )


# --------------------------------------------------
# COMBINE VALIDATED STORE FILES
# --------------------------------------------------

class CombineUploadsBody(BaseModel):
    upload_ids: list[str] = Field(min_length=2)


@router.post("/upload/combine")
def combine_uploads(
    body: CombineUploadsBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_writer(user, "upload or change business data")
    # Remove duplicate IDs while preserving their order.
    upload_ids = list(dict.fromkeys(body.upload_ids))

    if len(upload_ids) < 2:
        fail(422, "Select at least two files to combine.")

    uploads = (
        db.query(Upload)
        .filter(
            Upload.id.in_(upload_ids),
            Upload.business_id == user.business_id
        )
        .all()
    )

    if len(uploads) != len(upload_ids):
        fail(404, "One or more uploaded files were not found.")

    # Every file must be mapped and validated first.
    if any(item.status != "ready" or not item.mapped_path for item in uploads):
        fail(422, "Map and validate every file before combining.")

    # Do not combine files from different countries.
    countries = {item.country_code for item in uploads}

    if len(countries) != 1:
        fail(422, "All files in one folder must belong to the same country.")

    frames = []

    # Identify store IDs already supplied by the source files.
    explicit_store_ids = set()

    for item in uploads:
        try:
            source = read_tabular_file(item.original_path)
            mapped = pd.read_csv(item.mapped_path)
        except Exception:
            fail(400, f"Could not read {item.file_name}.")

        if mapped.empty:
            fail(422, f"{item.file_name} contains no validated rows.")

        if not {"date", "family", "sales", "store_nbr"}.issubset(mapped.columns):
            fail(422, f"{item.file_name} is missing required mapped columns.")

        store_aliases = {
            "store_nbr", "store", "store_id", "shop_id", "branch_id"
        }

        has_store_id = any(
            str(column).strip().lower() in store_aliases
            for column in source.columns
        )

        if has_store_id:
            values = pd.to_numeric(
                mapped["store_nbr"], errors="coerce"
            ).dropna()

            explicit_store_ids.update(values.astype(int).tolist())

        frames.append({
            "upload": item,
            "data": mapped,
            "has_store_id": has_store_id
        })

    # Files without a store ID represent separate stores.
    # Assign each such file a unique ID rather than treating
    # every store as store 1.
    next_store_id = 1

    for entry in frames:
        if not entry["has_store_id"]:
            while next_store_id in explicit_store_ids:
                next_store_id += 1

            entry["data"]["store_nbr"] = next_store_id
            explicit_store_ids.add(next_store_id)
            next_store_id += 1

    # Combine all validated records.
    combined = pd.concat(
        [entry["data"] for entry in frames],
        ignore_index=True,
        sort=False
    )

    combined["date"] = pd.to_datetime(
        combined["date"], errors="coerce"
    )

    combined["sales"] = pd.to_numeric(
        combined["sales"], errors="coerce"
    )

    combined = combined.dropna(
        subset=["date", "family", "sales", "store_nbr"]
    ).copy()

    if combined.empty:
        fail(422, "No valid records remain after combining the files.")

    combined["date"] = combined["date"].dt.strftime("%Y-%m-%d")
    combined["store_nbr"] = combined["store_nbr"].astype(int)

    # Save the combined dataset as a new upload.
    combined_id = str(uuid.uuid4())

    folder = UPLOAD_DIR / user.business_id
    folder.mkdir(parents=True, exist_ok=True)

    combined_path = folder / f"{combined_id}_combined.csv"

    combined.to_csv(combined_path, index=False)

    combined_upload = Upload(
        id=combined_id,
        business_id=user.business_id,
        user_id=user.id,
        file_name=f"Combined folder ({len(uploads)} files)",
        country_code=uploads[0].country_code,
        city="Multiple",
        original_path=str(combined_path),
        mapped_path=str(combined_path),
        status="ready",
        rows_accepted=len(combined),
        file_role="sales_history"
    )

    db.add(combined_upload)

    # Synchronize actual stock snapshots from the combined data.
    if "current_stock" in combined.columns:
        stock_data = combined.sort_values("date")

        for (store_nbr, family), group in stock_data.groupby(
            ["store_nbr", "family"]
        ):
            values = group.dropna(subset=["current_stock"])

            if values.empty:
                continue

            latest = values.iloc[-1]

            item = db.query(Inventory).filter(
                Inventory.business_id == user.business_id,
                Inventory.store_nbr == int(store_nbr),
                Inventory.family == str(family)
            ).first()

            if item is None:
                item = Inventory(
                    id=str(uuid.uuid4()),
                    business_id=user.business_id,
                    store_nbr=int(store_nbr),
                    family=str(family),
                    current_stock=float(latest["current_stock"]),
                    unit_cost=None,
                    selling_price=None
                )
                db.add(item)
            else:
                item.current_stock = float(latest["current_stock"])
                item.updated_at = datetime.utcnow()

            if "unit_cost" in group.columns:
                costs = group.dropna(subset=["unit_cost"])
                if not costs.empty:
                    item.unit_cost = float(
                        costs.sort_values("date").iloc[-1]["unit_cost"]
                    )

            if "current_price" in group.columns:
                prices = group.dropna(subset=["current_price"])
                if not prices.empty:
                    item.selling_price = float(
                        prices.sort_values("date").iloc[-1]["current_price"]
                    )

    db.commit()

    return {
        "status": "ready",
        "upload_id": combined_id,
        "files_combined": len(uploads),
        "file_names": [item.file_name for item in uploads],
        "rows_accepted": len(combined),
        "stores": int(combined["store_nbr"].nunique()),
        "products": int(combined["family"].nunique()),
        "date_min": str(combined["date"].min()),
        "date_max": str(combined["date"].max()),
        "message": "All validated files were combined successfully."
    }



@router.post("/upload/dataset/{dataset_id}/process")
def process_dataset(
    dataset_id: str,
    background_tasks: BackgroundTasks,
    mode: str = "replace",
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    """Process a confirmed batch.

    mode=replace (default): this batch becomes the business's sales history.
    mode=append: newer sales are added to the existing history; for each store
    in the new batch, existing days from the new batch's first date onward are
    replaced by the new data. Earlier history is kept.
    """
    require_writer(user, "upload or change business data")
    mode = (mode or "replace").strip().lower()
    if mode not in {"replace", "append"}:
        fail(422, "mode must be 'replace' or 'append'.")
    previous = ready_upload(db, user) if mode == "append" else None
    result = _process_dataset_impl(dataset_id, user, db)
    if mode == "append" and isinstance(result, dict) and result.get("processed_upload_id"):
        result["history_merge"] = _append_previous_history(db, user, previous, result["processed_upload_id"], dataset_id)
    elif mode == "append":
        result["history_merge"] = {"status": "skipped", "reason": "This batch has no sales history to append."}
    if isinstance(result, dict) and result.get("processed_upload_id"):
        # Train the shared forecast now, so the dashboard is ready sooner.
        background_tasks.add_task(_warm_forecast, user.business_id, result["processed_upload_id"])
        result["forecast_training"] = "started"
    return result


def _warm_forecast(business_id, upload_id):
    db = SessionLocal()
    try:
        upload = db.query(Upload).filter(Upload.id == upload_id, Upload.business_id == business_id).first()
        if upload is not None:
            from api.forecast_service import ForecastUnavailable, get_forecast_run
            try:
                get_forecast_run(db, upload)
            except ForecastUnavailable:
                pass
    except Exception as error:
        print("Background forecast training failed:", repr(error))
    finally:
        db.close()


def _append_previous_history(db, user, previous, new_upload_id, dataset_id):
    if previous is None or previous.dataset_id == dataset_id or not previous.mapped_path or not os.path.exists(previous.mapped_path):
        return {"status": "skipped", "reason": "No earlier processed sales history was found, so this batch is the full history."}
    generated = db.query(Upload).filter(Upload.id == new_upload_id, Upload.business_id == user.business_id).first()
    if generated is None or not generated.mapped_path:
        return {"status": "skipped", "reason": "The new processed dataset could not be found."}
    old = pd.read_csv(previous.mapped_path)
    new = pd.read_csv(generated.mapped_path)
    old_measure = set(old.get("sales_measure", pd.Series(dtype=str)).dropna().astype(str).str.lower())
    new_measure = set(new.get("sales_measure", pd.Series(dtype=str)).dropna().astype(str).str.lower())
    if old_measure and new_measure and old_measure != new_measure:
        return {"status": "skipped", "reason": f"The earlier history is measured in {', '.join(sorted(old_measure))} and the new data in {', '.join(sorted(new_measure))}; they cannot be combined."}
    for frame in (old, new):
        frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
        frame["store_nbr"] = pd.to_numeric(frame["store_nbr"], errors="coerce")
    starts = new.groupby("store_nbr")["date"].min()
    replace_from = old["store_nbr"].map(starts)
    keep = replace_from.isna() | (old["date"] < replace_from)
    kept = old.loc[keep]
    merged = pd.concat([kept, new], ignore_index=True, sort=False).sort_values(["date", "store_nbr", "family"])
    old_products = set(old["family"].astype(str))
    new_products = set(new["family"].astype(str))
    overlap = len(new_products & old_products) / max(1, len(new_products))
    if overlap < 0.5:
        # The update may identify products by ID while the earlier history uses
        # catalogue names: reuse the earlier batch's catalogue to align them.
        from api.relationship_integration import catalogue_family_lookup_for_batch
        lookup = catalogue_family_lookup_for_batch(db, user, previous.dataset_id)
        if lookup:
            new["family"] = [lookup.get(str(v).strip().casefold(), v) for v in new["family"].astype(str)]
            merged = pd.concat([kept, new], ignore_index=True, sort=False).sort_values(["date", "store_nbr", "family"])
            new_products = set(new["family"].astype(str))
            overlap = len(new_products & old_products) / max(1, len(new_products))
    merged["date"] = merged["date"].dt.strftime("%Y-%m-%d")
    merged.to_csv(generated.mapped_path, index=False)
    generated.rows_accepted = int(len(merged))
    db.commit()
    warning = None
    if overlap < 0.5 and len(new_products) > 3:
        warning = (f"Only {overlap:.0%} of the products in the new upload match earlier product names. "
                   "Check that both uploads identify products the same way (same product ID / catalogue).")
    return {
        "status": "appended", "earlier_rows_kept": int(len(kept)), "new_rows": int(len(new)),
        "combined_rows": int(len(merged)), "history_start": merged["date"].min(), "history_end": merged["date"].max(),
        "product_name_overlap_pct": round(overlap * 100, 1), "warning": warning,
    }


def _process_dataset_impl(dataset_id, user, db):
    batch = (
        db.query(DatasetBatch)
        .filter(
            DatasetBatch.id == dataset_id,
            DatasetBatch.business_id == user.business_id
        )
        .first()
    )

    if not batch:
        raise HTTPException(
            status_code=404,
            detail="Dataset batch not found."
        )

    uploads = (
        db.query(Upload)
        .filter(
            Upload.dataset_id == dataset_id,
            Upload.business_id == user.business_id
        )
        .all()
    )

    # Only original sales-history files are combined.
    sales_uploads = [
        upload for upload in uploads
        if upload.file_role == "sales_history"
        and upload.file_name != "Processed sales dataset"
    ]

    if not sales_uploads:
        # Phase 3: integrate normalized order, line-item and product tables only
        # when the user explicitly approved the corresponding relationships.
        try:
            from api.relationship_integration import (
                integrate_approved_dataset,
                sync_products_inventory_only,
            )
            integrated = integrate_approved_dataset(db, user, batch, uploads)
            if integrated is not None:
                return integrated
            products_only = sync_products_inventory_only(db, user, batch, uploads)
            if products_only is not None:
                return products_only
        except ValueError as integration_error:
            db.rollback()
            raise HTTPException(status_code=422, detail=str(integration_error)) from integration_error
        except HTTPException:
            db.rollback()
            raise
        except Exception as integration_error:
            db.rollback()
            print("Approved relationship integration failed:", repr(integration_error))
            raise HTTPException(status_code=422, detail="Could not safely integrate the approved business relationships. Check the join keys and source data.") from integration_error

        support_uploads = [
            upload for upload in uploads
            if upload.file_role in {"inventory", "pricing"}
            and upload.status == "ready"
            and upload.mapped_path
            and os.path.exists(upload.mapped_path)
        ]
        if not support_uploads:
            raise HTTPException(
                status_code=400,
                detail="No usable sales, inventory, or pricing files were found. Check the detected columns and upload a supported dataset."
            )

        inventory_results = []
        for support_upload in support_uploads:
            try:
                if support_upload.file_role == "inventory":
                    normalized, warning = normalize_inventory_upload(support_upload.mapped_path)
                    if warning:
                        inventory_results.append({"source": support_upload.file_name, "status": "unavailable", "message": warning})
                        continue
                    result = sync_inventory_snapshot(db, user, normalized, source_name=support_upload.file_name)
                else:
                    normalized, warning = normalize_pricing_upload(support_upload.mapped_path)
                    if warning:
                        inventory_results.append({"source": support_upload.file_name, "status": "unavailable", "message": warning})
                        continue
                    result = sync_pricing_snapshot(db, user, normalized, source_name=support_upload.file_name)
                inventory_results.append({"source": support_upload.file_name, "status": "processed", **result})
            except Exception as exc:
                inventory_results.append({"source": support_upload.file_name, "status": "unavailable", "message": str(exc)})
        batch.status = "processed"
        db.commit()
        return {
            "status": "processed",
            "dataset_id": dataset_id,
            "source_files": len(support_uploads),
            "rows_before_aggregation": 0,
            "rows_after_aggregation": 0,
            "inventory_sync": inventory_results,
            "message": "Inventory and/or pricing files were processed. Forecasting is unavailable until sales history is uploaded."
        }

    # Do not process files that have not passed mapping review.
    not_ready = [
        upload.file_name
        for upload in sales_uploads
        if upload.status != "ready"
        or not upload.mapped_path
        or not os.path.exists(upload.mapped_path)
    ]

    if not_ready:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "Some sales files still need mapping or validation. "
                    "Confirm them before processing."
                ),
                "files": not_ready
            }
        )

    frames = []

    from api.relationship_integration import catalogue_product_maps

    catalogue_used = False
    for upload in sales_uploads:
        try:
            df = pd.read_csv(upload.mapped_path)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Could not read mapped file "
                    f"{upload.file_name}: {str(exc)}"
                )
            )

        required = {
            "date",
            "family",
            "store_nbr",
            "sales",
            "sales_measure"
        }

        missing = required - set(df.columns)

        if missing:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": (
                        f"Mapped file {upload.file_name} "
                        "is missing required fields."
                    ),
                    "missing_columns": sorted(missing)
                }
            )

        df["date"] = pd.to_datetime(
            df["date"],
            errors="coerce"
        )

        df["family"] = (
            df["family"]
            .astype("string")
            .str.strip()
        )

        df["store_nbr"] = pd.to_numeric(
            df["store_nbr"],
            errors="coerce"
        )

        df["sales"] = pd.to_numeric(
            df["sales"],
            errors="coerce"
        )

        df["sales_measure"] = (
            df["sales_measure"]
            .astype("string")
            .str.strip()
            .str.lower()
        )

        invalid = (
            df["date"].isna()
            | df["family"].isna()
            | df["family"].eq("")
            | df["store_nbr"].isna()
            | df["sales"].isna()
            | ~df["sales_measure"].isin(["units", "revenue"])
        )

        if invalid.any():
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Mapped file {upload.file_name} contains "
                    f"{int(invalid.sum())} invalid rows."
                )
            )

        # Negative quantities are returns/credit notes. They are kept and
        # netted against same-day sales by the forecasting pipeline.

        if (df["store_nbr"] <= 0).any():
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid store identifiers found in "
                    f"{upload.file_name}."
                )
            )

        df["store_nbr"] = df["store_nbr"].astype(int)

        # Use the product catalogue's identity (product name when unique) when
        # the sales file is linked to it by an approved product relationship, so
        # sales, inventory and supplier records describe the same product.
        try:
            maps = catalogue_product_maps(batch, uploads, upload)
        except Exception as map_error:
            print("Catalogue mapping skipped:", repr(map_error))
            maps = None
        if maps:
            keys = df["family"].astype(str).str.strip().str.casefold()
            if "category" in maps and "product_category" not in df.columns:
                df["product_category"] = keys.map(maps["category"])
            if "pack_size" in maps and "pack_size" not in df.columns:
                df["pack_size"] = keys.map(maps["pack_size"])
            if "unit_cost" in maps and "unit_cost" not in df.columns:
                df["unit_cost"] = keys.map(maps["unit_cost"])
            df["family"] = [maps["family"].get(key, original) for key, original in zip(keys, df["family"].astype(str))]
            catalogue_used = True

        frames.append(df)

    combined = pd.concat(
        frames,
        ignore_index=True,
        sort=False
    )

    # One processed dataset cannot mix units and revenue targets.
    measures = set(
        combined["sales_measure"].dropna().unique()
    )

    if len(measures) != 1:
        raise HTTPException(
            status_code=400,
            detail={
                "message": (
                    "Your sales files contain different sales "
                    "measurements. OptiStock cannot combine units "
                    "and revenue into one forecasting target."
                ),
                "detected_measures": sorted(measures)
            }
        )

    # Sort before aggregation so that last() uses the latest
    # available record for optional snapshot-like fields.
    combined = combined.sort_values("date")

    group_columns = [
        "date",
        "store_nbr",
        "family",
        "sales_measure"
    ]

    aggregation = {
        "sales": lambda values: values.sum(min_count=1)
    }

    # Sum optional revenue without converting all-missing groups to 0.
    if "revenue" in combined.columns:
        aggregation["revenue"] = (
            lambda values: values.sum(min_count=1)
        )

    # Promotion is a daily indicator. Preserve missing values
    # instead of automatically treating them as no promotion.
    if "onpromotion" in combined.columns:
        aggregation["onpromotion"] = "max"

    # These fields are snapshots or business attributes, not
    # quantities to add across duplicate sales rows.
    for column in [
        "current_stock",
        "current_price",
        "unit_cost",
        "lead_time_days",
        "pack_size",
        "supplier_name",
        "product_category"
    ]:
        if column in combined.columns:
            aggregation[column] = "last"

    if "store_source_label" in combined.columns:
        aggregation["store_source_label"] = "first"

    processed = (
        combined
        .groupby(
            group_columns,
            as_index=False,
            dropna=False
        )
        .agg(aggregation)
    )

    if processed.empty:
        raise HTTPException(
            status_code=400,
            detail="No valid sales records remain after processing."
        )

    if "store_source_label" in processed.columns:
        processed = processed.rename(columns={"store_source_label": "store_label"})
    negative_rows = int((combined["sales"] < 0).sum())

    if processed["sales"].isna().any():
        raise HTTPException(
            status_code=400,
            detail="Processed sales contain missing target values."
        )

    processed_path = os.path.join(
        UPLOAD_DIR, user.business_id,
        f"{dataset_id}_processed_sales.csv"
    )
    os.makedirs(os.path.dirname(processed_path), exist_ok=True)

    processed.to_csv(
        processed_path,
        index=False
    )

    # Reuse the existing generated upload for this dataset.
    generated = (
        db.query(Upload)
        .filter(
            Upload.dataset_id == dataset_id,
            Upload.business_id == user.business_id,
            Upload.file_name == "Processed sales dataset"
        )
        .first()
    )

    if generated:
        generated.original_path = processed_path
        generated.mapped_path = processed_path
        generated.status = "ready"
        generated.rows_accepted = len(processed)
        generated.file_role = "sales_history"
        generated.detected_columns = json.dumps(
            list(processed.columns)
        )
    else:
        generated = Upload(
            id=str(uuid.uuid4()),
            business_id=user.business_id,
            user_id=user.id,
            file_name="Processed sales dataset",
            country_code=batch.country_code,
            city=batch.city or "Multiple",
            original_path=processed_path,
            mapped_path=processed_path,
            status="ready",
            rows_accepted=len(processed),
            dataset_id=dataset_id,
            file_role="sales_history",
            detected_columns=json.dumps(
                list(processed.columns)
            )
        )
        db.add(generated)

    batch.status = "processed"

    try:
        db.commit()
        db.refresh(generated)
    except Exception as save_error:
        db.rollback()
        print("Processed dataset save failed:", repr(save_error))
        raise HTTPException(
            status_code=500,
            detail="Could not save the processed dataset."
        )

    # Synchronize stock snapshots only after sales processing has succeeded.
    # Inventory errors are reported as warnings and do not discard valid sales history.
    inventory_sync = []
    try:
        if "current_stock" in processed.columns:
            result = sync_inventory_snapshot(
                db, user, processed, source_name="processed sales history"
            )
            inventory_sync.append({"source": "sales_history", **result})

        has_catalogue = any(u.file_role == "products" for u in uploads)
        for support_upload in uploads:
            if support_upload.file_role not in {"inventory", "pricing"} or not support_upload.mapped_path:
                continue
            if has_catalogue and support_upload.file_role == "inventory":
                # Synchronized below through the approved catalogue relationship,
                # using the same product identity as the sales history.
                continue
            try:
                if support_upload.file_role == "inventory":
                    normalized, warning = normalize_inventory_upload(support_upload.mapped_path)
                    if warning:
                        inventory_sync.append({"source": support_upload.file_name, "synced": 0, "message": warning})
                        continue
                    result = sync_inventory_snapshot(
                        db, user, normalized, source_name=support_upload.file_name
                    )
                else:
                    normalized, warning = normalize_pricing_upload(support_upload.mapped_path)
                    if warning:
                        inventory_sync.append({"source": support_upload.file_name, "updated": 0, "message": warning})
                        continue
                    result = sync_pricing_snapshot(
                        db, user, normalized, source_name=support_upload.file_name
                    )
                inventory_sync.append({"source": support_upload.file_name, **result})
            except Exception as inventory_error:
                inventory_sync.append({
                    "source": support_upload.file_name,
                    "synced": 0,
                    "message": str(inventory_error)
                })
        db.commit()
    except Exception as inventory_error:
        db.rollback()
        inventory_sync.append({
            "source": "inventory_sync",
            "synced": 0,
            "message": str(inventory_error)
        })

    supplier_sync = None
    try:
        # Products/suppliers are independent source tables and must still
        # populate inventory and supplier workspaces when a direct sales file
        # is uploaded in the same dataset.
        from api.relationship_integration import sync_products_inventory_only
        product_result = sync_products_inventory_only(db, user, batch, uploads)
        if product_result:
            inventory_sync.extend(product_result.get("inventory_sync", []))
            supplier_sync = product_result.get("supplier_sync")
    except Exception as product_error:
        db.rollback()
        inventory_sync.append({
            "source": "products_and_suppliers",
            "synced": 0,
            "message": str(product_error),
        })

    return {
        "status": "processed",
        "dataset_id": dataset_id,
        "processed_upload_id": generated.id,
        "sales_measure": next(iter(measures)),
        "source_files": len(sales_uploads),
        "rows_before_aggregation": len(combined),
        "rows_after_aggregation": len(processed),
        "date_range": {
            "start": processed["date"].min().strftime("%Y-%m-%d"),
            "end": processed["date"].max().strftime("%Y-%m-%d")
        },
        "inventory_sync": inventory_sync,
        "supplier_sync": supplier_sync,
        "return_rows": negative_rows,
        "message": (
            "Sales files were combined and validated successfully. "
            "The forecasting model can now use this processed dataset."
        )
    }


# --------------------------------------------------
# UPLOAD HISTORY
# --------------------------------------------------

@router.get("/uploads")
def upload_history(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    records = (
        db.query(Upload)
        .filter(Upload.business_id == user.business_id)
        .order_by(Upload.created_at.desc())
        .all()
    )

    current = ready_upload(db, user)
    return [
        {
            "upload_id": item.id,
            "dataset_id": item.dataset_id,
            "file_name": item.file_name,
            "file_role": item.file_role,
            "status": item.status,
            "rows_accepted": item.rows_accepted,
            "is_active_sales_history": bool(current and current.id == item.id),
            "created_at": item.created_at.isoformat()
        }
        for item in records
    ]


# --------------------------------------------------
# BUSINESS DASHBOARD SUMMARY
# --------------------------------------------------

def _sales_frame(upload):
    """Processed sales rows for one business upload with parsed types."""
    df = read_business_data(upload)
    if df.empty or not {"date", "store_nbr", "family", "sales"}.issubset(df.columns):
        return pd.DataFrame(columns=["date", "store_nbr", "family", "sales"])
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["store_nbr"] = pd.to_numeric(df["store_nbr"], errors="coerce")
    df["sales"] = pd.to_numeric(df["sales"], errors="coerce")
    df["family"] = df["family"].astype(str).str.strip()
    return df.dropna(subset=["date", "store_nbr", "sales"]).assign(store_nbr=lambda f: f["store_nbr"].astype(int))


STALE_DATA_DAYS = 14


def data_freshness(last_date):
    """How old the newest sales record is compared with today (UTC)."""
    if last_date is None or pd.isna(last_date):
        return None
    last = pd.Timestamp(last_date).normalize()
    today = pd.Timestamp(datetime.now(timezone.utc).date())
    age = int((today - last).days)
    stale = age > STALE_DATA_DAYS
    return {
        "latest_record_date": last.strftime("%Y-%m-%d"),
        "today": today.strftime("%Y-%m-%d"),
        "days_since_latest_record": age,
        "is_stale": stale,
        # Any gap of more than a day: the coming days are best forecast from today.
        "forecast_from_today_recommended": age > 1,
        "message": (
            f"Your latest sales record is from {last.strftime('%d %b %Y')} ({age} days ago). "
            "Forecasts continue from that date, not from today; upload newer sales to forecast the coming days."
            if stale else None
        ),
    }


def _store_labels(df):
    if "store_label" not in df.columns:
        return {}
    labels = df.dropna(subset=["store_label"]).drop_duplicates("store_nbr")
    return {int(row.store_nbr): str(row.store_label) for row in labels.itertuples(index=False)}


@router.get("/business/dashboard")
def business_dashboard(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    upload = ready_upload(db, user)
    inventory = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).all()
    df = _sales_frame(upload) if upload else pd.DataFrame()
    has_sales = not df.empty
    measure = None
    if has_sales and "sales_measure" in df.columns:
        values = df["sales_measure"].dropna().astype(str).str.lower().unique().tolist()
        measure = values[0] if len(values) == 1 else None
    recent = None
    if has_sales:
        last = df["date"].max()
        window = df[df["date"] > last - pd.Timedelta(days=28)]
        recent = round(float(window["sales"].sum()), 2)
    return {
        "business_id": user.business_id,
        "upload_id": upload.id if upload else None,
        "source": "business_upload" if upload else ("business_inventory" if inventory else "no_business_data"),
        "sales_available": has_sales,
        "sales_measure": measure,
        "total_sales": round(float(df["sales"].sum()), 2) if has_sales else None,
        "sales_last_28_days": recent,
        "average_daily_sales": round(float(df.groupby("date")["sales"].sum().mean()), 2) if has_sales else None,
        "total_rows": int(len(df)),
        "stores": int(df["store_nbr"].nunique()) if has_sales else len({item.store_nbr for item in inventory}),
        "products": int(df["family"].nunique()) if has_sales else len({item.family for item in inventory}),
        "inventory_items": len(inventory),
        "inventory_units": round(float(sum(float(item.current_stock or 0) for item in inventory)), 2),
        "inventory_value_at_cost": (
            round(float(sum(float(item.current_stock or 0) * float(item.unit_cost) for item in inventory if item.unit_cost)), 2)
            if any(item.unit_cost for item in inventory) else None
        ),
        "date_min": df["date"].min().strftime("%Y-%m-%d") if has_sales else None,
        "date_max": df["date"].max().strftime("%Y-%m-%d") if has_sales else None,
        "freshness": data_freshness(df["date"].max()) if has_sales else None,
        "message": None if has_sales else "Inventory workspace is ready. Sales forecasting and demand-based analysis become available after valid dated sales history is uploaded.",
    }


# --------------------------------------------------
# BUSINESS-SPECIFIC ML FORECAST
# --------------------------------------------------


@router.get("/business/filters")
def business_filters(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    """Return store/product/date filters from the authenticated business upload."""
    upload = ready_upload(db, user)
    inventory = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).order_by(Inventory.store_nbr, Inventory.family).all()
    if not upload:
        # Never sample data: only this business's own inventory, if any.
        store_ids = sorted({item.store_nbr for item in inventory})
        return {
            "source": "business_inventory" if inventory else "no_business_data",
            "upload_id": None,
            "stores": [
                {"store_nbr": number, "label": f"Store {number}", "city": "", "state": "", "type": "", "cluster": None}
                for number in store_ids
            ],
            "families": sorted({item.family for item in inventory}),
            "date_min": None,
            "date_max": None,
            "default_store_nbr": store_ids[0] if store_ids else None,
            "default_family": inventory[0].family if inventory else None,
        }

    data = _sales_frame(upload)
    labels = _store_labels(data)
    volume = data.groupby(["store_nbr", "family"])["sales"].sum().sort_values(ascending=False)
    store_volume = data.groupby("store_nbr")["sales"].sum().sort_values(ascending=False)
    stores = [
        {
            "store_nbr": int(store_nbr),
            "label": labels.get(int(store_nbr)) or f"Store {int(store_nbr)}",
            "city": "", "state": "", "type": "", "cluster": None,
        }
        for store_nbr in store_volume.index
    ]
    top = volume.index[0] if len(volume) else (None, None)
    families_by_store = {
        str(int(store)): sorted(group.astype(str).unique().tolist())
        for store, group in data.groupby("store_nbr")["family"]
    }
    return {
        "families_by_store": families_by_store,
        "source": "business_upload",
        "upload_id": upload.id,
        "stores": stores,
        "families": sorted(data["family"].dropna().astype(str).unique().tolist()),
        "date_min": data["date"].min().strftime("%Y-%m-%d") if not data.empty else None,
        "date_max": data["date"].max().strftime("%Y-%m-%d") if not data.empty else None,
        "default_store_nbr": int(top[0]) if top[0] is not None else None,
        "default_family": str(top[1]) if top[1] is not None else None,
    }


@router.get("/business/forecast")
def business_forecast(
    horizon: int = 7,
    store_nbr: int | None = None,
    family: str | None = None,
    history_days: int = 120,
    start: str = "last_record",
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    """Forecast for the whole business, one store, one product or one series.

    start=last_record (default): the window begins the day after the newest
    sales record (the same period accuracy is measured on).
    start=today: the window begins today; days between the last record and
    today are returned separately as `gap_points` (model estimates, not data).

    Uses the shared forecast run (one trained HistGradientBoostingRegressor per
    processed dataset), so this page agrees with Inventory, Reorder, What-If
    and Performance.
    """
    from api.forecast_service import (
        ForecastUnavailable, confidence_from_wape, evaluation_frame,
        forecast_frame, get_forecast_run, metrics_for, forecast_coverage, today as today_utc,
    )
    from src.forecasting.business import MAX_FORECAST_HORIZON, MODEL_HORIZON

    if horizon < 1 or horizon > MAX_FORECAST_HORIZON:
        fail(422, f"horizon must be between 1 and {MAX_FORECAST_HORIZON} days.")
    start = (start or "last_record").strip().lower()
    if start not in {"last_record", "today"}:
        fail(422, "start must be 'last_record' or 'today'.")
    upload = ready_upload(db, user)
    if not upload:
        fail(422, "No validated sales history is available. Upload and process sales data before requesting a forecast.")

    sales = _sales_frame(upload)
    selected = sales
    if store_nbr is not None:
        selected = selected[selected["store_nbr"] == int(store_nbr)]
    if family:
        selected = selected[selected["family"] == str(family)]
    if selected.empty:
        fail(404, "No validated sales history exists for this store and product combination.")

    try:
        run = get_forecast_run(db, upload)
    except ForecastUnavailable as error:
        fail(422, str(error))

    first_day, last_day = forecast_coverage(run)
    window_start = first_day
    gap_frame = None
    if start == "today" and first_day is not None:
        now = today_utc()
        if now > first_day:
            if now + pd.Timedelta(days=horizon - 1) > last_day:
                fail(422, (
                    f"Your newest sales record is from {(first_day - pd.Timedelta(days=1)).date()}. Forecasting from today "
                    f"needs more than {int((last_day - first_day).days) + 1} days ahead, which is beyond what OptiStock "
                    "forecasts reliably. Upload newer sales (Upload data → add to existing history) or forecast from the last record."
                ))
            window_start = now
            gap_frame = forecast_frame(run, None, store_nbr, family)
            gap_frame = gap_frame[gap_frame["date"] < now]
    points_frame = forecast_frame(run, horizon, store_nbr, family, start=window_start)
    if points_frame.empty:
        fail(404, "The model produced no forecast for this selection (the product may have no recent sales history).")
    def combine(frame):
        """Sum series per day. Band half-widths combine as independent errors
        (square root of the sum of squares) instead of adding every series'
        worst case, which would make a business-wide band meaninglessly wide."""
        frame = frame.copy()
        frame["low_sq"] = (frame["predicted_sales"] - frame["lower_bound"]).clip(lower=0) ** 2
        frame["high_sq"] = (frame["upper_bound"] - frame["predicted_sales"]).clip(lower=0) ** 2
        daily_sum = frame.groupby("date", as_index=False)[["predicted_sales", "baseline_sales", "low_sq", "high_sq"]].sum()
        daily_sum["lower_bound"] = (daily_sum["predicted_sales"] - np.sqrt(daily_sum["low_sq"])).clip(lower=0)
        daily_sum["upper_bound"] = daily_sum["predicted_sales"] + np.sqrt(daily_sum["high_sq"])
        return daily_sum[["date", "predicted_sales", "baseline_sales", "lower_bound", "upper_bound"]]

    points_frame = combine(points_frame)
    if gap_frame is not None and not gap_frame.empty:
        gap_frame = combine(gap_frame)
    evaluation = evaluation_frame(run, store_nbr, family)
    metrics = metrics_for(evaluation)
    series_count = int(selected.groupby(["store_nbr", "family"]).ngroups)

    daily = selected.groupby("date")["sales"].sum()
    daily = daily.reindex(pd.date_range(daily.index.min(), sales["date"].max(), freq="D"), fill_value=0.0)
    if history_days and history_days > 0:
        daily = daily.iloc[-int(history_days):]

    measure = run.get("sales_measure") or "units"
    # The shared run is built for 28 days; describe only the requested horizon.
    warnings = [w for w in (run.get("warnings") or []) if not str(w).startswith("Days ")]
    if horizon > MODEL_HORIZON:
        warnings.append(
            f"Days {MODEL_HORIZON + 1}-{horizon} are beyond the {MODEL_HORIZON}-day window the model was "
            "evaluated on; treat them as indicative."
        )
    low_volume = float(evaluation["actual_sales"].sum()) < 20 if not evaluation.empty else True
    if low_volume:
        warnings.append("This selection sold very little during the evaluation window, so its forecast is less reliable.")
    if series_count > 1:
        warnings.append(f"Values are the sum of {series_count} store/product series; the band combines their individual errors assuming they are independent.")
    freshness = data_freshness(sales["date"].max())
    if freshness and freshness["is_stale"] and start == "last_record":
        warnings.insert(0, freshness["message"])
    if start == "today" and gap_frame is not None and not gap_frame.empty:
        warnings.insert(0, (
            f"Forecast starts today. Your sales records end on {(first_day - pd.Timedelta(days=1)).date()}, so the "
            f"{len(gap_frame)} days in between are model estimates, not recorded sales. Accuracy was measured only "
            "for the 16 days right after the last record."
        ))

    return {
        "source": "business_upload",
        "upload_id": upload.id,
        "run_id": run.get("run_id"),
        "generated_at": run.get("generated_at"),
        "store_nbr": store_nbr,
        "family": family,
        "series_count": series_count,
        "horizon_days": int(horizon),
        "model_horizon_days": MODEL_HORIZON,
        "sales_measure": measure,
        "model": run.get("model"),
        "model_name": run.get("model"),
        "features_used": run.get("features_used", []),
        "confidence_level": confidence_from_wape(metrics.get("wape")),
        "low_data_warning": bool(low_volume or horizon > MODEL_HORIZON or (freshness and freshness["is_stale"])),
        "freshness": freshness,
        "data_warning_message": " ".join(warnings) if warnings else None,
        "warnings": warnings,
        "history": [
            {"date": day.strftime("%Y-%m-%d"), "actual_sales": round(float(value), 2)}
            for day, value in daily.items()
        ],
        "start": start,
        "forecast_start": points_frame["date"].min().strftime("%Y-%m-%d"),
        "last_record_date": (first_day - pd.Timedelta(days=1)).strftime("%Y-%m-%d") if first_day is not None else None,
        "points": [
            {
                "date": row.date.strftime("%Y-%m-%d"),
                "forecast_sales": round(float(row.predicted_sales), 2),
                "baseline_sales": round(float(row.baseline_sales), 2),
                "lower_bound": round(float(row.lower_bound), 2),
                "upper_bound": round(float(row.upper_bound), 2),
            }
            for row in points_frame.itertuples(index=False)
        ],
        "gap_points": [
            {"date": row.date.strftime("%Y-%m-%d"), "forecast_sales": round(float(row.predicted_sales), 2),
             "lower_bound": round(float(row.lower_bound), 2), "upper_bound": round(float(row.upper_bound), 2)}
            for row in (gap_frame.itertuples(index=False) if gap_frame is not None and not gap_frame.empty else [])
        ],
        "total_forecast": round(float(points_frame["predicted_sales"].sum()), 2),
        "metrics": metrics,
        "evaluation": run.get("evaluation", {}),
        "data_quality": run.get("data_quality", {}),
        "assumptions": run.get("assumptions", []),
        "holidays_in_window": [],
    }


# --------------------------------------------------
# INVENTORY SNAPSHOTS
# --------------------------------------------------

class InventoryBody(BaseModel):
    store_nbr: int = Field(ge=1)
    family: str = Field(min_length=1, max_length=150)
    current_stock: float = Field(ge=0)
    unit_cost: float | None = Field(default=None, ge=0)
    selling_price: float | None = Field(default=None, ge=0)
    lead_time_days: int | None = Field(default=None, ge=1, le=365)
    pack_size: float | None = Field(default=None, gt=0)
    supplier_name: str | None = Field(default=None, max_length=150)


@router.post("/business/inventory")
def save_inventory(
    body: InventoryBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_writer(user, "upload or change business data")
    if body.current_stock < 0:
        fail(422, "Stock cannot be negative.")

    item = db.query(Inventory).filter(
        Inventory.business_id == user.business_id,
        Inventory.store_nbr == body.store_nbr,
        Inventory.family == body.family
    ).first()

    if item:
        previous_stock = float(item.current_stock or 0)
        item.current_stock = body.current_stock
        stock_delta = float(body.current_stock) - previous_stock
        if abs(stock_delta) > 1e-9:
            db.add(StockMovement(
                id=str(uuid.uuid4()),
                business_id=user.business_id,
                inventory_id=item.id,
                movement_type="stock_in" if stock_delta > 0 else "stock_out",
                quantity=abs(stock_delta),
                note="Stock quantity changed through manual inventory update."
            ))
        if body.unit_cost is not None:
            item.unit_cost = body.unit_cost
        if body.selling_price is not None:
            item.selling_price = body.selling_price
        if body.lead_time_days is not None:
            item.lead_time_days = body.lead_time_days
        if body.pack_size is not None:
            item.pack_size = body.pack_size
        if body.supplier_name is not None:
            item.supplier_name = body.supplier_name.strip() or None
        item.updated_at = datetime.utcnow()

    else:
        item = Inventory(
            id=str(uuid.uuid4()),
            business_id=user.business_id,
            store_nbr=body.store_nbr,
            family=body.family,
            current_stock=body.current_stock,
            unit_cost=body.unit_cost or 0,
            selling_price=body.selling_price or 0,
            lead_time_days=body.lead_time_days,
            pack_size=body.pack_size,
            supplier_name=body.supplier_name.strip() if body.supplier_name else None
        )

        db.add(item)
        if body.current_stock > 0:
            db.add(StockMovement(
                id=str(uuid.uuid4()),
                business_id=user.business_id,
                inventory_id=item.id,
                movement_type="stock_in",
                quantity=body.current_stock,
                note="Initial stock entered through manual inventory setup."
            ))

    db.commit()

    return {
        "status": "saved",
        "inventory_id": item.id,
        "current_stock": item.current_stock
    }


@router.get("/business/inventory")
def list_inventory(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    items = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).all()

    return [
        {
            "id": item.id,
            "store_nbr": item.store_nbr,
            "family": item.family,
            "current_stock": item.current_stock,
            "unit_cost": item.unit_cost,
            "selling_price": item.selling_price,
            "lead_time_days": item.lead_time_days,
            "pack_size": item.pack_size,
            "minimum_order_quantity": item.minimum_order_quantity,
            "supplier_name": item.supplier_name,
            "updated_at": item.updated_at.isoformat() if item.updated_at else None
        }
        for item in items
    ]


# --------------------------------------------------
# STOCK MOVEMENTS
# --------------------------------------------------

class MovementBody(BaseModel):
    inventory_id: str
    movement_type: str
    quantity: float
    note: str = ""


@router.post("/business/stock-movement")
def stock_movement(
    body: MovementBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    require_writer(user, "upload or change business data")
    item = db.query(Inventory).filter(
        Inventory.id == body.inventory_id,
        Inventory.business_id == user.business_id
    ).first()

    if not item:
        fail(404, "Inventory item not found.")

    if body.quantity <= 0:
        fail(422, "Quantity must be positive.")

    movement_type = body.movement_type.lower()

    if movement_type not in ["stock_in", "stock_out", "adjustment"]:
        fail(422, "Invalid movement type.")

    if movement_type == "stock_in":
        item.current_stock += body.quantity

    elif movement_type == "stock_out":
        if item.current_stock < body.quantity:
            fail(422, "Insufficient stock.")

        item.current_stock -= body.quantity

    else:
        item.current_stock = body.quantity

    movement = StockMovement(
        id=str(uuid.uuid4()),
        business_id=user.business_id,
        inventory_id=item.id,
        movement_type=movement_type,
        quantity=body.quantity,
        note=body.note
    )

    db.add(movement)
    item.updated_at = datetime.utcnow()
    db.commit()

    return {
        "status": "success",
        "new_stock": item.current_stock
    }


@router.get("/business/stock-movements")
def movement_history(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    movements = db.query(StockMovement).filter(
        StockMovement.business_id == user.business_id
    ).order_by(StockMovement.created_at.desc()).all()

    return [
        {
            "id": item.id,
            "inventory_id": item.inventory_id,
            "movement_type": item.movement_type,
            "quantity": item.quantity,
            "note": item.note,
            "created_at": item.created_at.isoformat()
        }
        for item in movements
    ]
