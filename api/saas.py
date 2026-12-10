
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
            Upload.status == "ready",
            Upload.file_role.in_(["sales_history", "unknown"])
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


def detect_file_role(df):
    """Identify the purpose of an uploaded dataset from its columns."""

    columns = {
        str(column).strip().lower()
        for column in df.columns
    }

    if (
        "date" in columns
        and "store_nbr" in columns
        and "family" in columns
        and ("sales" in columns or "quantity" in columns)
    ):
        return "sales_history"

    if (
        "date" in columns
        and "store_nbr" in columns
        and "transactions" in columns
    ):
        return "transactions"

    if (
        "date" in columns
        and "type" in columns
        and ("locale" in columns or "description" in columns)
    ):
        return "holiday_calendar"

    if (
        "date" in columns
        and ("dcoilwtico" in columns or "oil_price" in columns)
    ):
        return "oil_prices"

    if (
        "store_nbr" in columns
        and ("city" in columns or "state" in columns or "cluster" in columns)
    ):
        return "store_info"

    if (
        "current_stock" in columns
        or "stock_quantity" in columns
        or "available_stock" in columns
    ):
        return "inventory"

    if (
        "current_price" in columns
        or "selling_price" in columns
        or "unit_price" in columns
    ):
        return "pricing"

    return "unknown"

def sync_inventory_snapshot(db, user, mapped):
    """
    Save a validated inventory snapshot to this business's inventory.
    Files without a store ID are treated as store 1.
    """

    required = {"family", "current_stock"}

    if not required.issubset(mapped.columns):
        fail(
            422,
            "Inventory files must contain product and current stock columns."
        )

    stock_data = mapped.copy()

    stock_data["family"] = (
        stock_data["family"].astype("string").str.strip()
    )

    if "store_nbr" not in stock_data.columns:
        stock_data["store_nbr"] = 1

    stock_data["store_nbr"] = pd.to_numeric(
        stock_data["store_nbr"], errors="coerce"
    )

    stock_data["current_stock"] = pd.to_numeric(
        stock_data["current_stock"], errors="coerce"
    )

    if stock_data[
        ["family", "store_nbr", "current_stock"]
    ].isna().any().any():
        fail(422, "Inventory file contains missing or invalid stock records.")

    if (stock_data["family"] == "").any():
        fail(422, "Inventory file contains an empty product name.")

    if (stock_data["current_stock"] < 0).any():
        fail(422, "Current stock cannot be negative.")

    if (stock_data["store_nbr"] <= 0).any():
        fail(422, "Store numbers must be positive.")

    if (stock_data["store_nbr"] % 1 != 0).any():
        fail(422, "Store numbers must be whole numbers.")

    stock_data["store_nbr"] = stock_data["store_nbr"].astype(int)

    optional_fields = ["unit_cost", "current_price"]

    for field in optional_fields:
        if field in stock_data.columns:
            stock_data[field] = pd.to_numeric(
                stock_data[field], errors="coerce"
            )

            if (stock_data[field].dropna() < 0).any():
                fail(422, f"{field} cannot be negative.")

    # Do not guess which duplicate row represents the real stock.
    if stock_data.duplicated(
        subset=["store_nbr", "family"]
    ).any():
        fail(
            422,
            "Inventory file contains duplicate store and product records. "
            "Please keep one row per product per store."
        )

    for _, row in stock_data.iterrows():
        item = db.query(Inventory).filter(
            Inventory.business_id == user.business_id,
            Inventory.store_nbr == int(row["store_nbr"]),
            Inventory.family == str(row["family"])
        ).first()

        if item is None:
            item = Inventory(
                id=str(uuid.uuid4()),
                business_id=user.business_id,
                store_nbr=int(row["store_nbr"]),
                family=str(row["family"]),
                current_stock=float(row["current_stock"]),
                unit_cost=0,
                selling_price=0
            )
            db.add(item)
        else:
            item.current_stock = float(row["current_stock"])
            item.updated_at = datetime.utcnow()

        if (
            "unit_cost" in stock_data.columns
            and pd.notna(row.get("unit_cost"))
        ):
            item.unit_cost = float(row["unit_cost"])

        if (
            "current_price" in stock_data.columns
            and pd.notna(row.get("current_price"))
        ):
            item.selling_price = float(row["current_price"])

    return len(stock_data)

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
    mapping: dict[str, str | None] = Field(default_factory=dict)



@router.get("/upload/dataset/{dataset_id}")
def review_dataset(
    dataset_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    batch = db.query(DatasetBatch).filter(
        DatasetBatch.id == dataset_id,
        DatasetBatch.business_id == user.business_id
    ).first()

    if not batch:
        fail(404, "Dataset not found.")

    uploads = db.query(Upload).filter(
        Upload.dataset_id == dataset_id,
        Upload.business_id == user.business_id
    ).order_by(Upload.created_at.asc()).all()

    return {
        "dataset_id": batch.id,
        "status": batch.status,
        "country_code": batch.country_code,
        "city": batch.city,
        "files_count": len(uploads),
        "files": [
            {
                "upload_id": item.id,
                "file_name": item.file_name,
                "file_role": item.file_role,
                "status": item.status,
                "columns": json.loads(item.detected_columns or "[]"),
                "rows_accepted": item.rows_accepted
            }
            for item in uploads
        ]
    }

@router.post("/upload/dataset/{dataset_id}/mapping")
def map_dataset_files(
    dataset_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    batch = db.query(DatasetBatch).filter(
        DatasetBatch.id == dataset_id,
        DatasetBatch.business_id == user.business_id
    ).first()

    if not batch:
        fail(404, "Dataset not found.")

    uploads = db.query(Upload).filter(
        Upload.dataset_id == dataset_id,
        Upload.business_id == user.business_id
    ).all()

    if not uploads:
        fail(404, "No files found in this dataset.")

    aliases = {
        "date": ["date", "sale_date", "transaction_date", "order_date"],
        "sales": ["sales", "quantity", "qty", "units_sold", "quantity_sold"],
        "family": ["family", "product", "product_name", "item", "item_name", "category", "sku"],
        "store_nbr": ["store_nbr", "store", "store_id", "shop_id", "branch_id"],
        "transactions": ["transactions", "transaction_count", "total_transactions"],
        "onpromotion": ["onpromotion", "promotion", "discount"],
        "city": ["city", "town", "location", "store_city"],
        "state": ["state", "province"],
        "type": ["type", "store_type", "holiday_type"],
        "cluster": ["cluster"],
        "locale": ["locale"],
        "description": ["description", "holiday_name"],
        "transferred": ["transferred"],
        "dcoilwtico": ["dcoilwtico", "oil_price", "oil"],
        "current_stock": ["current_stock", "stock", "stock_quantity", "inventory", "available_stock"],
        "current_price": ["current_price", "selling_price", "price", "unit_price"],
        "unit_cost": ["unit_cost", "purchase_price", "cost", "cost_price"],
        "lead_time_days": ["lead_time_days", "lead_time"],
        "pack_size": ["pack_size", "package_size"],
        "supplier_name": ["supplier_name", "supplier", "vendor"]
    }

    results = []

    for upload in uploads:
        try:
            source = read_tabular_file(upload.original_path)
        except Exception:
            fail(400, f"Could not read {upload.file_name}.")

        column_lookup = {
            str(column).strip().lower(): column
            for column in source.columns
        }

        selected = {}

        for target, possible_names in aliases.items():
            for alias in possible_names:
                if alias in column_lookup:
                    selected[target] = source[column_lookup[alias]]
                    break

        mapped = pd.DataFrame(selected)

        # Identify the file using its normalized columns.
        columns = set(mapped.columns)

        if {"date", "family", "sales"}.issubset(columns):
            role = "sales_history"

            mapped["date"] = pd.to_datetime(
                mapped["date"], errors="coerce"
            )
            mapped["sales"] = pd.to_numeric(
                mapped["sales"], errors="coerce"
            )
            mapped["family"] = mapped["family"].astype("string").str.strip()

            if "store_nbr" not in mapped.columns:
                mapped["store_nbr"] = 1

            mapped["store_nbr"] = pd.to_numeric(
                mapped["store_nbr"], errors="coerce"
            )

            if "onpromotion" not in mapped.columns:
                mapped["onpromotion"] = 0

            mapped = mapped.dropna(
                subset=["date", "sales", "family", "store_nbr"]
            ).copy()

            mapped = mapped[mapped["family"] != ""]

            if mapped.empty:
                fail(422, f"{upload.file_name} has no valid sales records.")

            if (mapped["sales"] < 0).any():
                fail(422, f"{upload.file_name} contains negative sales.")

            mapped["store_nbr"] = mapped["store_nbr"].astype(int)
            mapped["onpromotion"] = pd.to_numeric(
                mapped["onpromotion"], errors="coerce"
            ).fillna(0)

            mapped["date"] = mapped["date"].dt.strftime("%Y-%m-%d")

        elif {"date", "store_nbr", "transactions"}.issubset(columns):
            role = "transactions"
            mapped["date"] = pd.to_datetime(
                mapped["date"], errors="coerce"
            )
            mapped["transactions"] = pd.to_numeric(
                mapped["transactions"], errors="coerce"
            )
            mapped["store_nbr"] = pd.to_numeric(
                mapped["store_nbr"], errors="coerce"
            )
            mapped = mapped.dropna(
                subset=["date", "store_nbr", "transactions"]
            ).copy()
            mapped["date"] = mapped["date"].dt.strftime("%Y-%m-%d")
            mapped["store_nbr"] = mapped["store_nbr"].astype(int)

        elif {"date", "type"}.issubset(columns) and "locale" in columns:
            role = "holiday_calendar"
            mapped["date"] = pd.to_datetime(
                mapped["date"], errors="coerce"
            )
            mapped = mapped.dropna(subset=["date"]).copy()
            mapped["date"] = mapped["date"].dt.strftime("%Y-%m-%d")

        elif {"date", "dcoilwtico"}.issubset(columns):
            role = "oil_prices"
            mapped["date"] = pd.to_datetime(
                mapped["date"], errors="coerce"
            )
            mapped["dcoilwtico"] = pd.to_numeric(
                mapped["dcoilwtico"], errors="coerce"
            )
            mapped = mapped.dropna(subset=["date"]).copy()
            mapped["date"] = mapped["date"].dt.strftime("%Y-%m-%d")

        elif "store_nbr" in columns and (
            "city" in columns or "state" in columns or "cluster" in columns
        ):
            role = "store_info"

        elif "current_stock" in columns and "family" in columns:
            role = "inventory"

            mapped["family"] = (
                mapped["family"].astype("string").str.strip()
            )

            mapped["current_stock"] = pd.to_numeric(
                mapped["current_stock"], errors="coerce"
            )

            if "store_nbr" not in mapped.columns:
                mapped["store_nbr"] = 1

            mapped["store_nbr"] = pd.to_numeric(
                        mapped["store_nbr"], errors="coerce"
            )

            if "unit_cost" in mapped.columns:
                mapped["unit_cost"] = pd.to_numeric(
                    mapped["unit_cost"], errors="coerce"
                )

            if "current_price" in mapped.columns:
                mapped["current_price"] = pd.to_numeric(
                    mapped["current_price"], errors="coerce"
                )

        elif "current_price" in columns and "family" in columns:
            role = "pricing"

        else:
            role = "unknown"

        if role == "unknown":
            upload.file_role = role
            upload.status = "uploaded"
            results.append({
                "file_name": upload.file_name,
                "file_role": role,
                "status": "needs_review",
                "message": "Could not identify this file automatically."
            })
            continue

        if mapped.empty:
            fail(422, f"{upload.file_name} has no valid records.")

        mapped_path = Path(upload.original_path).with_name(
            f"{upload.id}_mapped.csv"
        )

        mapped.to_csv(mapped_path, index=False)

        if role == "inventory":
            sync_inventory_snapshot(db, user, mapped)

        upload.file_role = role
        upload.mapped_path = str(mapped_path)
        upload.status = "ready"
        upload.rows_accepted = len(mapped)

        results.append({
            "file_name": upload.file_name,
            "file_role": role,
            "status": "ready",
            "rows_accepted": len(mapped),
            "columns": list(mapped.columns)
        })

    has_sales = any(
        item.file_role == "sales_history" and item.status == "ready"
        for item in uploads
    )

    batch.status = "mapped" if has_sales else "needs_review"

    db.commit()

    return {
        "dataset_id": dataset_id,
        "status": batch.status,
        "sales_history_found": has_sales,
        "files": results,
        "message": (
            "Dataset files mapped successfully."
            if has_sales
            else "A valid sales history file is required for forecasting."
        )
    }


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
    upload.file_role = "sales_history"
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
                    unit_cost=0,
                    selling_price=0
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
    batch = db.query(DatasetBatch).filter(
        DatasetBatch.id == dataset_id,
        DatasetBatch.business_id == user.business_id
    ).first()

    if not batch:
        fail(404, "Dataset not found.")

    uploads = db.query(Upload).filter(
        Upload.dataset_id == dataset_id,
        Upload.business_id == user.business_id,
        Upload.file_role == "sales_history",
        Upload.status == "ready"
    ).all()

    if not uploads:
        fail(422, "No validated sales history file found.")

    frames = []
    explicit_store_ids = set()
    store_aliases = {
        "store_nbr", "store", "store_id", "shop_id", "branch_id"
    }

    # Read sales files and identify their original store IDs.
    for upload in uploads:
        try:
            df = pd.read_csv(upload.mapped_path)
            original = read_tabular_file(upload.original_path)
        except Exception:
            fail(400, f"Could not read {upload.file_name}.")

        required = {"date", "family", "sales", "store_nbr"}

        if not required.issubset(df.columns):
            fail(422, f"{upload.file_name} is missing sales columns.")

        has_store_id = any(
            str(column).strip().lower() in store_aliases
            for column in original.columns
        )

        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        df["sales"] = pd.to_numeric(df["sales"], errors="coerce")
        df["store_nbr"] = pd.to_numeric(
            df["store_nbr"], errors="coerce"
        )
        df["family"] = df["family"].astype("string").str.strip()

        df = df.dropna(
            subset=["date", "sales", "store_nbr", "family"]
        ).copy()

        df = df[df["family"] != ""]

        if df.empty:
            fail(422, f"{upload.file_name} has no valid sales records.")

        if (df["sales"] < 0).any():
            fail(422, f"{upload.file_name} contains negative sales.")

        df["store_nbr"] = df["store_nbr"].astype(int)

        if has_store_id:
            explicit_store_ids.update(
                df["store_nbr"].unique().tolist()
            )

        if "onpromotion" not in df.columns:
            df["onpromotion"] = 0

        df["onpromotion"] = pd.to_numeric(
            df["onpromotion"], errors="coerce"
        ).fillna(0)

        frames.append({
            "data": df,
            "has_store_id": has_store_id
        })

    # Give each file without a store ID its own store number.
    next_store_id = 1

    for entry in frames:
        if not entry["has_store_id"]:
            while next_store_id in explicit_store_ids:
                next_store_id += 1

            entry["data"]["store_nbr"] = next_store_id
            explicit_store_ids.add(next_store_id)
            next_store_id += 1

    combined = pd.concat(
        [entry["data"] for entry in frames],
        ignore_index=True
    )

    # Aggregate duplicate daily records for each store and product.
    combined = (
        combined.groupby(
            ["date", "store_nbr", "family"],
            as_index=False
        )
        .agg({
            "sales": "sum",
            "onpromotion": "max"
        })
    )

    combined["date"] = combined["date"].dt.strftime("%Y-%m-%d")

    dataset_folder = UPLOAD_DIR / user.business_id / dataset_id
    dataset_folder.mkdir(parents=True, exist_ok=True)

    processed_path = dataset_folder / "processed_sales.csv"
    combined.to_csv(processed_path, index=False)

    processed_upload = Upload(
        id=str(uuid.uuid4()),
        business_id=user.business_id,
        user_id=user.id,
        file_name="Processed sales dataset",
        country_code=batch.country_code,
        city=batch.city or "Multiple",
        original_path=str(processed_path),
        mapped_path=str(processed_path),
        status="ready",
        rows_accepted=len(combined),
        dataset_id=dataset_id,
        file_role="sales_history"
    )

    db.add(processed_upload)

    batch.status = "processed"
    db.commit()

    return {
        "dataset_id": dataset_id,
        "status": "processed",
        "processed_upload_id": processed_upload.id,
        "source_files": len(uploads),
        "rows_accepted": len(combined),
        "stores": int(combined["store_nbr"].nunique()),
        "products": int(combined["family"].nunique()),
        "date_min": str(combined["date"].min()),
        "date_max": str(combined["date"].max()),
        "message": "Sales history processed successfully."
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
