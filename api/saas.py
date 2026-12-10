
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


class Inventory(Base):
    __tablename__ = "inventory"

    id = Column(String, primary_key=True)
    business_id = Column(
        String, ForeignKey("businesses.id"), nullable=False, index=True
    )
    store_nbr = Column(Integer, nullable=False)
    family = Column(String(150), nullable=False)
    current_stock = Column(Float, default=0)
    unit_cost = Column(Float, default=0)
    selling_price = Column(Float, default=0)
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
            "ALTER TABLE uploads "
            "ADD COLUMN rows_accepted INTEGER NOT NULL DEFAULT 0"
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
    return (
        db.query(Upload)
        .filter(
            Upload.business_id == user.business_id,
            Upload.status == "ready"
        )
        .order_by(Upload.created_at.desc())
        .first()
    )


def read_business_data(upload):
    if not upload or not upload.mapped_path:
        fail(404, "No validated business data found.")

    try:
        return pd.read_csv(upload.mapped_path)
    except Exception:
        fail(500, "Could not read business data.")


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
                "cities": [
                    "Mumbai", "Thane", "Navi Mumbai", "Pune",
                    "Delhi", "Bengaluru", "Hyderabad", "Chennai",
                    "Kolkata", "Ahmedabad"
                ]
            },
            {
                "country_code": "CN",
                "country_name": "China",
                "cities": [
                    "Beijing", "Shanghai", "Guangzhou", "Shenzhen",
                    "Chengdu", "Chongqing", "Hangzhou", "Wuhan",
                    "Xi'an", "Nanjing", "Tianjin", "Suzhou"
                ]
            },
            {
                "country_code": "JP",
                "country_name": "Japan",
                "cities": [
                    "Tokyo", "Osaka", "Kyoto", "Yokohama",
                    "Nagoya", "Sapporo", "Fukuoka", "Kobe",
                    "Hiroshima", "Sendai"
                ]
            },
            {
                "country_code": "US",
                "country_name": "United States",
                "cities": [
                    "New York", "Los Angeles", "Chicago",
                    "Houston", "San Francisco"
                ]
            },
            {
                "country_code": "GB",
                "country_name": "United Kingdom",
                "cities": [
                    "London", "Manchester", "Birmingham", "Liverpool"
                ]
            },
            {
                "country_code": "CA",
                "country_name": "Canada",
                "cities": [
                    "Toronto", "Vancouver", "Montreal", "Ottawa"
                ]
            },
            {
                "country_code": "AU",
                "country_name": "Australia",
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

    folder = UPLOAD_DIR / user.business_id
    folder.mkdir(parents=True, exist_ok=True)

    safe_extension = extension
    original_path = folder / f"{upload_id}_original{safe_extension}"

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

    record = Upload(
        id=upload_id,
        business_id=user.business_id,
        user_id=user.id,
        file_name=Path(file.filename).name,
        country_code=country_code,
        city=city or "Multiple",
        original_path=str(original_path),
        status="uploaded"
    )

    db.add(record)
    db.commit()

    date_min = None
    date_max = None

    if "date" in df.columns:
        dates = pd.to_datetime(
            df["date"], errors="coerce"
        ).dropna()

        if not dates.empty:
            date_min = dates.min().strftime("%Y-%m-%d")
            date_max = dates.max().strftime("%Y-%m-%d")

    return {
        "upload_id": upload_id,
        "file_name": record.file_name,
        "file_type": extension,
        "rows": len(df),
        "date_min": date_min,
        "date_max": date_max,
        "stores_count": (
            int(df["store_nbr"].nunique())
            if "store_nbr" in df.columns else 0
        ),
        "families_count": (
            int(df["family"].nunique())
            if "family" in df.columns else 0
        ),
        "missing_values": int(df.isna().sum().sum()),
        "warnings": [],
        "columns_detected": list(df.columns),
        "sample_rows": df.head(5).replace(
            {np.nan: None}
        ).to_dict(orient="records"),
        "late_opening_stores": []
    }


# --------------------------------------------------
# COLUMN MAPPING AND VALIDATION
# --------------------------------------------------


class MappingBody(BaseModel):
    upload_id: str
    mapping: dict[str, str | None] = Field(default_factory=dict)



@router.post("/upload/mapping")
def confirm_mapping(
    body: MappingBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    upload = db.query(Upload).filter(
        Upload.id == body.upload_id,
        Upload.business_id == user.business_id
    ).first()

    if not upload:
        fail(404, "Upload not found.")

    try:
        source = read_tabular_file(upload.original_path)
    except Exception:
        fail(400, "Could not read uploaded file.")

    # Match common column names used by different shops.
    aliases = {
        "city": [
            "city", "town", "location", "branch_city",
            "store_city", "shop_city"
        ],
        "date": [
            "date", "sale_date", "transaction_date", "order_date"
        ],
        "sales": [
            "sales", "quantity", "qty", "units_sold",
            "quantity_sold", "sales_quantity"
        ],
        "family": [
            "family", "product", "product_name",
            "item", "item_name", "category", "sku"
        ],
        "store_nbr": [
            "store_nbr", "store", "store_id",
            "shop_id", "branch_id"
        ],
        "onpromotion": [
            "onpromotion", "promotion", "discount"
        ],
        "current_price": [
            "current_price", "selling_price", "price", "unit_price"
        ],
        "unit_cost": [
            "unit_cost", "purchase_price", "cost", "cost_price"
        ],
        "current_stock": [
            "current_stock", "stock", "stock_quantity",
            "inventory", "available_stock"
        ],
        "lead_time_days": [
            "lead_time_days", "lead_time"
        ],
        "pack_size": [
            "pack_size", "package_size"
        ],
        "supplier_name": [
            "supplier_name", "supplier", "vendor"
        ]
    }

        # Case-insensitive column matching.
    column_lookup = {
        str(column).strip().lower(): column
        for column in source.columns
    }

    selected = {}

    for target, possible_names in aliases.items():
        if target in body.mapping:
            requested = body.mapping[target]

            if requested is None or not requested.strip():
                continue

            if requested not in source.columns:
                fail(422, f"Column '{requested}' was not found.")

            selected[target] = source[requested]
            continue

        for alias in possible_names:
            if alias in column_lookup:
                selected[target] = source[column_lookup[alias]]
                break


    # Date, product and sales are needed for historical ML forecasting.
    required = ["date", "family", "sales"]

    missing = [field for field in required if field not in selected]

    if missing:
        fail(
            422,
            "Missing forecasting columns: " + ", ".join(missing) +
            ". Please map date, product and sales/quantity."
        )

    clean = pd.DataFrame(selected)

    clean["date"] = pd.to_datetime(
        clean["date"], errors="coerce"
    )

    clean["sales"] = pd.to_numeric(
        clean["sales"], errors="coerce"
    )

    clean["family"] = (
        clean["family"].astype("string").str.strip()
    )

    # Preserve city values from the uploaded file.
    # If no city column exists, use the selected upload city.
    if "city" in clean.columns:
        clean["city"] = (
            clean["city"].astype("string").str.strip()
        )

        clean["city"] = clean["city"].replace("", pd.NA)

        fallback_city = (
            upload.city
            if upload.city != "Multiple"
            else "Unknown"
        )

        clean["city"] = clean["city"].fillna(fallback_city)

    else:
        clean["city"] = (
            upload.city if upload.city != "Multiple" else "Unknown"
        )

    # A single-shop business does not need a store ID.
    if "store_nbr" not in clean.columns:
        clean["store_nbr"] = 1
    else:
        clean["store_nbr"] = pd.to_numeric(
            clean["store_nbr"], errors="coerce"
        ).fillna(1)

    # Optional numerical attributes.
    numeric_optional = [
        "onpromotion", "current_price", "unit_cost",
        "current_stock", "lead_time_days", "pack_size"
    ]

    for field in numeric_optional:
        if field in clean.columns:
            clean[field] = pd.to_numeric(
                clean[field], errors="coerce"
            )

    clean = clean.dropna(
        subset=["date", "sales", "family", "store_nbr"]
    ).copy()

    clean = clean[clean["family"] != ""]

    if clean.empty:
        fail(422, "No valid rows found.")

    if (clean["sales"] < 0).any():
        fail(422, "Sales cannot be negative.")

    clean["store_nbr"] = clean["store_nbr"].astype(int)
    clean["date"] = clean["date"].dt.strftime("%Y-%m-%d")

    # Missing promotion information means no promotion.
    if "onpromotion" not in clean.columns:
        clean["onpromotion"] = 0
    else:
        clean["onpromotion"] = clean["onpromotion"].fillna(0)

    
    mapped_path = Path(upload.original_path).with_name(
        f"{upload.id}_mapped.csv"
    )

    clean.to_csv(mapped_path, index=False)

    upload.mapped_path = str(mapped_path)
    upload.status = "ready"
    upload.rows_accepted = len(clean)

    # Sync uploaded stock snapshots into this business's inventory.
    # Use the latest dated non-empty value for each store and product.
    if "current_stock" in clean.columns:
        stock_data = clean.sort_values("date").copy()

        for (store_nbr, family), group in stock_data.groupby(
            ["store_nbr", "family"]
        ):
            stock_values = group.dropna(subset=["current_stock"])

            # Do not create or overwrite inventory without an actual
            # stock value in the uploaded data.
            if stock_values.empty:
                continue

            latest = stock_values.iloc[-1]

            item = db.query(Inventory).filter(
                Inventory.business_id == user.business_id,
                Inventory.store_nbr == int(store_nbr),
                Inventory.family == str(family)
            ).first()

            if item:
                item.current_stock = float(latest["current_stock"])
                item.updated_at = datetime.utcnow()
            else:
                item = Inventory(
                    id=str(uuid.uuid4()),
                    business_id=user.business_id,
                    store_nbr=int(store_nbr),
                    family=str(family),
                    current_stock=float(latest["current_stock"]),
                    unit_cost=0,
                    selling_price=0
                )
                db.add(item)

            # Update costs and prices only when the upload provides values.
            if "unit_cost" in group.columns:
                values = group.dropna(subset=["unit_cost"])
                if not values.empty:
                    item.unit_cost = float(
                        values.sort_values("date").iloc[-1]["unit_cost"]
                    )

            if "current_price" in group.columns:
                values = group.dropna(subset=["current_price"])
                if not values.empty:
                    item.selling_price = float(
                        values.sort_values("date").iloc[-1]["current_price"]
                    )

    db.commit()


    return {
        "status": "ready",
        "upload_id": upload.id,
        "rows_accepted": len(clean),
        "rows_rejected": len(source) - len(clean),
        "columns": list(clean.columns),
        "cities_detected": sorted(
            clean["city"].dropna().unique().tolist()
        ),
        "optional_attributes_detected": [
            field for field in aliases
            if field in clean.columns
        ],
        "message": "Business data validated successfully."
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
    df = read_business_data(upload)

    total_sales = float(df["sales"].sum())
    average_sales = float(df["sales"].mean())

    return {
        "business_id": user.business_id,
        "upload_id": upload.id,
        "source": "business_upload",
        "total_sales": round(total_sales, 2),
        "average_daily_record_sales": round(average_sales, 2),
        "total_rows": len(df),
        "stores": int(df["store_nbr"].nunique()),
        "products": int(df["family"].nunique()),
        "date_min": str(df["date"].min()),
        "date_max": str(df["date"].max())
    }


# --------------------------------------------------
# BUSINESS-SPECIFIC ML FORECAST
# --------------------------------------------------

@router.get("/business/forecast")
def business_forecast(
    horizon: int = 7,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    upload = ready_upload(db, user)
    df = read_business_data(upload)

    try:
        result = forecast_business(df, horizon)

    except ValueError as error:
        fail(422, str(error))

    except Exception as error:
        print("Business ML forecast error:", repr(error))
        fail(500, "The ML forecasting process failed.")

    result["source"] = "business_upload"
    result["upload_id"] = upload.id

    return result


# --------------------------------------------------
# INVENTORY SNAPSHOTS
# --------------------------------------------------

class InventoryBody(BaseModel):
    store_nbr: int
    family: str
    current_stock: float
    unit_cost: float = 0
    selling_price: float = 0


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
        item.current_stock = body.current_stock
        item.unit_cost = body.unit_cost
        item.selling_price = body.selling_price
        item.updated_at = datetime.utcnow()

    else:
        item = Inventory(
            id=str(uuid.uuid4()),
            business_id=user.business_id,
            store_nbr=body.store_nbr,
            family=body.family,
            current_stock=body.current_stock,
            unit_cost=body.unit_cost,
            selling_price=body.selling_price
        )

        db.add(item)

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
            "selling_price": item.selling_price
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
