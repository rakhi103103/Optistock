"""Authenticated discovery, mapping review and validation routes."""

from __future__ import annotations

import json
import uuid
import hashlib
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

SUPPORTED_ROLES = {"sales_history", "inventory", "pricing", "orders", "sales_line_items", "products", "customers", "suppliers", "product_supplier", "transactions", "holiday_calendar", "oil_prices", "store_info", "promotions", "purchase_orders", "purchase_order_items", "receipts", "returns", "stock_movements", "reference", "ignore"}
SUPPORTED_FIELDS = {
    "transaction_date",
    "product_id",
    "product_name",
    "category",
    "product_family",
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
    "customer_name",
    # Additional discovery concepts that are not yet canonical processor inputs.
    "customer_id",
    "invoice_id",
    "payment_method",
    "movement_type",
    "record_created_date",
    "minimum_order_quantity",
    "supply_frequency_days",
    "first_name",
    "last_name",
    "email",
    "phone",
    "address",
    "shipping_cost",
    "delivery_status", "ordered_quantity", "received_quantity",
    "accepted_quantity", "rejected_quantity", "return_quantity",
    "quantity_change", "return_reason",
    "subcategory", "brand", "unit_of_measure", "customer_type", "customer_segment",
    "status", "sales_channel", "supplier_type", "currency", "timezone", "price_reason",
    "tax_rate", "tax_amount", "discount_amount", "refund_amount", "reorder_point",
    "target_stock_days", "shelf_life_days", "perishable", "payment_terms_days",
    "movement_reference_type", "reference_id", "purchase_total", "supplier_sku", "store_name",
}


class FileMapping(BaseModel):
    upload_id: str
    role: Literal["sales_history", "inventory", "pricing", "orders", "sales_line_items", "products", "customers", "suppliers", "product_supplier", "transactions", "holiday_calendar", "oil_prices", "store_info", "promotions", "purchase_orders", "purchase_order_items", "receipts", "returns", "stock_movements", "reference", "ignore"]
    mapping: dict[str, str | None] = Field(default_factory=dict)
    column_meanings: dict[str, str] = Field(default_factory=dict)
    custom_meanings: dict[str, str] = Field(default_factory=dict)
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
    for field in ("product_id", "product_name", "product_family", "category"):
        if field in selected:
            return selected[field]
    return None


def _store_series(
    selected: dict[str, pd.Series],
    single_location_confirmed: bool,
) -> pd.Series:
    """Convert arbitrary store codes to stable internal integers.

    Numeric IDs retain their value. Text IDs receive deterministic positive
    codes so the existing forecasting/database schema can operate without
    rejecting perfectly valid values such as NYC-01 or Store-West. The source
    label is retained separately by _base_frame.
    """
    if "store_id" not in selected:
        if not single_location_confirmed:
            raise ValueError(
                "No store/branch column was selected. Confirm that this upload represents exactly one location."
            )
        return pd.Series(1, index=next(iter(selected.values())).index, dtype="int64")

    raw = selected["store_id"].astype("string").str.strip()
    numeric = pd.to_numeric(raw, errors="coerce")
    nonblank = raw.notna() & raw.ne("")
    all_numeric = bool((numeric[nonblank].notna()).all()) if nonblank.any() else False
    if all_numeric and nonblank.all() and (numeric > 0).all() and (numeric % 1 == 0).all():
        return numeric.astype("int64")

    def stable_code(value: str) -> int:
        # 31-bit positive key; collision detection below prevents silent aliasing.
        return int.from_bytes(hashlib.sha256(value.casefold().encode("utf-8")).digest()[:4], "big") % 2_000_000_000 + 1

    labels = raw[nonblank].drop_duplicates().astype(str)
    codes = {value: stable_code(value) for value in labels}
    reverse: dict[int, str] = {}
    for label, code in codes.items():
        if code in reverse and reverse[code] != label:
            raise ValueError("Two different store codes produced the same internal key. Please simplify the store identifiers.")
        reverse[code] = label
    return raw.map(lambda value: codes.get(str(value)) if pd.notna(value) and str(value).strip() else np.nan).astype("Float64")


def _numeric(series: pd.Series, label: str, allow_negative: bool = False) -> pd.Series:
    """Parse numeric data without inventing values for missing/invalid cells.

    Callers decide whether invalid rows are fatal, excluded, or retained as
    unknown based on the semantic role of the field.
    """
    text = series.astype("string").str.strip().str.lower()
    text = text.str.replace(r"[,₹$€£%]", "", regex=True)
    text = text.replace({"": pd.NA, "na": pd.NA, "n/a": pd.NA, "null": pd.NA, "none": pd.NA, "-": pd.NA})
    text = text.map({"true": "1", "yes": "1", "y": "1", "false": "0", "no": "0", "n": "0"}).fillna(text)
    values = pd.to_numeric(text, errors="coerce")
    invalid = values.notna() & (~np.isfinite(values.fillna(0)) | ((values < 0) & (not allow_negative)))
    return values.mask(invalid).astype(float)


def _base_frame(
    selected: dict[str, pd.Series],
    single_location_confirmed: bool,
) -> pd.DataFrame:
    product = _product_series(selected)
    if product is None:
        raise ValueError("Select a product ID, product name or category column.")
    product_label = product.astype("string").str.strip().replace("", pd.NA)
    store = _store_series(selected, single_location_confirmed)
    store_label = (selected["store_id"].astype("string").str.strip().replace("", pd.NA)
                   if "store_id" in selected else pd.Series("Single location", index=product.index, dtype="string"))
    return pd.DataFrame({
        "family": product_label,
        "store_nbr": store,
        "product_source_label": product_label,
        "store_source_label": store_label,
    })



def _parse_dates(series: pd.Series, date_format: str) -> pd.Series:
    """Parse ISO/year-first dates automatically; ask only for true ambiguity."""
    raw_dates = series.astype("string").str.strip()
    parsed = pd.Series(pd.NaT, index=raw_dates.index, dtype="datetime64[ns]")
    iso_mask = raw_dates.str.match(r"^\d{4}-\d{2}-\d{2}(?:$|[Tt\s])", na=False)

    if iso_mask.any():
        try:
            parsed.loc[iso_mask] = pd.to_datetime(raw_dates.loc[iso_mask], errors="coerce", format="ISO8601")
        except (TypeError, ValueError):
            parsed.loc[iso_mask] = pd.to_datetime(raw_dates.loc[iso_mask], errors="coerce", yearfirst=True)

    remaining_mask = ~iso_mask
    remaining = raw_dates.loc[remaining_mask]
    if not remaining.empty:
        def parse(day_first: bool) -> pd.Series:
            try:
                return pd.to_datetime(remaining, errors="coerce", format="mixed", dayfirst=day_first)
            except (TypeError, ValueError):
                return pd.to_datetime(remaining, errors="coerce", dayfirst=day_first)

        if date_format == "day_first":
            parsed.loc[remaining_mask] = parse(True)
        elif date_format == "month_first":
            parsed.loc[remaining_mask] = parse(False)
        else:
            month_first, day_first = parse(False), parse(True)
            ambiguous = month_first.notna() & day_first.notna() & (month_first != day_first)
            if ambiguous.any():
                examples = remaining.loc[ambiguous].drop_duplicates().head(3).tolist()
                raise ValueError(
                    "The date values are ambiguous between day-first and month-first formats. "
                    "Choose the correct date format for this file. Examples: " + ", ".join(map(str, examples))
                )
            parsed.loc[remaining_mask] = month_first.fillna(day_first)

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
        raise ValueError("A generic sales column and a specifically identified quantity/revenue column are both selected. Map only the intended forecast target.")

    result = _base_frame(selected, request.single_location_confirmed)
    raw_dates = selected["transaction_date"].astype("string").str.strip()
    try:
        result["date"] = _parse_dates(raw_dates, request.date_format)
    except ValueError:
        # Invalid/missing dates are row-level data-quality issues, not a reason
        # to discard an otherwise useful upload. Ambiguous formats remain fatal.
        if request.date_format == "auto":
            month_first = pd.to_datetime(raw_dates, errors="coerce", format="mixed", dayfirst=False)
            day_first = pd.to_datetime(raw_dates, errors="coerce", format="mixed", dayfirst=True)
            ambiguous = month_first.notna() & day_first.notna() & (month_first != day_first)
            if ambiguous.any():
                raise
        result["date"] = pd.to_datetime(raw_dates, errors="coerce", format="mixed", dayfirst=request.date_format == "day_first")

    if "quantity_sold" in selected:
        target_field, measure = "quantity_sold", "units"
    elif "revenue" in selected:
        target_field, measure = "revenue", "revenue"
    else:
        target_field, measure = "sales_measure", request.sales_measure
        if measure not in {"units", "revenue"}:
            raise ValueError("Choose whether the generic sales column represents units or revenue.")

    result["sales"] = _numeric(selected[target_field], target_field, allow_negative=True)
    result["sales_measure"] = measure
    if "revenue" in selected and target_field != "revenue":
        result["revenue"] = _numeric(selected["revenue"], "revenue")

    optional_map = {"unit_price": "current_price", "unit_cost": "unit_cost",
                    "current_stock": "current_stock", "lead_time_days": "lead_time_days",
                    "pack_size": "pack_size", "discount": "onpromotion"}
    for source_field, target_field in optional_map.items():
        if source_field in selected:
            result[target_field] = _numeric(selected[source_field], source_field)
    if "supplier_name" in selected:
        result["supplier_name"] = selected["supplier_name"].astype("string").str.strip().replace("", pd.NA)

    required_valid = result["date"].notna() & result["sales"].notna() & result["family"].notna() & result["store_nbr"].notna()
    invalid_count = int((~required_valid).sum())
    result = result.loc[required_valid].copy()
    if result.empty:
        raise ValueError("No usable sales rows remain. Check the selected date, product/store identifiers and sales measure.")
    result["store_nbr"] = result["store_nbr"].astype("int64")
    result["family"] = result["family"].astype(str)
    result.attrs["cleaning_report"] = {
        **_source_quality_report(frame), "original_rows": len(frame),
        "accepted_rows": len(result), "excluded_rows": invalid_count,
        "issues": ([{"issue": "missing_or_invalid_required_sales_fields", "count": invalid_count,
                     "action": "excluded_only_affected_rows; original_source_preserved"}] if invalid_count else []),
        "optional_missing_values": {field: int(result[col].isna().sum()) for field, col in optional_map.items() if col in result},
        "original_preserved": True, "automatic_cleaning": True,
    }
    return result



def _source_quality_report(frame: pd.DataFrame) -> dict:
    """Summarize data quality across every source column without altering source data."""
    column_issues = []
    for position, name in enumerate(frame.columns):
        series = frame.iloc[:, position]
        missing = int(series.isna().sum())
        if missing:
            column_issues.append({
                "column": str(name),
                "issue": "missing_values",
                "count": missing,
                "action": "retained_in_original_source_and_handled_by_field_policy",
            })
    return {
        "original_rows": len(frame),
        "missing_cells": int(frame.isna().sum().sum()),
        "duplicate_rows": int(frame.duplicated().sum()),
        "column_issues": column_issues,
        "original_preserved": True,
        "automatic_cleaning": True,
    }

def _map_inventory(
    selected: dict[str, pd.Series],
    request: FileMapping,
) -> pd.DataFrame:
    """Create a safe inventory frame and report automatic quality handling.

    Missing stock is never guessed or replaced with zero. Rows without a valid
    stock quantity are excluded from operational inventory calculations while
    the untouched source upload remains available for audit and correction.
    Optional numeric attributes may remain null without blocking stock sync.
    """
    if "current_stock" not in selected:
        raise ValueError("Inventory requires a current stock / on-hand quantity column.")
    result = _base_frame(selected, request.single_location_confirmed)
    original_rows = len(result)
    quality_issues = []

    stock = _numeric(selected["current_stock"], "current_stock")
    invalid_stock = stock.isna() | ~np.isfinite(stock.fillna(0)) | (stock < 0)
    invalid_identity = result["family"].isna() | result["store_nbr"].isna()
    invalid_stock = invalid_stock | invalid_identity
    invalid_count = int(invalid_stock.sum())
    if invalid_count:
        quality_issues.append({
            "column": "current_stock",
            "issue": "missing_or_invalid_stock_quantity",
            "count": invalid_count,
            "action": "excluded_rows_from_inventory_calculations",
            "reason": "A missing stock quantity cannot safely be guessed or treated as zero.",
        })
    result = result.loc[~invalid_stock].copy()
    result["current_stock"] = stock.loc[~invalid_stock].astype(float)

    if "transaction_date" in selected:
        raw_dates = selected["transaction_date"].loc[result.index]
        parsed = pd.to_datetime(raw_dates, errors="coerce", format="mixed")
        bad_dates = parsed.isna()
        if bad_dates.any():
            quality_issues.append({"column": "transaction_date", "issue": "invalid_date", "count": int(bad_dates.sum()), "action": "excluded_rows_from_inventory_calculations"})
            result = result.loc[~bad_dates].copy()
            parsed = parsed.loc[~bad_dates]
        result["date"] = parsed

    for source_field, target_field in {
        "unit_cost": "unit_cost",
        "unit_price": "current_price",
        "lead_time_days": "lead_time_days",
        "pack_size": "pack_size",
    }.items():
        if source_field in selected:
            values = _numeric(selected[source_field].loc[result.index], source_field)
            invalid = values.isna() | ~np.isfinite(values.fillna(0)) | (values < 0)
            if invalid.any():
                quality_issues.append({
                    "column": source_field,
                    "issue": "missing_or_invalid_optional_numeric_value",
                    "count": int(invalid.sum()),
                    "action": "retained_as_unknown_not_used_in_calculation",
                })
            result[target_field] = values.where(~invalid, np.nan).astype(float)
    if "supplier_name" in selected:
        names = selected["supplier_name"].loc[result.index].astype("string").str.strip()
        result["supplier_name"] = names.replace("", pd.NA)

    result.attrs["cleaning_report"] = {
        **_source_quality_report(pd.DataFrame(selected)),
        "original_rows": original_rows,
        "accepted_rows": len(result),
        "excluded_rows": original_rows - len(result),
        "issues": quality_issues,
        "original_preserved": True,
        "automatic_cleaning": True,
    }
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
        result["supplier_name"] = selected["supplier_name"].astype("string").str.strip().replace("", pd.NA)
    invalid = result["current_price"].isna() | result["family"].isna() | result["store_nbr"].isna()
    result = result.loc[~invalid].copy()
    if result.empty:
        raise ValueError("No usable pricing rows remain. Valid product/store identifiers and selling prices are required.")
    result["store_nbr"] = result["store_nbr"].astype("int64")
    result["family"] = result["family"].astype(str)
    result.attrs["cleaning_report"] = {
        "original_rows": len(selected["unit_price"]), "accepted_rows": len(result),
        "excluded_rows": int(invalid.sum()), "original_preserved": True,
        "issues": ([{"issue": "missing_or_invalid_price_or_product_key", "count": int(invalid.sum()),
                     "action": "excluded_only_affected_rows"}] if invalid.any() else []),
        "optional_missing_values": {"unit_cost": int(result["unit_cost"].isna().sum())} if "unit_cost" in result else {},
    }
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
            expected_column_ids = {f"c{position}" for position in range(source_frame.shape[1])}
            invalid_custom_ids = set(request.custom_meanings) - expected_column_ids
            if invalid_custom_ids:
                raise ValueError(
                    f"Custom meanings contain invalid columns in '{upload.file_name}': "
                    + ", ".join(sorted(invalid_custom_ids))
                )
            custom_meanings = {
                key: str(value).strip()[:120]
                for key, value in request.custom_meanings.items()
                if str(value).strip()
            }
            for key in custom_meanings:
                if column_meanings.get(key) != "other_attribute":
                    raise ValueError(
                        f"Set the meaning of {upload.file_name} column {key} to 'Other business attribute' before adding a custom description."
                    )

            preserved_roles = {"orders", "sales_line_items", "products", "customers", "suppliers", "product_supplier", "transactions", "holiday_calendar", "oil_prices", "store_info", "promotions", "purchase_orders", "purchase_order_items", "receipts", "returns", "stock_movements", "reference", "ignore"}
            if request.role in preserved_roles:
                prepared.append((upload, request, source_frame, column_meanings, custom_meanings, None, None, 0, [], {**_source_quality_report(source_frame), "accepted_rows": len(source_frame), "excluded_rows": 0, "issues": [], "original_preserved": True, "automatic_cleaning": True}))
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
            prepared.append((upload, request, source_frame, column_meanings, custom_meanings, mapped_path, temporary_path, len(mapped), list(mapped.columns), {**_source_quality_report(source_frame), **mapped.attrs.get("cleaning_report", {}), "original_rows": len(source_frame), "accepted_rows": len(mapped), "excluded_rows": len(source_frame) - len(mapped), "original_preserved": True, "automatic_cleaning": True}))

        results = []
        for upload, request, source_frame, column_meanings, custom_meanings, mapped_path, temporary_path, accepted_rows, mapped_columns, cleaning_report in prepared:
            mapping_record = {
                "dataset_id": dataset_id,
                "upload_id": upload.id,
                "file_name": upload.file_name,
                "file_role": request.role,
                "column_meanings": {
                    column_id: {
                        "column_name": str(source_frame.columns[int(column_id[1:])]),
                        "meaning": meaning,
                        "custom_description": custom_meanings.get(column_id),
                    }
                    for column_id, meaning in column_meanings.items()
                },
                "custom_meanings": custom_meanings,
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

            if request.role in preserved_roles:
                upload.file_role = request.role
                is_supporting_table = request.role in {"transactions", "holiday_calendar", "oil_prices", "store_info"}
                upload.status = "ignored" if request.role == "ignore" else ("ready" if is_supporting_table else "reviewed")
                upload.mapped_path = upload.original_path if is_supporting_table else None
                # These normalized source tables are intentionally preserved
                # raw until approved relationships are integrated. They are
                # still validated source rows, not empty files. Only an
                # explicitly ignored file reports zero accepted rows.
                preserved_rows = 0 if request.role == "ignore" else len(source_frame)
                upload.rows_accepted = preserved_rows
                results.append({
                    "upload_id": upload.id,
                    "file_name": upload.file_name,
                    "role": request.role,
                    "status": upload.status,
                    "rows_accepted": preserved_rows,
                    "columns_reviewed": len(column_meanings),
                    "custom_fields_described": len(custom_meanings),
                    "cleaning_report": cleaning_report,
                    "message": ("File explicitly ignored; original source preserved." if request.role == "ignore" else
                                f"{preserved_rows} source rows validated and preserved for relationship-aware integration. No rows were discarded or pre-aggregated at this stage."),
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
                "custom_fields_described": len(custom_meanings),
                "mapped_columns": mapped_columns,
                "cleaning_report": cleaning_report,
                "message": "All column meanings were saved; safe automatic cleaning was applied and canonical data staged. Original source file preserved.",
            })

        # Store an auditable review record. The processing route consumes only
        # relationships explicitly approved in this review.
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
        processable_roles = {"sales_history", "inventory", "pricing", "products"}
        can_process = any(item[1].role in processable_roles for item in prepared)
        return {
            "status": "mapped",
            "dataset_id": dataset_id,
            "files": results,
            "can_process": can_process,
            "processable_files": sum(1 for item in prepared if item[1].role in processable_roles),
            "relationships_reviewed": len(reviewed_relationships),
            "relationships_approved": sum(1 for item in reviewed_relationships if item["decision"] == "approve"),
            "relationships_rejected": sum(1 for item in reviewed_relationships if item["decision"] == "reject"),
            "automatic_cleaning_applied": True,
            "original_files_preserved": True,
            "automatic_joins_performed": False,
            "message": "Mappings and approved relationships were validated. Processing will integrate only approved, cardinality-safe relationships." if can_process else "Files were reviewed and preserved, but there is not yet a processable sales or inventory dataset.",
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
