"""Authenticated discovery, mapping review and validation routes."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.data_discovery import discover_dataset, read_discovery_file
from api.saas import (
    DatasetBatch,
    Inventory,
    Upload,
    User,
    UPLOAD_DIR,
    current_user,
    get_db,
)

router = APIRouter(prefix="/api", tags=["data-discovery"])

SUPPORTED_ROLES = {"sales_history", "inventory", "pricing", "orders", "sales_line_items", "products", "customers", "suppliers", "product_supplier", "reference", "ignore"}
SUPPORTED_FIELDS = {
    "transaction_date",
    "product_id",
    "product_name",
    "category",
    "quantity_sold",
    "revenue",
    "sales_measure",
    "unit_price",
    "unit_cost",
    "current_stock",
    "store_id",
    "supplier_id",
    "customer_id",
    "invoice_id",
    "supplier_name",
    "lead_time_days",
    "pack_size",
    "discount",
}
COLUMN_MEANING_KEYS = SUPPORTED_FIELDS | {
    "transaction_count",
    "promotion_count",
    "event_type",
    "event_description",
    "geographic_scope",
    "geographic_area",
    "external_factor",
    "store_type",
    "store_cluster",
    "cluster_id",
    "reference_date",
    "event_date",
    "city",
    "region",
    "row_id",
    "boolean_flag",
    "time_of_day",
    "other_attribute",
    "unknown_retained",
    # Additional discovery concepts that are not yet canonical processor inputs.
    "customer_id",
    "invoice_id",
    "payment_method",
    "movement_type",
    "record_created_date",
    "minimum_order_quantity",
    "supply_frequency_days",
}


class FileMapping(BaseModel):
    upload_id: str
    role: Literal["sales_history", "inventory", "pricing", "orders", "sales_line_items", "products", "customers", "suppliers", "product_supplier", "reference", "ignore"]
    mapping: dict[str, str | None] = Field(default_factory=dict)
    column_meanings: dict[str, str] = Field(default_factory=dict)
    sales_measure: Literal["units", "revenue"] | None = None
    date_format: Literal["auto", "day_first", "month_first"] = "auto"
    single_location_confirmed: bool = False


class RelationshipDecision(BaseModel):
    candidate_index: int = Field(ge=0, le=99)
    decision: Literal["approve", "reject"]
    reason: str | None = Field(default=None, max_length=500)


class ConfirmDiscoveryBody(BaseModel):
    files: list[FileMapping] = Field(min_length=1, max_length=50)
    relationship_decisions: list[RelationshipDecision] = Field(default_factory=list, max_length=100)


def _column(frame: pd.DataFrame, column_id: str | None) -> pd.Series | None:
    if not column_id:
        return None
    if not column_id.startswith("c") or not column_id[1:].isdigit():
        raise ValueError(f"Invalid column reference: {column_id}.")
    position = int(column_id[1:])
    if position < 0 or position >= frame.shape[1]:
        raise ValueError(f"Column reference {column_id} does not exist in this file.")
    return frame.iloc[:, position]


def _validated_column_meanings(
    meanings: dict[str, str],
    frame: pd.DataFrame,
    file_name: str,
) -> dict[str, str]:
    """Require an explicit review value for every source column position."""
    expected = {f"c{position}" for position in range(frame.shape[1])}
    supplied = set(meanings)
    missing = sorted(expected - supplied, key=lambda value: int(value[1:]))
    extra = sorted(supplied - expected)
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing columns: {', '.join(missing[:10])}")
        if extra:
            details.append(f"unknown column references: {', '.join(extra[:10])}")
        raise ValueError(
            f"Every column in '{file_name}' must have a reviewed meaning ({'; '.join(details)})."
        )

    validated: dict[str, str] = {}
    for column_id, meaning in meanings.items():
        if meaning not in COLUMN_MEANING_KEYS:
            raise ValueError(
                f"Unsupported meaning '{meaning}' selected for {file_name} {column_id}."
            )
        validated[column_id] = meaning
    return validated


def _selected(mapping: dict[str, str | None], frame: pd.DataFrame) -> dict[str, pd.Series]:
    selected: dict[str, pd.Series] = {}
    used: dict[str, str] = {}
    for field, column_id in mapping.items():
        if field not in SUPPORTED_FIELDS:
            raise ValueError(f"Unsupported business field: {field}.")
        if not column_id:
            continue
        if column_id in used:
            raise ValueError(
                f"The same source column was assigned to both '{used[column_id]}' and '{field}'."
            )
        used[column_id] = field
        series = _column(frame, column_id)
        if series is not None:
            selected[field] = series
    return selected


def _product_series(selected: dict[str, pd.Series]) -> pd.Series | None:
    # Prefer a stable product key so separate sales, stock and price files can
    # use the same identifier when the business supplies one.
    for field in ("product_id", "product_name", "category"):
        if field in selected:
            return selected[field]
    return None


def _store_series(
    selected: dict[str, pd.Series],
    single_location_confirmed: bool,
) -> pd.Series:
    if "store_id" not in selected:
        if not single_location_confirmed:
            raise ValueError(
                "No store/branch column was selected. Confirm that this upload represents exactly one location."
            )
        return pd.Series(1, index=next(iter(selected.values())).index, dtype="int64")

    raw = selected["store_id"].astype("string").str.strip()
    numeric = pd.to_numeric(raw, errors="coerce")
    invalid = numeric.isna() | ~np.isfinite(numeric.fillna(0)) | (numeric <= 0) | (numeric % 1 != 0)
    if invalid.any():
        examples = raw[invalid].dropna().astype(str).drop_duplicates().head(3).tolist()
        suffix = f" Examples: {', '.join(examples)}." if examples else ""
        raise ValueError(
            "This version of OptiStock requires numeric positive whole-number store IDs for its existing inventory model. "
            "Text store codes have been preserved in the original upload but cannot yet be activated." + suffix
        )
    return numeric.astype("int64")


def _numeric(series: pd.Series, label: str, allow_negative: bool = False) -> pd.Series:
    text = series.astype("string").str.strip().str.lower()
    if text.dropna().isin({"true", "false", "yes", "no", "y", "n"}).all():
        text = text.map({"true": "1", "yes": "1", "y": "1", "false": "0", "no": "0", "n": "0"})
    values = pd.to_numeric(text, errors="coerce")
    invalid = values.isna() | ~np.isfinite(values.fillna(0))
    if not allow_negative:
        invalid = invalid | (values < 0)
    if invalid.any():
        raise ValueError(
            f"'{label}' contains {int(invalid.sum())} missing, non-numeric, infinite or invalid values. "
            "Correct the source data before confirming this mapping."
        )
    return values.astype(float)


def _base_frame(
    selected: dict[str, pd.Series],
    single_location_confirmed: bool,
) -> pd.DataFrame:
    product = _product_series(selected)
    if product is None:
        raise ValueError("Select a product ID, product name or category column.")
    family = product.astype("string").str.strip()
    if family.isna().any() or family.eq("").any():
        raise ValueError("The selected product column contains missing or blank values.")

    store = _store_series(selected, single_location_confirmed)
    return pd.DataFrame({"family": family.astype(str), "store_nbr": store})



def _parse_dates(series: pd.Series, date_format: str) -> pd.Series:
    raw_dates = series.astype("string").str.strip()

    def parse(day_first: bool) -> pd.Series:
        try:
            return pd.to_datetime(raw_dates, errors="coerce", format="mixed", dayfirst=day_first)
        except (TypeError, ValueError):
            return pd.to_datetime(raw_dates, errors="coerce", dayfirst=day_first)

    if date_format == "day_first":
        parsed = parse(True)
    elif date_format == "month_first":
        parsed = parse(False)
    else:
        month_first = parse(False)
        day_first = parse(True)
        ambiguous = month_first.notna() & day_first.notna() & (month_first != day_first)
        if ambiguous.any():
            examples = raw_dates[ambiguous].drop_duplicates().head(3).tolist()
            raise ValueError(
                "The date values are ambiguous between day-first and month-first formats. "
                "Choose the correct date format for this file. Examples: " + ", ".join(map(str, examples))
            )
        parsed = month_first.fillna(day_first)

    if parsed.isna().any():
        raise ValueError(
            f"The selected date column contains {int(parsed.isna().sum())} values that could not be interpreted using the selected date format."
        )
    return parsed

def _map_sales(
    frame: pd.DataFrame,
    selected: dict[str, pd.Series],
    request: FileMapping,
) -> pd.DataFrame:
    if "transaction_date" not in selected:
        raise ValueError("Sales history requires a transaction date column.")
    if not ({"quantity_sold", "revenue", "sales_measure"} & set(selected)):
        raise ValueError("Sales history requires quantity sold, revenue, or a generic sales measure column.")
    if "sales_measure" in selected and ({"quantity_sold", "revenue"} & set(selected)):
        raise ValueError(
            "A generic sales column and a specifically identified quantity/revenue column are both selected. "
            "Choose the correct forecast target by mapping only the appropriate sales field(s)."
        )

    result = _base_frame(selected, request.single_location_confirmed)
    result["date"] = _parse_dates(selected["transaction_date"], request.date_format)

    if "quantity_sold" in selected:
        target_field = "quantity_sold"
        measure = "units"
    elif "revenue" in selected:
        target_field = "revenue"
        measure = "revenue"
    else:
        target_field = "sales_measure"
        measure = request.sales_measure
        if measure not in {"units", "revenue"}:
            raise ValueError("Choose whether the generic sales column represents units or revenue.")

    result["sales"] = _numeric(selected[target_field], target_field)
    if "revenue" in selected and target_field != "revenue":
        result["revenue"] = _numeric(selected["revenue"], "revenue")
    result["sales_measure"] = measure

    optional_map = {
        "unit_price": "current_price",
        "unit_cost": "unit_cost",
        "current_stock": "current_stock",
        "lead_time_days": "lead_time_days",
        "pack_size": "pack_size",
        "supplier_name": "supplier_name",
        "discount": "onpromotion",
    }
    for source_field, target_field in optional_map.items():
        if source_field not in selected:
            continue
        if source_field in {"supplier_name"}:
            result[target_field] = selected[source_field].astype("string").str.strip()
        else:
            result[target_field] = _numeric(selected[source_field], source_field)
    return result


def _map_inventory(
    selected: dict[str, pd.Series],
    request: FileMapping,
) -> pd.DataFrame:
    if "current_stock" not in selected:
        raise ValueError("Inventory requires a current stock / on-hand quantity column.")
    result = _base_frame(selected, request.single_location_confirmed)
    if "transaction_date" in selected:
        result["date"] = _parse_dates(selected["transaction_date"], request.date_format)
    result["current_stock"] = _numeric(selected["current_stock"], "current_stock")
    for source_field, target_field in {
        "unit_cost": "unit_cost",
        "unit_price": "current_price",
        "lead_time_days": "lead_time_days",
        "pack_size": "pack_size",
    }.items():
        if source_field in selected:
            result[target_field] = _numeric(selected[source_field], source_field)
    if "supplier_name" in selected:
        result["supplier_name"] = selected["supplier_name"].astype("string").str.strip()
    return result


def _map_pricing(
    selected: dict[str, pd.Series],
    request: FileMapping,
) -> pd.DataFrame:
    if "unit_price" not in selected:
        raise ValueError("Pricing requires a selling price / unit price column.")
    result = _base_frame(selected, request.single_location_confirmed)
    result["current_price"] = _numeric(selected["unit_price"], "unit_price")
    if "unit_cost" in selected:
        result["unit_cost"] = _numeric(selected["unit_cost"], "unit_cost")
    if "supplier_name" in selected:
        result["supplier_name"] = selected["supplier_name"].astype("string").str.strip()
    return result


@router.post("/upload/dataset/{dataset_id}/discover")
def discover_uploaded_dataset(
    dataset_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Inspect all original files in one dataset owned by the current business."""
    batch = db.query(DatasetBatch).filter(
        DatasetBatch.id == dataset_id,
        DatasetBatch.business_id == user.business_id,
    ).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Dataset batch not found.")

    uploads = db.query(Upload).filter(
        Upload.dataset_id == dataset_id,
        Upload.business_id == user.business_id,
    ).order_by(Upload.created_at.asc()).all()
    if not uploads:
        raise HTTPException(status_code=404, detail="No uploaded files were found.")

    files = []
    for upload in uploads:
        if not upload.original_path or not Path(upload.original_path).is_file():
            raise HTTPException(status_code=422, detail=f"Original file is missing: {upload.file_name}")
        files.append((upload.file_name, upload.original_path))

    try:
        result = discover_dataset(files)
    except (ValueError, ImportError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(
            status_code=422,
            detail="One or more files could not be analysed. Check their format and contents.",
        ) from error

    # Attach upload IDs by original-file order; names need not be unique.
    result["files"] = [
        {**profile, "upload_id": upload.id}
        for profile, upload in zip(result["files"], uploads)
    ]
    result["dataset_id"] = dataset_id
    # Persist the exact candidate list so confirmation is tied to the
    # discovery run the user reviewed, without re-reading large source files.
    discovery_path = Path(uploads[0].original_path).parent / f"{dataset_id}_discovery.json"
    discovery_path.write_text(
        json.dumps({
            "dataset_id": dataset_id,
            "business_id": user.business_id,
            "upload_ids": [upload.id for upload in uploads],
            "relationships": result.get("relationships", []),
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result


@router.post("/upload/dataset/{dataset_id}/confirm")
def confirm_dataset_discovery(
    dataset_id: str,
    body: ConfirmDiscoveryBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Validate user-confirmed semantic mappings and stage canonical files."""
    batch = db.query(DatasetBatch).filter(
        DatasetBatch.id == dataset_id,
        DatasetBatch.business_id == user.business_id,
    ).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Dataset batch not found.")

    uploads = db.query(Upload).filter(
        Upload.dataset_id == dataset_id,
        Upload.business_id == user.business_id,
    ).all()
    upload_by_id = {upload.id: upload for upload in uploads}
    requested_ids = [item.upload_id for item in body.files]
    if len(requested_ids) != len(set(requested_ids)):
        raise HTTPException(status_code=422, detail="A file was included more than once.")
    if set(requested_ids) != set(upload_by_id):
        raise HTTPException(status_code=422, detail="Confirm the mapping for every uploaded file in this dataset.")

    discovery_path = Path(next(iter(upload_by_id.values())).original_path).parent / f"{dataset_id}_discovery.json"
    if not discovery_path.is_file():
        raise HTTPException(status_code=409, detail="Discovery results expired. Run Discover again before confirming.")
    try:
        discovery_record = json.loads(discovery_path.read_text(encoding="utf-8"))
    except Exception as error:
        raise HTTPException(status_code=409, detail="Saved discovery review is invalid. Run Discover again.") from error
    if discovery_record.get("business_id") != user.business_id or set(discovery_record.get("upload_ids", [])) != set(upload_by_id):
        raise HTTPException(status_code=409, detail="Discovery results do not match this business upload batch. Run Discover again.")

    candidates = discovery_record.get("relationships", [])
    decisions = body.relationship_decisions
    decision_indexes = [item.candidate_index for item in decisions]
    expected_indexes = list(range(len(candidates)))
    if len(decision_indexes) != len(set(decision_indexes)) or sorted(decision_indexes) != expected_indexes:
        raise HTTPException(
            status_code=422,
            detail="Review every suggested relationship exactly once: approve it or reject it. No relationship will be joined automatically.",
        )
    reviewed_relationships = []
    for decision in decisions:
        candidate = candidates[decision.candidate_index]
        reviewed_relationships.append({
            "candidate_index": decision.candidate_index,
            "decision": decision.decision,
            "reason": decision.reason,
            "candidate": candidate,
        })

    has_inventory_in_batch = any(item.role == "inventory" for item in body.files)
    has_stock_snapshot_in_sales = any(
        item.role == "sales_history" and bool(item.mapping.get("current_stock"))
        for item in body.files
    )
    existing_inventory_count = db.query(Inventory).filter(
        Inventory.business_id == user.business_id
    ).count()
    if (
        any(item.role == "pricing" for item in body.files)
        and not has_inventory_in_batch
        and not has_stock_snapshot_in_sales
        and existing_inventory_count == 0
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "A pricing file cannot update product records until matching inventory exists. "
                "Upload an inventory file in this dataset, or preserve this file as reference data for now."
            ),
        )

    prepared = []
    temporary_paths: list[Path] = []
    created_paths: list[Path] = []
    try:
        for request in body.files:
            upload = upload_by_id[request.upload_id]
            if not upload.original_path or not Path(upload.original_path).is_file():
                raise ValueError(f"Original file is missing: {upload.file_name}.")

            source_frame = read_discovery_file(upload.original_path)
            column_meanings = _validated_column_meanings(
                request.column_meanings, source_frame, upload.file_name
            )

            if request.role in {"orders", "sales_line_items", "products", "customers", "suppliers", "product_supplier", "reference", "ignore"}:
                prepared.append((upload, request, source_frame, column_meanings, None, None, 0, []))
                continue

            selected = _selected(request.mapping, source_frame)
            if request.role == "sales_history":
                mapped = _map_sales(source_frame, selected, request)
            elif request.role == "inventory":
                mapped = _map_inventory(selected, request)
            elif request.role == "pricing":
                mapped = _map_pricing(selected, request)
            else:
                raise ValueError(f"Unsupported file role: {request.role}.")

            mapped_path = Path(upload.original_path).with_name(
                f"{upload.id}_{uuid.uuid4().hex[:10]}_mapped.csv"
            )
            temporary_path = mapped_path.with_suffix(".tmp")
            mapped.to_csv(temporary_path, index=False)
            temporary_paths.append(temporary_path)
            created_paths.append(mapped_path)
            prepared.append((upload, request, source_frame, column_meanings, mapped_path, temporary_path, len(mapped), list(mapped.columns)))

        results = []
        for upload, request, source_frame, column_meanings, mapped_path, temporary_path, accepted_rows, mapped_columns in prepared:
            mapping_record = {
                "dataset_id": dataset_id,
                "upload_id": upload.id,
                "file_name": upload.file_name,
                "file_role": request.role,
                "column_meanings": {
                    column_id: {
                        "column_name": str(source_frame.columns[int(column_id[1:])]),
                        "meaning": meaning,
                    }
                    for column_id, meaning in column_meanings.items()
                },
                "mapping": {
                    field: {
                        "column_id": column_id,
                        "column_name": str(source_frame.columns[int(column_id[1:])]),
                    }
                    for field, column_id in request.mapping.items()
                    if column_id
                },
                "sales_measure": request.sales_measure,
                "date_format": request.date_format,
                "single_location_confirmed": request.single_location_confirmed,
            }
            sidecar = Path(upload.original_path).with_name(
                f"{upload.id}_{uuid.uuid4().hex[:10]}_mapping.json"
            )
            created_paths.append(sidecar)
            sidecar.write_text(json.dumps(mapping_record, ensure_ascii=False, indent=2), encoding="utf-8")

            if request.role in {"orders", "sales_line_items", "products", "customers", "suppliers", "product_supplier", "reference", "ignore"}:
                upload.file_role = request.role
                upload.status = "ignored" if request.role == "ignore" else "reviewed"
                upload.mapped_path = None
                upload.rows_accepted = 0
                results.append({
                    "upload_id": upload.id,
                    "file_name": upload.file_name,
                    "role": request.role,
                    "status": upload.status,
                    "rows_accepted": 0,
                    "columns_reviewed": len(column_meanings),
                    "message": "All column meanings were saved. Original file preserved; this table role is recognized but not yet fed into the forecasting processor.",
                })
                continue

            temporary_path.replace(mapped_path)
            upload.mapped_path = str(mapped_path)
            upload.file_role = request.role
            upload.status = "ready"
            upload.rows_accepted = accepted_rows
            results.append({
                "upload_id": upload.id,
                "file_name": upload.file_name,
                "role": request.role,
                "status": "ready",
                "rows_accepted": accepted_rows,
                "columns_reviewed": len(column_meanings),
                "mapped_columns": mapped_columns,
                "message": "All column meanings were saved; selected business fields were validated and canonical data staged.",
            })

        # Store an auditable review record. Approved relationships are NOT
        # joined in this phase; the explicit record is required before any
        # future relationship-based processing can use them.
        relationship_review_path = discovery_path.with_name(f"{dataset_id}_relationship_review.json")
        relationship_review_path.write_text(json.dumps({
            "dataset_id": dataset_id,
            "business_id": user.business_id,
            "reviewed_at": pd.Timestamp.utcnow().isoformat(),
            "relationships": reviewed_relationships,
            "automatic_joins_performed": False,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        batch.status = "mapped"
        db.commit()
        can_process = any(item[1].role in {"sales_history", "inventory", "pricing"} for item in prepared)
        return {
            "status": "mapped",
            "dataset_id": dataset_id,
            "files": results,
            "can_process": can_process,
            "processable_files": sum(1 for item in prepared if item[1].role in {"sales_history", "inventory", "pricing"}),
            "relationships_reviewed": len(reviewed_relationships),
            "relationships_approved": sum(1 for item in reviewed_relationships if item["decision"] == "approve"),
            "relationships_rejected": sum(1 for item in reviewed_relationships if item["decision"] == "reject"),
            "automatic_joins_performed": False,
            "message": "Mappings were validated. Processable files are ready for business-data processing." if can_process else "Files were reviewed and preserved, but none contains a currently processable sales, inventory or pricing dataset.",
        }
    except (ValueError, ImportError) as error:
        db.rollback()
        for path in set(temporary_paths + created_paths):
            if path.exists():
                path.unlink()
        raise HTTPException(status_code=422, detail=str(error)) from error
    except Exception as error:
        db.rollback()
        for path in set(temporary_paths + created_paths):
            if path.exists():
                path.unlink()
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(status_code=500, detail="Could not save the confirmed data mappings.") from error
