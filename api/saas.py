import json
import io
import os
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone

import jwt
import numpy as np
import pandas as pd
from src.forecasting.business import forecast_business

from fastapi import (
    APIRouter, Depends, File, Form,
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
# CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"

DATA_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(exist_ok=True)

DATABASE_URL = f"sqlite:///{DATA_DIR / 'optistock.db'}"

SECRET_KEY = os.getenv(
    "OPTISTOCK_SECRET_KEY",
    "LOCAL-ONLY-CHANGE-THIS-SECRET"
)

ALGORITHM = "HS256"
TOKEN_MINUTES = 1440

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False}
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False
)

Base = declarative_base()
router = APIRouter(prefix="/api")

password_hash = PasswordHash.recommended()
security = HTTPBearer(auto_error=False)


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

# Safely update existing databases without deleting business data.
with engine.begin() as connection:
    upload_columns = {
        row[1]
        for row in connection.exec_driver_sql(
            "PRAGMA table_info(uploads)"
        ).fetchall()
    }

    if "rows_accepted" not in upload_columns:
        connection.exec_driver_sql(
            "ALTER TABLE uploads ADD COLUMN rows_accepted INTEGER NOT NULL DEFAULT 0"
        )

    if "dataset_id" not in upload_columns:
        connection.exec_driver_sql(
            "ALTER TABLE uploads ADD COLUMN dataset_id VARCHAR"
        )

    if "file_role" not in upload_columns:
        connection.exec_driver_sql(
            "ALTER TABLE uploads "
            "ADD COLUMN file_role VARCHAR(30) NOT NULL DEFAULT 'unknown'"
        )

    if "detected_columns" not in upload_columns:
        connection.exec_driver_sql(
            "ALTER TABLE uploads ADD COLUMN detected_columns TEXT"
        )

    inventory_columns = {
        row[1]
        for row in connection.exec_driver_sql(
            "PRAGMA table_info(inventory)"
        ).fetchall()
    }
    if "lead_time_days" not in inventory_columns:
        connection.exec_driver_sql(
            "ALTER TABLE inventory ADD COLUMN lead_time_days INTEGER"
        )
    if "pack_size" not in inventory_columns:
        connection.exec_driver_sql(
            "ALTER TABLE inventory ADD COLUMN pack_size FLOAT"
        )
    if "minimum_order_quantity" not in inventory_columns:
        connection.exec_driver_sql(
            "ALTER TABLE inventory ADD COLUMN minimum_order_quantity FLOAT"
        )
    if "supplier_name" not in inventory_columns:
        connection.exec_driver_sql(
            "ALTER TABLE inventory ADD COLUMN supplier_name VARCHAR(150)"
        )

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
        "role": user.role,
        "iat": now,
        "exp": now + timedelta(minutes=TOKEN_MINUTES)
    }

    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def user_response(user, business):
    return {
        "id": user.id,
        "business_id": user.business_id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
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

    return user





def ready_upload(db, user):
    """
    Return the latest successfully processed sales dataset
    belonging to the authenticated business.

    Never fall back to an unprocessed source CSV.
    """

    return (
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
        .first()
    )





def read_business_data(upload):
    if not upload or not upload.mapped_path:
        fail(404, "No validated business data found.")

    try:
        return pd.read_csv(upload.mapped_path)
    except Exception:
        fail(500, "Could not read business data.")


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
        if "minimum_order_quantity" in stock_data.columns and pd.notna(row.get("minimum_order_quantity")):
            minimum = float(row["minimum_order_quantity"])
            if minimum <= 0:
                fail(422, "minimum_order_quantity must be greater than zero.")
            item.minimum_order_quantity = minimum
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

    if len(content) > 200 * 1024 * 1024:
        fail(413, "File exceeds the 200 MB limit.")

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
    if not files:
        fail(400, "Please select at least one file.")

    country_code = country_code.strip().upper()
    city = (city or "").strip()

    if len(country_code) != 2:
        fail(422, "Select a valid country.")

    if len(files) > 50:
        fail(413, "You can upload a maximum of 50 files at once.")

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

            if total_size > 500 * 1024 * 1024:
                fail(413, "The total folder upload exceeds 500 MB.")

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

    if (result["sales"] < 0).any():
        raise ValueError(
            "Negative sales values were found. "
            "Please review the uploaded file."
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
                UPLOAD_DIR,
                f"{upload.id}_mapped.csv"
            )

            os.makedirs(UPLOAD_DIR, exist_ok=True)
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
        os.makedirs(UPLOAD_DIR, exist_ok=True)

        mapped_path = os.path.join(
            UPLOAD_DIR,
            f"{upload.id}_mapped.csv"
        )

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

        if (df["sales"] < 0).any():
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Negative sales values found in "
                    f"{upload.file_name}."
                )
            )

        if (df["store_nbr"] <= 0).any():
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid store identifiers found in "
                    f"{upload.file_name}."
                )
            )

        df["store_nbr"] = df["store_nbr"].astype(int)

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

    if processed["sales"].isna().any():
        raise HTTPException(
            status_code=400,
            detail="Processed sales contain missing target values."
        )

    os.makedirs(UPLOAD_DIR, exist_ok=True)

    processed_path = os.path.join(
        UPLOAD_DIR,
        f"{dataset_id}_processed_sales.csv"
    )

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
            city=batch.city,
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
    except Exception:
        db.rollback()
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

        for support_upload in uploads:
            if support_upload.file_role not in {"inventory", "pricing"} or not support_upload.mapped_path:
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

    return [
        {
            "upload_id": item.id,
            "file_name": item.file_name,
            "status": item.status,
            "rows_accepted": item.rows_accepted,
            "created_at": item.created_at.isoformat()
        }
        for item in records
    ]


# --------------------------------------------------
# BUSINESS DASHBOARD SUMMARY
# --------------------------------------------------

@router.get("/business/dashboard")
def business_dashboard(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    upload = ready_upload(db, user)
    inventory = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).all()
    df = read_business_data(upload) if upload else pd.DataFrame()
    has_sales = not df.empty and {"sales", "date", "store_nbr", "family"}.issubset(df.columns)
    return {
        "business_id": user.business_id,
        "upload_id": upload.id if upload else None,
        "source": "business_upload" if upload else "business_inventory",
        "sales_available": has_sales,
        "total_sales": round(float(pd.to_numeric(df["sales"], errors="coerce").fillna(0).sum()), 2) if has_sales else None,
        "average_daily_record_sales": round(float(pd.to_numeric(df["sales"], errors="coerce").mean()), 2) if has_sales else None,
        "total_rows": len(df) if has_sales else 0,
        "stores": int(df["store_nbr"].nunique()) if has_sales else len({item.store_nbr for item in inventory}),
        "products": int(df["family"].nunique()) if has_sales else len({item.family for item in inventory}),
        "inventory_items": len(inventory),
        "date_min": str(pd.to_datetime(df["date"], errors="coerce").min().date()) if has_sales and pd.to_datetime(df["date"], errors="coerce").notna().any() else None,
        "date_max": str(pd.to_datetime(df["date"], errors="coerce").max().date()) if has_sales and pd.to_datetime(df["date"], errors="coerce").notna().any() else None,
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
    if not upload:
        # The Upload page is available before a dataset exists. Return only
        # manually entered inventory filters, if any; never sample data.
        inventory = db.query(Inventory).filter(
            Inventory.business_id == user.business_id
        ).order_by(Inventory.store_nbr, Inventory.family).all()
        store_ids = sorted({item.store_nbr for item in inventory})
        return {
            "source": "business_inventory" if inventory else "no_business_data",
            "upload_id": None,
            "stores": [
                {"store_nbr": number, "city": "", "state": "", "type": "", "cluster": None}
                for number in store_ids
            ],
            "families": sorted({item.family for item in inventory}),
            "date_min": None,
            "date_max": None
        }

    data = read_business_data(upload)
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    stores = []
    for store_nbr in sorted(pd.to_numeric(data["store_nbr"], errors="coerce").dropna().astype(int).unique()):
        stores.append({
            "store_nbr": int(store_nbr),
            "city": upload.city or "",
            "state": "",
            "type": "",
            "cluster": None
        })
    return {
        "source": "business_upload",
        "upload_id": upload.id,
        "stores": stores,
        "families": sorted(data["family"].dropna().astype(str).str.strip().unique().tolist()),
        "date_min": data["date"].min().strftime("%Y-%m-%d") if data["date"].notna().any() else None,
        "date_max": data["date"].max().strftime("%Y-%m-%d") if data["date"].notna().any() else None
    }


@router.get("/business/forecast")
def business_forecast(
    horizon: int = 7,
    store_nbr: int | None = None,
    family: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    upload = ready_upload(db, user)
    if not upload:
        fail(422, "No validated sales history is available. Upload and process sales data before requesting a forecast.")
    df = read_business_data(upload)
    support_data = read_supporting_files(db, upload, user)
    measures = set(df["sales_measure"].dropna().astype(str).str.strip().str.lower()) if "sales_measure" in df.columns else set()
    sales_measure = next(iter(measures)) if len(measures) == 1 else "business_sales"
    selected_data = df.copy()
    if store_nbr is not None:
        selected_data = selected_data[pd.to_numeric(selected_data["store_nbr"], errors="coerce") == int(store_nbr)]
    if family:
        selected_data = selected_data[selected_data["family"].astype(str) == str(family)]
    if selected_data.empty:
        fail(404, "No validated sales history exists for the selected business, store and product.")
    try:
        result = forecast_business(selected_data, horizon)
    except ValueError as error:
        fail(422, str(error))
    except Exception as error:
        print("Business ML forecast error:", repr(error))
        fail(500, "The ML forecasting process failed.")

    forecast_rows = result.get("forecast", [])
    if not forecast_rows:
        fail(404, "No forecast exists for this business, store and product selection.")

    history = selected_data.copy()
    history["date"] = pd.to_datetime(history["date"], errors="coerce")
    history["sales"] = pd.to_numeric(history["sales"], errors="coerce")
    history = history.dropna(subset=["date", "sales"]).groupby("date", as_index=False)["sales"].sum().sort_values("date")

    points = [{
        "date": row["date"],
        "forecast_sales": row["predicted_sales"],
        "baseline_sales": row.get("baseline_sales"),
        "lower_bound": None,
        "upper_bound": None,
    } for row in forecast_rows]
    evaluation = result.get("evaluation", {})
    return {
        **result,
        "source": "business_upload",
        "upload_id": upload.id,
        "store_nbr": store_nbr,
        "family": family,
        "horizon_days": horizon,
        "sales_measure": sales_measure,
        "model_name": result.get("model", "HistGradientBoostingRegressor"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "history": [{"date": row.date.strftime("%Y-%m-%d"), "actual_sales": round(float(row.sales), 2)} for row in history.itertuples(index=False)],
        "points": points,
        "metrics": {
            "mae": evaluation.get("mae"), "wape": evaluation.get("wape"),
            "baseline_mae": evaluation.get("baseline_mae"), "baseline_wape": evaluation.get("baseline_wape"),
            "improvement_pct": evaluation.get("improvement_pct"),
        },
        "holidays_in_window": [],
        "confidence_level": None,
        "low_data_warning": False,
        "supporting_files": {role: {"loaded": data is not None, "rows": len(data) if data is not None else 0} for role, data in support_data.items()},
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
            unit_cost=body.unit_cost,
            selling_price=body.selling_price,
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
