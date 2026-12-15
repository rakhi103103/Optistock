"""Keep uploaded and processed data files in the database.

Hosting platforms such as Render (free plan) give the server a temporary disk:
it is wiped on every deploy and restart, while a PostgreSQL database keeps its
rows. Without this module the database would still list an upload as
"processed" while its files are gone, and every page would fail with
"Could not read business data".

How it works
* After any successful request that changes data (upload, mapping, confirm,
  process, append ...), the business's files under UPLOAD_DIR/<business_id>
  that are new or changed are stored, gzip-compressed, in `stored_files`.
* Before a business's first request after the server starts, any of its files
  that are missing on disk are written back (with their original timestamps,
  so cached forecasts stay valid).

Enabled automatically when DATABASE_URL is not SQLite (a SQLite file lives on
the same disk as the uploads, so copying files into it would not help).
Override with OPTISTOCK_STORE_FILES_IN_DB=true/false.
Trained model files (*.joblib) are not stored: they are rebuilt when needed.
"""
from __future__ import annotations

import gzip
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Column, DateTime, Float, Integer, LargeBinary, String

from api import config as settings
from api.saas import Base, SessionLocal, engine


def _enabled() -> bool:
    value = os.getenv("OPTISTOCK_STORE_FILES_IN_DB", "auto").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    return not settings.IS_SQLITE


ENABLED = _enabled()
SKIP_SUFFIXES = {".joblib", ".tmp", ".part"}
UPLOAD_ROOT = Path(settings.UPLOAD_DIR).resolve()


class StoredFile(Base):
    __tablename__ = "stored_files"

    path = Column(String(700), primary_key=True)  # relative to UPLOAD_DIR, "/" separated
    business_id = Column(String(64), index=True, nullable=False)
    size = Column(Integer, nullable=False)
    mtime = Column(Float, nullable=False)
    content = Column(LargeBinary, nullable=False)  # gzip-compressed bytes
    updated_at = Column(DateTime, nullable=False)


Base.metadata.create_all(bind=engine, tables=[StoredFile.__table__])

_restored: set[str] = set()
_lock = threading.Lock()


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _business_folder(business_id: str) -> Path | None:
    if not business_id or "/" in business_id or "\\" in business_id or business_id.startswith("."):
        return None
    return UPLOAD_ROOT / business_id


def _relative(path: Path) -> str:
    return path.resolve().relative_to(UPLOAD_ROOT).as_posix()


def save_business_files(business_id: str) -> int:
    """Store new or changed files of one business. Returns how many were stored."""
    folder = _business_folder(business_id)
    if not ENABLED or folder is None or not folder.is_dir():
        return 0
    stored = 0
    with _lock:
        db = SessionLocal()
        try:
            known = {
                row.path: (row.size, row.mtime)
                for row in db.query(StoredFile.path, StoredFile.size, StoredFile.mtime)
                .filter(StoredFile.business_id == business_id)
                .all()
            }
            for file in folder.rglob("*"):
                if not file.is_file() or file.suffix.lower() in SKIP_SUFFIXES:
                    continue
                info = file.stat()
                key = _relative(file)
                if known.get(key) == (info.st_size, round(info.st_mtime, 3)):
                    continue
                content = gzip.compress(file.read_bytes(), compresslevel=6)
                row = db.get(StoredFile, key) or StoredFile(path=key, business_id=business_id)
                row.size = info.st_size
                row.mtime = round(info.st_mtime, 3)
                row.content = content
                row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
                db.add(row)
                db.commit()
                stored += 1
        except Exception as error:  # never break the request that produced the files
            db.rollback()
            _log(f"WARNING: could not copy data files of business {business_id} to the database: {error!r}")
        finally:
            db.close()
    return stored


def restore_business_files(business_id: str) -> int:
    """Write back files of one business that are missing on disk (once per process)."""
    folder = _business_folder(business_id)
    if not ENABLED or folder is None or business_id in _restored:
        return 0
    restored = 0
    with _lock:
        if business_id in _restored:
            return 0
        db = SessionLocal()
        try:
            paths = [
                row.path
                for row in db.query(StoredFile.path).filter(StoredFile.business_id == business_id).all()
            ]
            for key in paths:
                target = (UPLOAD_ROOT / key).resolve()
                if UPLOAD_ROOT not in target.parents or target.exists():
                    continue
                row = db.get(StoredFile, key)
                if row is None:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(target.name + ".part")
                temporary.write_bytes(gzip.decompress(row.content))
                os.utime(temporary, (row.mtime, row.mtime))
                os.replace(temporary, target)
                restored += 1
            _restored.add(business_id)
            if restored:
                _log(f"Restored {restored} data file(s) of business {business_id} from the database.")
        except Exception as error:
            _log(f"WARNING: could not restore data files of business {business_id}: {error!r}")
        finally:
            db.close()
    return restored


def forget_restored(business_id: str | None = None) -> None:
    """Testing helper: allow restoring again."""
    if business_id is None:
        _restored.clear()
    else:
        _restored.discard(business_id)
