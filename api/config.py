"""Central runtime configuration for the OptiStock API.

Every deployment-specific value is read from environment variables so the same
code runs locally (SQLite + local folder) and in production (PostgreSQL +
persistent volume). Nothing here contains a real secret.
"""
from __future__ import annotations

import os
from pathlib import Path


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


BASE_DIR = Path(__file__).resolve().parent.parent

# "development" (default) or "production". Production refuses unsafe defaults.
ENVIRONMENT = os.getenv("OPTISTOCK_ENV", "development").strip().lower()
IS_PRODUCTION = ENVIRONMENT == "production"

# Uploaded originals, mapped/processed files and discovery records live here.
# On hosts with an ephemeral filesystem this MUST point at a persistent volume.
DATA_DIR = Path(os.getenv("OPTISTOCK_DATA_DIR", str(BASE_DIR / "data"))).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"

# SQLAlchemy URL. SQLite for local work; PostgreSQL recommended in production.
_default_db = f"sqlite:///{DATA_DIR / 'optistock.db'}"
DATABASE_URL = os.getenv("DATABASE_URL", _default_db).strip()
# Render/Heroku style URLs use the deprecated postgres:// scheme.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]
IS_SQLITE = DATABASE_URL.startswith("sqlite")

_DEV_SECRET = "LOCAL-DEVELOPMENT-ONLY-SECRET-CHANGE-ME"
SECRET_KEY = os.getenv("OPTISTOCK_SECRET_KEY", _DEV_SECRET)
TOKEN_MINUTES = _int("OPTISTOCK_TOKEN_MINUTES", 1440)

# Comma-separated list of allowed browser origins for CORS.
CORS_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "OPTISTOCK_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://localhost:3000",
    ).split(",")
    if origin.strip()
]

MAX_FILE_MB = _int("OPTISTOCK_MAX_FILE_MB", 200)
MAX_BATCH_MB = _int("OPTISTOCK_MAX_BATCH_MB", 500)
MAX_FILES_PER_BATCH = _int("OPTISTOCK_MAX_FILES", 50)

# The optional Favorita demo endpoints (/api/demo/*) are never mixed with
# business data. They are disabled unless explicitly enabled.
ENABLE_LEGACY_DEMO = _bool("OPTISTOCK_ENABLE_LEGACY_DEMO", False)

# Dense daily panel guard for forecasting (series x days).
MAX_FORECAST_PANEL_ROWS = _int("OPTISTOCK_MAX_FORECAST_ROWS", 3_000_000)


def runtime_problems() -> list[str]:
    """Configuration that is unsafe in production (empty list = fine)."""
    problems = []
    if IS_PRODUCTION:
        if SECRET_KEY == _DEV_SECRET or len(SECRET_KEY) < 32:
            problems.append("OPTISTOCK_SECRET_KEY must be set to a random value of at least 32 characters.")
        if not CORS_ORIGINS:
            problems.append("OPTISTOCK_CORS_ORIGINS is empty; set it to the deployed frontend URL, e.g. https://your-app.vercel.app.")
        elif any("localhost" in origin or "127.0.0.1" in origin for origin in CORS_ORIGINS) and not _bool("OPTISTOCK_ALLOW_LOCAL_CORS"):
            problems.append("OPTISTOCK_CORS_ORIGINS still contains localhost; set it to the deployed frontend URL, e.g. https://your-app.vercel.app.")
    return problems


def validate_runtime() -> None:
    """Raise on unsafe production configuration (used by scripts and tests)."""
    problems = runtime_problems()
    if problems:
        raise RuntimeError("Unsafe production configuration:\n- " + "\n- ".join(problems))


DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
