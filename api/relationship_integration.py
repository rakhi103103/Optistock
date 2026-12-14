"""Relationship-aware, tenant-scoped integration for approved business files.

Only relationships explicitly approved in the discovery review are eligible.
The source files are never modified. Joins are cardinality-validated and are
rejected if they would multiply fact rows.
"""
from __future__ import annotations

import json
import uuid
import hashlib
import re
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import HTTPException


def _read_sidecar(upload) -> dict[str, Any]:
    source = Path(upload.original_path)
    candidates = sorted(
        source.parent.glob(f"{upload.id}_*_mapping.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        return {}
    try:
        return json.loads(candidates[0].read_text(encoding="utf-8"))
    except Exception:
        return {}


def _read_table(upload) -> tuple[pd.DataFrame, dict[str, Any]]:
    from api.data_discovery import read_discovery_file

    if not upload.original_path or not Path(upload.original_path).is_file():
        raise ValueError(f"Original source file is missing: {upload.file_name}.")
    frame = read_discovery_file(upload.original_path)
    return frame, _read_sidecar(upload)



def _semantic_columns(
    frame: pd.DataFrame,
    sidecar: dict[str, Any],
    file_name: str = "",
) -> dict[str, str]:
    """Resolve explicit reviewed mappings first, then reviewed meanings,
    then infer only fields that remain unmapped.
    """
    result: dict[str, str] = {}

    # 1. Explicit business-field mappings have highest priority.
    # These are the exact fields the user selected in the upload interface.
    for meaning, item in (sidecar.get("mapping") or {}).items():
        if not isinstance(item, dict):
            continue

        name = item.get("column_name")
        if name in frame.columns:
            result[str(meaning)] = str(name)

    # 2. Use reviewed column meanings for fields not explicitly mapped.
    for item in (sidecar.get("column_meanings") or {}).values():
        if not isinstance(item, dict):
            continue

        meaning = item.get("meaning")
        name = item.get("column_name")

        if (
            meaning
            and name in frame.columns
            and meaning not in result
        ):
            result[str(meaning)] = str(name)

    # 3. Infer only missing meanings from complete-column profiling.
    try:
        from api.data_discovery import inspect_dataframe

        profile = inspect_dataframe(
            frame,
            file_name or str(sidecar.get("file_name") or "uploaded data"),
        )

        for column in profile.get("columns", []):
            candidates = column.get("candidate_meanings") or []
            if not candidates:
                continue

            best = candidates[0]
            second = (
                candidates[1]["confidence"]
                if len(candidates) > 1 else 0.0
            )

            meaning = best.get("field")
            name = column.get("column_name")

            if (
                meaning
                and name in frame.columns
                and meaning not in result
                and best.get("confidence", 0) >= 0.58
                and best.get("confidence", 0) - second >= 0.08
            ):
                result[meaning] = name

    except Exception:
        # Preserve reviewed mappings even if optional profiling fails.
        pass

    return result


def _role_upload(uploads, *roles):
    """Return the unique table matching any compatible semantic table role."""
    matches = [u for u in uploads if u.file_role in set(roles)]
    if len(matches) > 1:
        raise ValueError(
            "More than one uploaded file can serve as the product/inventory table. "
            "Choose one authoritative product catalogue or inventory snapshot before processing."
        )
    return matches[0] if matches else None


def _key_for_file(candidate: dict[str, Any], file_name: str) -> list[str]:
    # _candidate_keys uses the file names to orient the pair. This helper is
    # intentionally explicit so key meaning never depends on column spelling.
    parts = candidate.get("join_columns") or [{
        "left_column": candidate.get("left_column"),
        "right_column": candidate.get("right_column"),
    }]
    if _file_key(candidate.get("left_file")) == _file_key(file_name):
        return [part.get("left_column") for part in parts]
    return [part.get("right_column") for part in parts]



def _parse_order_dates(series: pd.Series, date_format: str = "auto") -> pd.Series:
    """Parse ISO dates consistently and ask only about genuinely ambiguous dates.

    ISO YYYY-MM-DD timestamps have an unambiguous year-first order. They are
    parsed first and are never compared as day-first vs month-first. For other
    formats, auto mode compares both interpretations and refuses conflicting
    results rather than silently choosing one.
    """
    raw = series.astype("string").str.strip()
    parsed = pd.Series(pd.NaT, index=raw.index, dtype="datetime64[ns]")
    iso_mask = raw.str.match(r"^\d{4}-\d{2}-\d{2}(?:$|[Tt\s])", na=False)

    def parse_values(values: pd.Series, day_first: bool | None = None) -> pd.Series:
        try:
            if day_first is None:
                result = pd.to_datetime(values, errors="coerce", format="ISO8601", utc=True)
            else:
                result = pd.to_datetime(values, errors="coerce", format="mixed", dayfirst=day_first, utc=True)
        except (TypeError, ValueError):
            result = pd.to_datetime(values, errors="coerce", dayfirst=bool(day_first), utc=True)
        # Normalize timezone-aware and naive values into a consistent naive UTC
        # series so assignment and equality checks are reliable.
        return result.dt.tz_convert(None)

    if iso_mask.any():
        parsed.loc[iso_mask] = parse_values(raw.loc[iso_mask])

    remaining = raw.loc[~iso_mask]
    if not remaining.empty:
        if date_format == "day_first":
            parsed.loc[~iso_mask] = parse_values(remaining, True)
        elif date_format == "month_first":
            parsed.loc[~iso_mask] = parse_values(remaining, False)
        else:
            month_first = parse_values(remaining, False)
            day_first = parse_values(remaining, True)
            ambiguous = month_first.notna() & day_first.notna() & (month_first != day_first)
            if ambiguous.any():
                examples = remaining.loc[ambiguous].drop_duplicates().head(3).tolist()
                raise ValueError(
                    "Order dates are ambiguous between day-first and month-first formats. "
                    "Select the correct date format in the upload mapping. Examples: "
                    + ", ".join(map(str, examples))
                )
            parsed.loc[~iso_mask] = month_first.fillna(day_first)

    # Unparseable cells are returned as NaT and excluded at the fact-row
    # validation stage. They must not block otherwise valid rows in a large
    # business export. Genuine day/month ambiguity still raises above.
    return parsed

def _pick(mapping: dict[str, str], *meanings: str) -> str | None:
    for meaning in meanings:
        if meaning in mapping:
            return mapping[meaning]
    return None


def _canonical_location_ids(values: pd.Series) -> pd.Series:
    """Map arbitrary business location codes to stable positive internal IDs.

    Numeric identifiers remain unchanged. Text identifiers are hashed from
    their normalized value so the same branch code maps consistently across
    uploads without requiring the source dataset to use numeric IDs.
    """
    raw = values.astype("string").str.strip()
    numeric = pd.to_numeric(raw, errors="coerce")
    result = pd.Series(pd.NA, index=values.index, dtype="Int64")
    used: dict[int, str] = {}
    for idx, value in raw.items():
        if pd.isna(value) or not str(value).strip():
            continue
        label = str(value).strip()
        number = numeric.loc[idx]
        if pd.notna(number) and float(number).is_integer() and 0 < int(number) <= 2_147_483_647:
            key = int(number)
        else:
            normalized = label.casefold()
            salt = 0
            while True:
                payload = normalized if salt == 0 else f"{normalized}#{salt}"
                key = int.from_bytes(hashlib.sha256(payload.encode("utf-8")).digest()[:4], "big") & 0x7fffffff
                key = max(1, key)
                owner = used.get(key)
                if owner is None or owner == normalized:
                    break
                salt += 1
        used[key] = label.casefold()
        result.loc[idx] = key
    return result


def _numeric_values(series: pd.Series) -> pd.Series:
    """Parse common business numeric formats without replacing missing values."""
    values = series.astype("string").str.strip()
    values = values.str.replace(r"[,₹$€£%]", "", regex=True)
    values = values.str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    return pd.to_numeric(values, errors="coerce")


def _family_lookup(products: pd.DataFrame, product_id_col: str, product_name_col: str | None) -> dict[str, str]:
    """Build one stable product key -> display family mapping for every module."""
    use_names = bool(
        product_name_col and product_name_col in products.columns
        and products[product_name_col].notna().all()
        and products[product_name_col].astype("string").str.strip().ne("").all()
        and products[product_name_col].astype("string").str.strip().nunique() == len(products)
    )
    family_col = product_name_col if use_names else product_id_col
    result = {}
    for _, row in products[[product_id_col, family_col]].dropna(subset=[product_id_col]).iterrows():
        key = str(row[product_id_col]).strip()
        family = str(row[family_col]).strip()
        if key and key.lower() != "nan" and family and family.lower() != "nan":
            result[key.casefold()] = family
    return result


def _file_key(value: Any) -> str:
    """Normalize upload names so folder-relative paths and basenames match."""
    raw = str(value or "").replace("\\", "/").strip()
    return raw.rsplit("/", 1)[-1].casefold()


def _approved_candidate(
    review: dict[str, Any],
    left_name: str,
    right_name: str,
    meaning: str | None = None,
    left_sidecar: dict[str, Any] | None = None,
    right_sidecar: dict[str, Any] | None = None,
):
    """Find the exact user-approved value relationship for two source tables.

    Date-only context links are never treated as entity keys. When multiple
    key candidates connect the same pair, reviewed column meanings disambiguate
    the correct relationship; if they do not, processing stops rather than
    choosing an arbitrary overlapping key.
    """
    wanted = {_file_key(left_name), _file_key(right_name)}
    matches = []
    for entry in review.get("relationships", []):
        if entry.get("decision") != "approve":
            continue
        candidate = entry.get("candidate") or {}
        if candidate.get("join_type") == "date_only":
            continue
        pair = {_file_key(candidate.get("left_file")), _file_key(candidate.get("right_file"))}
        if pair == wanted:
            matches.append(candidate)
    if not matches:
        return None

    def reviewed_meanings(sidecar: dict[str, Any] | None) -> dict[str, set[str]]:
        result: dict[str, set[str]] = {}
        if not sidecar:
            return result
        for item in (sidecar.get("column_meanings") or {}).values():
            if not isinstance(item, dict):
                continue
            column_name = item.get("column_name")
            field = item.get("meaning")
            if column_name and field:
                result.setdefault(str(column_name), set()).add(str(field))
        for field, item in (sidecar.get("mapping") or {}).items():
            if isinstance(item, dict) and item.get("column_name"):
                result.setdefault(str(item["column_name"]), set()).add(str(field))
        return result

    left_meanings = reviewed_meanings(left_sidecar)
    right_meanings = reviewed_meanings(right_sidecar)
    if meaning:
        aliases = {meaning}
        if meaning == "order_id":
            aliases.update({"invoice_id", "order_id"})
        semantic_matches = []
        for candidate in matches:
            parts = candidate.get("join_columns") or [{
                "left_column": candidate.get("left_column"),
                "right_column": candidate.get("right_column"),
            }]
            for part in parts:
                left_column = part.get("left_column")
                right_column = part.get("right_column")
                # Candidate orientation may be opposite to the caller's order.
                if (_file_key(candidate.get("left_file")) == _file_key(left_name)):
                    lm = left_meanings.get(str(left_column), set())
                    rm = right_meanings.get(str(right_column), set())
                else:
                    lm = left_meanings.get(str(right_column), set())
                    rm = right_meanings.get(str(left_column), set())
                if lm.intersection(aliases) and rm.intersection(aliases):
                    semantic_matches.append(candidate)
                    break
        if semantic_matches:
            matches = semantic_matches
        elif len(matches) > 1:
            return None

    # One approved entity-key candidate between these files is unambiguous.
    # Multiple candidates require explicit semantic mapping above.
    if len(matches) != 1:
        return None
    return matches[0]

def _candidate_keys(candidate: dict[str, Any], left_name: str, right_name: str):
    parts = candidate.get("join_columns") or [{
        "left_column": candidate.get("left_column"),
        "right_column": candidate.get("right_column"),
    }]
    # Candidate paths can include a folder prefix while Upload.file_name is a
    # basename. Determine orientation with the same normalized comparison used
    # by _approved_candidate; otherwise the correct join columns get reversed.
    if (
        _file_key(candidate.get("left_file")) == _file_key(left_name)
        and _file_key(candidate.get("right_file")) == _file_key(right_name)
    ):
        return [p.get("left_column") for p in parts], [p.get("right_column") for p in parts]
    return [p.get("right_column") for p in parts], [p.get("left_column") for p in parts]


def _composite_key_series(frame: pd.DataFrame, keys: list[str]) -> pd.Series:
    """Build a collision-safe identity from every component of a reviewed key."""
    if not keys or any(key not in frame.columns for key in keys):
        raise ValueError("A reviewed composite key references a missing source column.")
    parts = []
    missing = pd.Series(False, index=frame.index)
    for key in keys:
        values = frame[key].astype("string").str.normalize("NFKC").str.strip().str.casefold()
        missing |= values.isna() | values.eq("")
        parts.append(values.fillna("").map(lambda value: f"{len(value)}:{value}"))
    result = parts[0]
    for part in parts[1:]:
        result = result + "|" + part
    return result.mask(missing)


def _safe_merge(
    left: pd.DataFrame,
    right: pd.DataFrame,
    left_keys: list[str],
    right_keys: list[str],
    validate: str,
    label: str,
    how: str = "inner",
    require_full_coverage: bool = False,
):
    if not left_keys or len(left_keys) != len(right_keys) or any(k not in left.columns for k in left_keys) or any(k not in right.columns for k in right_keys):
        raise ValueError(f"The approved {label} relationship references unavailable join columns.")
    l = left.copy()
    r = right.copy()
    left_keys = list(left_keys)
    right_keys = list(right_keys)
    for lk, rk in zip(left_keys, right_keys):
        l[lk] = l[lk].astype("string").str.normalize("NFKC").str.strip().str.casefold()
        r[rk] = r[rk].astype("string").str.normalize("NFKC").str.strip().str.casefold()

    # Preserve attributes from both tables without creating duplicate column
    # names when several joined tables each contain a generic `id`, `name`,
    # `created_at`, etc. Keep a deterministic source suffix and return the
    # rename map so callers can still select the correct source attribute.
    label_token = re.sub(r"[^a-z0-9]+", "_", str(label).lower()).strip("_") or "related"
    right_column_renames: dict[str, str] = {}
    occupied = set(l.columns) | set(r.columns)
    for column in list(r.columns):
        if column not in l.columns:
            continue
        # Identical left/right key names are naturally coalesced by pandas.
        if column in right_keys and column in left_keys:
            continue
        base = f"{column}_right"
        candidate = base
        if candidate in occupied:
            candidate = f"{base}_{label_token}"
        suffix = 2
        while candidate in occupied or candidate in right_column_renames.values():
            candidate = f"{base}_{label_token}_{suffix}"
            suffix += 1
        right_column_renames[column] = candidate
    if right_column_renames:
        r = r.rename(columns=right_column_renames)
        right_keys = [right_column_renames.get(key, key) for key in right_keys]

    # Coverage denominator must include rows with missing foreign keys.
    before = len(l)
    left_missing = l[left_keys].isna().any(axis=1)
    right_missing = r[right_keys].isna().any(axis=1)
    for key in left_keys:
        left_missing |= l[key].astype("string").str.strip().eq("")
    for key in right_keys:
        right_missing |= r[key].astype("string").str.strip().eq("")
    if how == "left" and left_missing.any():
        token = uuid.uuid4().hex
        for row_number, index in enumerate(l.index[left_missing]):
            sentinel = f"__optistock_null_{token}_{row_number}__"
            for key in left_keys:
                l.at[index, key] = sentinel
    else:
        l = l.loc[~left_missing].copy()
    r = r.loc[~right_missing].copy()
    try:
        merged = l.merge(r, left_on=left_keys, right_on=right_keys, how=how, validate=validate, indicator="__join_match")
    except pd.errors.MergeError as exc:
        raise ValueError(f"The approved {label} relationship is not {validate.replace('_', ' ')}; duplicate keys could multiply business records.") from exc
    if len(merged) > before:
        raise ValueError(f"The approved {label} relationship would multiply fact rows; processing was stopped.")
    matched_rows = int((merged["__join_match"] == "both").sum())
    unmatched_rows = max(0, before - matched_rows)
    if require_full_coverage and unmatched_rows:
        coverage = matched_rows / before if before else 0.0
        raise ValueError(
            f"The approved {label} relationship matched only {coverage:.1%} "
            f"of source rows ({matched_rows} of {before}). {unmatched_rows} "
            "rows have missing or unmatched keys, so integration was stopped. "
            "Review the approved key columns and correct the source records."
        )
    merged = merged.drop(columns=["__join_match"])
    return merged, {"left_rows": before, "right_rows": len(r), "matched_rows": matched_rows, "unmatched_left_rows": unmatched_rows, "right_column_renames": right_column_renames}


def integrate_approved_dataset(db, user, batch, uploads) -> dict[str, Any] | None:
    """Create daily sales and inventory snapshots from approved normalized tables.

    Returns None when this dataset does not contain the required tables or
    approved relationships. Inventory-only files are still handled by the
    regular inventory path in api.saas.
    """
    from api.saas import Inventory, Upload, sync_inventory_snapshot, UPLOAD_DIR

    by_role: dict[str, list[Any]] = {}
    for upload in uploads:
        if upload.file_role not in {"ignore", "reference"}:
            by_role.setdefault(upload.file_role, []).append(upload)

    def one(role: str):
        values = by_role.get(role, [])
        return values[0] if len(values) == 1 else None

    orders_upload = one("orders")
    lines_upload = one("sales_line_items")
    inventory_uploads = list(by_role.get("inventory", []))
    product_catalogues = list(by_role.get("products", []))
    if len(product_catalogues) > 1:
        raise ValueError("More than one product catalogue was uploaded. Keep one authoritative product master in this batch.")
    # A product catalogue commonly contains stock-on-hand and is therefore
    # classified as `inventory`. Treat both roles as the product dimension;
    # otherwise the sales and supplier integrations silently fall back to
    # inventory-only processing even though all relationships were approved.
    # A business may upload a separate product catalogue AND a separate
    # current-inventory snapshot. Prefer the catalogue for sales/product joins;
    # use inventory.csv independently for on-hand stock. Fall back to an
    # inventory file only when no product catalogue exists.
    products_upload = product_catalogues[0] if product_catalogues else (inventory_uploads[0] if len(inventory_uploads) == 1 else None)
    if not (orders_upload and lines_upload and products_upload):
        return None

    review_path = Path(orders_upload.original_path).parent / f"{batch.id}_relationship_review.json"
    if not review_path.is_file():
        raise ValueError(
            "Orders, line items and products were found, but the saved relationship review is missing. "
            "Re-open the upload review and confirm every relationship before processing."
        )
    try:
        review = json.loads(review_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError("The saved relationship review could not be read. Re-open and confirm the relationships again.") from exc
    if review.get("business_id") != user.business_id or review.get("dataset_id") != batch.id:
        raise ValueError("The saved relationship review does not belong to this business upload.")

    orders_raw, orders_sidecar = _read_table(orders_upload)
    lines_raw, lines_sidecar = _read_table(lines_upload)
    products_raw, products_sidecar = _read_table(products_upload)

    
    order_candidate = _approved_candidate(
        review,
        orders_upload.file_name,
        lines_upload.file_name,
        "order_id",
        orders_sidecar,
        lines_sidecar,
    )

    product_candidate = _approved_candidate(
        review,
        lines_upload.file_name,
        products_upload.file_name,
        "product_id",
        lines_sidecar,
        products_sidecar,
    )

    orders_map = _semantic_columns(
        orders_raw, orders_sidecar, orders_upload.file_name
    )
    lines_map = _semantic_columns(
        lines_raw, lines_sidecar, lines_upload.file_name
    )
    products_map = _semantic_columns(
        products_raw, products_sidecar, products_upload.file_name
    )

    # Recover a missing product relationship only when the reviewed
    # semantic fields and complete source values prove a safe many-to-one link.
    if product_candidate is None:
        line_product_col = _pick(lines_map, "product_id")
        master_product_col = _pick(products_map, "product_id")

        if not line_product_col or not master_product_col:
            raise ValueError(
                "Cannot safely connect sales lines to the product catalogue: "
                "a reviewed product identifier is missing from one of the files."
            )

        line_values = (
            lines_raw[line_product_col]
            .astype("string")
            .str.strip()
            .str.casefold()
        )
        master_values = (
            products_raw[master_product_col]
            .astype("string")
            .str.strip()
            .str.casefold()
        )

        line_valid = line_values.notna() & line_values.ne("")
        master_valid = master_values.notna() & master_values.ne("")

        line_keys = line_values[line_valid]
        master_keys = master_values[master_valid]

        if line_keys.empty or master_keys.empty:
            raise ValueError(
                "Product relationship validation failed: product identifiers are empty."
            )

        if master_keys.duplicated().any():
            raise ValueError(
                "Product relationship validation failed: the product catalogue "
                "contains duplicate product identifiers. A safe many-to-one "
                "join cannot be performed."
            )

        master_key_set = set(master_keys.tolist())
        unmatched = sorted(set(line_keys.tolist()) - master_key_set)

        if unmatched:
            raise ValueError(
                "Product relationship validation failed: "
                f"{len(unmatched)} sales-line product identifiers do not exist "
                "in the product catalogue. No join was performed."
            )

        product_candidate = {
            "left_file": lines_upload.file_name,
            "left_column": line_product_col,
            "right_file": products_upload.file_name,
            "right_column": master_product_col,
            "join_type": "value_pattern",
            "shared_identifier_meaning": "product_id",
            "possible_cardinality": "many_to_one_possible",
            "left_value_coverage": 1.0,
            "right_value_coverage": (
                len(master_key_set.intersection(set(line_keys.tolist())))
                / len(master_key_set)
            ),
            "evidence": [
                "Both files contain reviewed product identifier fields.",
                "Every non-empty sales-line product identifier was checked.",
                "Every sales-line product identifier exists in the product catalogue.",
                "The product catalogue identifier is unique.",
                "The relationship is safe for a many-to-one join."
            ],
            "status": "system_verified",
            "warning": (
                "Relationship recovered through complete-value validation "
                "because the discovery candidate was missing."
            ),
        }

    if not order_candidate:
        raise ValueError(
            "The orders-to-sales-line-items relationship is missing. "
            "Re-open relationship review and approve the order identifier link."
        )

    order_keys, line_order_keys = _candidate_keys(
        order_candidate,
        orders_upload.file_name,
        lines_upload.file_name,
    )

    line_product_keys, product_keys = _candidate_keys(
        product_candidate,
        lines_upload.file_name,
        products_upload.file_name,
    )

    orders = orders_raw.copy()
    lines = lines_raw.copy()
    products = products_raw.copy()
    product_identity_col = "__optistock_product_identity"
    # Keep the complete approved product key as the canonical internal ID.
    # The first component remains available for source-specific supplier and
    # ledger references, but it is never used alone to collapse products.
    products[product_identity_col] = _composite_key_series(products, product_keys)
    products_raw[product_identity_col] = _composite_key_series(products_raw, product_keys)
    
    customer_stats = None
    customers_upload = one("customers")

    if customers_upload:
        customer_candidate = _approved_candidate(
            review,
            orders_upload.file_name,
            customers_upload.file_name,
            "customer_id",
        )

        if customer_candidate:
            customers_raw, _ = _read_table(customers_upload)

            order_customer_keys, customer_keys = _candidate_keys(
                customer_candidate,
                orders_upload.file_name,
                customers_upload.file_name,
            )

            # Check the customer-side key after the same normalization
            # used by _safe_merge. Never silently delete conflicting records.
            customer_identity = _composite_key_series(
                customers_raw, customer_keys
            )

            valid_identity = customer_identity.dropna()
            duplicate_mask = valid_identity.duplicated(keep=False)
            duplicate_count = int(duplicate_mask.sum())

            if duplicate_count:
                # Customer enrichment is optional. Preserve all order rows
                # and continue sales integration without customer attributes.
                customer_stats = {
                    "status": "skipped_duplicate_customer_keys",
                    "duplicate_rows": duplicate_count,
                    "reason": (
                        "Customer identifiers are not unique after "
                        "normalization. Customer enrichment was skipped "
                        "to prevent order-row multiplication."
                    ),
                }
            else:
                orders, customer_stats = _safe_merge(
                    orders,
                    customers_raw,
                    order_customer_keys,
                    customer_keys,
                    "many_to_one",
                    "orders-to-customers",
                    how="left",
                )

    # Use reviewed semantic mappings for non-key business fields.
    order_date_col = _pick(orders_map, "transaction_date", "record_created_date", "reference_date")
    line_qty_col = _pick(lines_map, "quantity_sold")
    line_price_col = _pick(lines_map, "unit_price")
    product_name_col = _pick(products_map, "product_name")
    # The approved relationship's actual endpoint is the authoritative key.
    # It remains usable even when the source calls it `id`, `code`, `ref`, etc.
    product_id_col = (_key_for_file(product_candidate, products_upload.file_name) or [None])[0] or _pick(products_map, "product_id")
    product_category_col = _pick(products_map, "category")
    stock_col = _pick(products_map, "current_stock")
    product_price_col = _pick(products_map, "unit_price")
    product_cost_col = _pick(products_map, "unit_cost")
    line_store_col = _pick(lines_map, "store_id")
    order_store_col = _pick(orders_map, "store_id")
    product_store_col = _pick(products_map, "store_id")
    store_col = line_store_col or order_store_col or product_store_col

    if not order_date_col or not line_qty_col or not product_id_col:
        raise ValueError("Approved tables are missing a reviewed order date, quantity-sold or product identifier column.")

    orders[order_date_col] = _parse_order_dates(orders[order_date_col], orders_sidecar.get("date_format", "auto"))
    lines[line_qty_col] = _numeric_values(lines[line_qty_col])
    if line_price_col:
        lines[line_price_col] = _numeric_values(lines[line_price_col])
    if stock_col:
        products[stock_col] = _numeric_values(products[stock_col])

    # Fact rows start at order line items. Some exports repeat an order header
    # because non-key descriptive columns differ. Collapse only when the
    # business-defining order attributes (date and customer, when present) agree.
    # Conflicting headers remain a hard validation error; never pick an arbitrary date.
    if any(key not in orders.columns for key in order_keys):
        raise ValueError("The approved orders-to-line-items relationship points to a missing order key column.")
    duplicate_order_keys = orders.duplicated(subset=order_keys, keep=False)
    collapsed_order_headers = 0
    if duplicate_order_keys.any():
        consistency_columns = [c for c in [order_date_col, _pick(orders_map, "customer_id")] if c and c in orders.columns]
        duplicated = orders.loc[duplicate_order_keys]
        if consistency_columns:
            conflicts = duplicated.groupby(order_keys, dropna=False)[consistency_columns].nunique(dropna=False).max(axis=1)
            bad_keys = conflicts[conflicts > 1]
        else:
            bad_keys = duplicated.groupby(order_keys, dropna=False).size()
        if len(bad_keys):
            examples = [str(x) for x in list(bad_keys.index[:5])]
            raise ValueError(
                f"The orders table contains {len(bad_keys)} order IDs with conflicting date/customer details. "
                f"The order ID cannot safely identify one order header. Examples: {', '.join(examples)}. "
                "Correct the source file or review the order identifier before processing."
            )
        before_headers = len(orders)
        orders = orders.drop_duplicates(subset=order_keys, keep="first").copy()
        collapsed_order_headers = before_headers - len(orders)

    joined, order_stats = _safe_merge(
        lines, orders, line_order_keys, order_keys, "many_to_one",
        "orders-to-line-items", require_full_coverage=True,
    )
    order_stats["duplicate_order_headers_collapsed"] = collapsed_order_headers
    joined_order_date_col = order_stats["right_column_renames"].get(order_date_col, order_date_col)
    joined, product_stats = _safe_merge(
        joined, products, line_product_keys, product_keys, "many_to_one",
        "line-items-to-products", require_full_coverage=True,
    )
    product_renames = product_stats["right_column_renames"]
    joined[product_identity_col] = _composite_key_series(joined, line_product_keys)
    joined_product_id_col = product_renames.get(product_id_col, product_id_col)
    joined_product_name_col = product_renames.get(product_name_col, product_name_col) if product_name_col else None
    joined_product_category_col = product_renames.get(product_category_col, product_category_col) if product_category_col else None
    joined_product_price_col = product_renames.get(product_price_col, product_price_col) if product_price_col else None
    joined_product_cost_col = product_renames.get(product_cost_col, product_cost_col) if product_cost_col else None
    if line_store_col:
        joined_store_col = line_store_col
    elif order_store_col:
        joined_store_col = order_stats["right_column_renames"].get(order_store_col, order_store_col)
    elif product_store_col:
        joined_store_col = product_renames.get(product_store_col, product_store_col)
    else:
        joined_store_col = None

    date_col = joined_order_date_col if joined_order_date_col in joined.columns else None
    if date_col is None:
        raise ValueError("The order date was not retained after joining the approved files.")
    date_values = pd.to_datetime(joined[date_col], errors="coerce")
    quantity_values = pd.to_numeric(joined[line_qty_col], errors="coerce")
    product_family_by_id = _family_lookup(products, product_identity_col, product_name_col)
    # Allow a one-column alias only when it maps to one family; ambiguous
    # components in a composite identity are deliberately not resolved.
    for component in product_keys:
        if component not in products.columns:
            continue
        alias_frame = pd.DataFrame({
            "alias": products[component].astype("string").str.normalize("NFKC").str.strip().str.casefold(),
            "family": products[product_name_col if product_name_col else product_identity_col].astype("string").str.strip(),
        }).dropna()
        for alias, group in alias_frame.groupby("alias"):
            families = group["family"].dropna().unique().tolist()
            if len(families) == 1 and alias:
                product_family_by_id.setdefault(str(alias), str(families[0]))
    use_product_name = bool(
        product_name_col and product_name_col in products.columns
        and len({str(x).strip() for x in products[product_name_col].dropna()}) == len(products)
    )
    family_source = product_name_col if use_product_name and product_name_col else product_identity_col
    joined_family_source = joined_product_name_col if use_product_name and joined_product_name_col in joined.columns else product_identity_col
    family_values = joined[joined_family_source].astype("string").str.strip()
    product_ids_for_family = joined[product_identity_col].astype("string").str.strip()
    family_values = family_values.mask(family_values.isna() | family_values.eq(""), product_ids_for_family)

    single_location = bool(
        orders_sidecar.get("single_location_confirmed")
        or lines_sidecar.get("single_location_confirmed")
        or products_sidecar.get("single_location_confirmed")
    )
    if joined_store_col and joined_store_col in joined.columns:
        stores = _canonical_location_ids(joined[joined_store_col])
    elif single_location:
        stores = pd.Series(1, index=joined.index, dtype="Int64")
    else:
        raise ValueError("No store identifier was mapped. Confirm a single business location or map a store ID before sales can be activated.")

    sales = pd.DataFrame({
        "date": date_values,
        "store_nbr": stores,
        "family": family_values.astype("string"),
        "sales": quantity_values,
        "sales_measure": "units",
    })
    if joined_store_col and joined_store_col in joined.columns:
        sales["store_label"] = joined[joined_store_col].astype("string").str.strip()
    if line_price_col and line_price_col in joined.columns:
        price = _numeric_values(joined[line_price_col])
        sales["revenue"] = quantity_values * price
    else:
        sales["revenue"] = pd.NA

    # Keep reviewed product attributes alongside dated sales so the ML model
    # can use actual price/cost/pack-size evidence when available.
    if joined_product_price_col and joined_product_price_col in joined.columns:
        sales["current_price"] = _numeric_values(joined[joined_product_price_col])
    if joined_product_cost_col and joined_product_cost_col in joined.columns:
        sales["unit_cost"] = _numeric_values(joined[joined_product_cost_col])
    product_pack_col = _pick(products_map, "pack_size")
    if product_pack_col and product_pack_col in joined.columns:
        sales["pack_size"] = _numeric_values(joined[product_pack_col])
    if joined_product_category_col and joined_product_category_col in joined.columns:
        sales["product_category"] = joined[joined_product_category_col].astype("string").str.strip()

    valid = sales["date"].notna() & sales["store_nbr"].notna() & (sales["store_nbr"] > 0) & sales["family"].notna() & (sales["family"].str.len() > 0) & sales["sales"].notna()
    sales = sales.loc[valid].copy()
    if sales.empty:
        raise ValueError("No valid dated unit-sales rows remain after joining the approved files.")
    sales = sales.loc[sales["store_nbr"].notna()].copy()
    sales["store_nbr"] = sales["store_nbr"].astype(int)
    sales["family"] = sales["family"].astype(str)
    sales["date"] = sales["date"].dt.normalize()

    # Collapse duplicate daily product rows without summing inventory snapshots.
    aggregation = {"sales": "sum", "sales_measure": "first", "revenue": lambda s: s.sum(min_count=1)}
    if "current_price" in sales.columns:
        aggregation["current_price"] = "mean"
    if "unit_cost" in sales.columns:
        aggregation["unit_cost"] = "mean"
    if "pack_size" in sales.columns:
        aggregation["pack_size"] = "mean"
    if "product_category" in sales.columns:
        aggregation["product_category"] = "first"
    if "store_label" in sales.columns:
        aggregation["store_label"] = "first"
    processed = sales.groupby(["date", "store_nbr", "family"], as_index=False).agg(aggregation)

    # Inventory is sourced independently from the products snapshot, never inferred from sales.
    inventory_sync = {"synced": 0, "movements_recorded": 0, "message": "No current-stock column was mapped in the products file."}
    if stock_col:
        stock_family_source = product_name_col if use_product_name and product_name_col else product_identity_col
        stock = pd.DataFrame({
            "family": products[stock_family_source].astype("string").str.strip(),
            "current_stock": pd.to_numeric(products[stock_col], errors="coerce"),
        })
        products_store_col = _pick(products_map, "store_id")
        if products_store_col and products_store_col in products.columns:
            stock["store_nbr"] = _canonical_location_ids(products[products_store_col])
        elif products_sidecar.get("single_location_confirmed"):
            stock["store_nbr"] = 1
        else:
            stock["store_nbr"] = pd.NA
        for source_col, target in [(product_cost_col, "unit_cost"), (product_price_col, "current_price")]:
            stock[target] = pd.to_numeric(products[source_col], errors="coerce") if source_col else pd.NA
        stock["lead_time_days"] = pd.NA
        stock["pack_size"] = pd.NA
        stock["supplier_name"] = pd.NA
        valid_stock = stock["family"].notna() & stock["family"].ne("") & stock["current_stock"].notna() & (stock["current_stock"] >= 0) & stock["store_nbr"].notna() & (stock["store_nbr"] > 0)
        stock = stock.loc[valid_stock].copy()
        if not stock.empty:
            skipped_stock_rows = int(len(products) - len(stock))
            stock["store_nbr"] = stock["store_nbr"].astype(int)
            inventory_sync = sync_inventory_snapshot(db, user, stock, source_name="approved products table")
            inventory_sync["source_rows"] = int(len(products))
            inventory_sync["skipped"] = skipped_stock_rows
            db.flush()
        else:
            inventory_sync = {"synced": 0, "skipped": int(len(products)), "source_rows": int(len(products)), "message": "No product rows had a valid current-stock value and usable location."}

    # Separate inventory snapshots are authoritative for on-hand quantities.
    # Their product IDs are resolved to the exact same canonical family used
    # by sales only through an explicitly approved, cardinality-safe product
    # relationship. This prevents inventory, dead-stock and forecast pages
    # from silently referring to different product keys.
    inventory_sync_results = [{"source": products_upload.file_name, **inventory_sync}]
    for inventory_upload in inventory_uploads:
        if inventory_upload.id == products_upload.id:
            continue
        inventory_raw, inventory_sidecar = _read_table(inventory_upload)
        inventory_map = _semantic_columns(inventory_raw, inventory_sidecar, inventory_upload.file_name)
        inventory_product_candidate = _approved_candidate(
            review, inventory_upload.file_name, products_upload.file_name,
            "product_id", inventory_sidecar, products_sidecar,
        )
        inventory_product_col = (
            (_key_for_file(inventory_product_candidate, inventory_upload.file_name) or [None])[0]
            if inventory_product_candidate else None
        ) or _pick(inventory_map, "product_id")
        inventory_stock_col = _pick(inventory_map, "current_stock")
        inventory_store_col = _pick(inventory_map, "store_id")
        if not (inventory_product_col and inventory_stock_col and inventory_store_col):
            inventory_sync_results.append({
                "source": inventory_upload.file_name, "synced": 0,
                "source_rows": len(inventory_raw), "skipped": len(inventory_raw),
                "message": "Inventory needs a reviewed product ID, branch ID and current-stock quantity.",
            })
            continue
        if not inventory_product_candidate:
            raise ValueError(
                f"{inventory_upload.file_name} contains product IDs, but its relationship to "
                f"{products_upload.file_name} was not approved. Approve that product-ID relationship "
                "so inventory and sales use the same product identity."
            )
        inventory_product_keys, catalogue_product_keys = _candidate_keys(
            inventory_product_candidate, inventory_upload.file_name, products_upload.file_name
        )
        # Revalidate the join at processing time. No duplicate product master
        # keys or unmatched inventory product IDs are accepted.
        inventory_joined, inventory_join_stats = _safe_merge(
            inventory_raw, products_raw, inventory_product_keys, catalogue_product_keys,
            "many_to_one", "inventory-to-products", require_full_coverage=True,
        )
        inv_product_key = inventory_product_keys[0]
        inv_product_key_joined = inv_product_key
        if inv_product_key_joined not in inventory_joined.columns:
            inv_product_key_joined = inventory_product_keys[0]
        stock_text = inventory_joined[inventory_stock_col].astype("string").str.strip()
        stock_values = _numeric_values(stock_text)
        stock_locations = _canonical_location_ids(inventory_joined[inventory_store_col])
        product_ids = inventory_joined[product_identity_col].astype("string").str.strip()
        stock_family = product_ids.map(lambda value: product_family_by_id.get(str(value).casefold(), pd.NA))
        product_column_renames = inventory_join_stats.get("right_column_renames", {})
        def inventory_or_product_value(inventory_meaning: str, product_meaning: str, numeric: bool = True):
            inventory_column = inventory_map.get(inventory_meaning)
            product_column = products_map.get(product_meaning)
            if product_column:
                product_column = product_column_renames.get(product_column, product_column)
            inventory_values = _numeric_values(inventory_joined[inventory_column]) if numeric and inventory_column else (inventory_joined[inventory_column] if inventory_column else pd.Series(pd.NA, index=inventory_joined.index))
            product_values = _numeric_values(inventory_joined[product_column]) if numeric and product_column else (inventory_joined[product_column] if product_column else pd.Series(pd.NA, index=inventory_joined.index))
            return inventory_values.fillna(product_values) if inventory_column and product_column else (inventory_values if inventory_column else product_values)

        inventory_frame = pd.DataFrame({
            "family": stock_family,
            "store_nbr": stock_locations,
            "current_stock": stock_values,
            "unit_cost": inventory_or_product_value("unit_cost", "unit_cost"),
            "current_price": inventory_or_product_value("unit_price", "unit_price"),
            "lead_time_days": inventory_or_product_value("lead_time_days", "lead_time_days"),
            "pack_size": inventory_or_product_value("pack_size", "pack_size"),
            "supplier_name": inventory_or_product_value("supplier_name", "supplier_name", numeric=False),
        })
        valid_inventory = (
            inventory_frame["family"].notna() & inventory_frame["family"].astype("string").str.strip().ne("")
            & inventory_frame["store_nbr"].notna() & (inventory_frame["store_nbr"] > 0)
            & inventory_frame["current_stock"].notna() & (inventory_frame["current_stock"] >= 0)
        )
        rejected_inventory_rows = int((~valid_inventory).sum())
        inventory_frame = inventory_frame.loc[valid_inventory].copy()
        if not inventory_frame.empty:
            inventory_frame["store_nbr"] = inventory_frame["store_nbr"].astype(int)
            separate_inventory_sync = sync_inventory_snapshot(
                db, user, inventory_frame, source_name=inventory_upload.file_name
            )
            separate_inventory_sync.update({
                "source_rows": int(len(inventory_raw)),
                "skipped": rejected_inventory_rows,
                "relationship_validation": inventory_join_stats,
            })
            inventory_sync_results.append({"source": inventory_upload.file_name, **separate_inventory_sync})
        else:
            inventory_sync_results.append({
                "source": inventory_upload.file_name, "synced": 0,
                "source_rows": int(len(inventory_raw)), "skipped": rejected_inventory_rows,
                "message": "No inventory rows had valid product, location and on-hand values.",
            })

    # Apply the latest reviewed price-history row only where the authoritative
    # inventory snapshot did not already provide a current price/cost. Historical
    # prices never overwrite a newer stock snapshot simply because they exist.
    pricing_sync_results = []
    for pricing_upload in by_role.get("pricing", []):
        pricing_raw, pricing_sidecar = _read_table(pricing_upload)
        pricing_map = _semantic_columns(pricing_raw, pricing_sidecar, pricing_upload.file_name)
        pricing_candidate = _approved_candidate(
            review, pricing_upload.file_name, products_upload.file_name,
            "product_id", pricing_sidecar, products_sidecar,
        )
        pricing_product_col = (
            (_key_for_file(pricing_candidate, pricing_upload.file_name) or [None])[0]
            if pricing_candidate else None
        ) or _pick(pricing_map, "product_id")
        price_col = _pick(pricing_map, "unit_price")
        cost_col = _pick(pricing_map, "unit_cost")
        date_col = _pick(pricing_map, "transaction_date")
        location_col = _pick(pricing_map, "store_id")
        if not (pricing_candidate and pricing_product_col and price_col and location_col and date_col):
            pricing_sync_results.append({"source": pricing_upload.file_name, "updated": 0, "skipped": len(pricing_raw), "message": "Price history needs an approved product link, branch ID, effective date and selling price."})
            continue
        pricing_left_keys, pricing_right_keys = _candidate_keys(
            pricing_candidate, pricing_upload.file_name, products_upload.file_name
        )
        pricing_joined, pricing_join_stats = _safe_merge(
            pricing_raw, products_raw, pricing_left_keys, pricing_right_keys,
            "many_to_one", "pricing-history-to-products", require_full_coverage=True,
        )
        pricing_product_key = pricing_left_keys[0]
        pricing_ids = pricing_joined[pricing_product_key].astype("string").str.strip()
        pricing_families = pricing_ids.map(lambda value: product_family_by_id.get(str(value).casefold(), pd.NA))
        pricing_dates = (
            _parse_order_dates(pricing_joined[date_col], pricing_sidecar.get("date_format", "auto"))
            if date_col else pd.Series(pd.NaT, index=pricing_joined.index)
        )
        pricing_frame = pd.DataFrame({
            "store_nbr": _canonical_location_ids(pricing_joined[location_col]),
            "family": pricing_families,
            "effective_date": pricing_dates,
            "current_price": _numeric_values(pricing_joined[price_col]),
            "unit_cost": _numeric_values(pricing_joined[cost_col]) if cost_col else pd.NA,
        })
        pricing_frame = pricing_frame.dropna(subset=["store_nbr", "family", "effective_date", "current_price"])
        pricing_frame = pricing_frame[(pricing_frame["store_nbr"] > 0) & (pricing_frame["current_price"] >= 0)]
        if "effective_date" in pricing_frame.columns:
            pricing_frame = pricing_frame.sort_values("effective_date", na_position="first")
        latest_pricing = pricing_frame.drop_duplicates(["store_nbr", "family"], keep="last")
        updated = skipped = 0
        for _, price_row in latest_pricing.iterrows():
            item = db.query(Inventory).filter(
                Inventory.business_id == user.business_id,
                Inventory.store_nbr == int(price_row["store_nbr"]),
                Inventory.family == str(price_row["family"]),
            ).first()
            if item is None:
                skipped += 1
                continue
            changed = False
            if item.selling_price is None and pd.notna(price_row["current_price"]):
                item.selling_price = float(price_row["current_price"])
                changed = True
            if item.unit_cost is None and pd.notna(price_row["unit_cost"]):
                item.unit_cost = float(price_row["unit_cost"])
                changed = True
            if changed:
                item.updated_at = pd.Timestamp.utcnow().to_pydatetime().replace(tzinfo=None)
                updated += 1
            else:
                skipped += 1
        pricing_sync_results.append({
            "source": pricing_upload.file_name, "updated": updated,
            "skipped": skipped, "source_rows": len(pricing_raw),
            "latest_rows": len(latest_pricing), "relationship_validation": pricing_join_stats,
            "message": "Latest price history filled missing price/cost fields only; existing inventory snapshot values were preserved.",
        })

    # Save supplier master data from its own reviewed source, without inventing performance statistics.
    supplier_sync = {"suppliers_saved": 0, "product_links_saved": 0}
    suppliers_upload = one("suppliers")
    if suppliers_upload:
        try:
            from api.intelligence import Supplier, SupplierProductLink
            supplier_raw, supplier_sidecar = _read_table(suppliers_upload)
            supplier_map = _semantic_columns(supplier_raw, supplier_sidecar, suppliers_upload.file_name)
            ps_upload = one("product_supplier")
            supplier_candidate_for_ids = _approved_candidate(review, ps_upload.file_name, suppliers_upload.file_name, "supplier_id") if ps_upload else None
            sid_col = ((_key_for_file(supplier_candidate_for_ids, suppliers_upload.file_name) or [None])[0]
                       if supplier_candidate_for_ids else None) or _pick(supplier_map, "supplier_id")
            name_col = _pick(supplier_map, "supplier_name")
            email_col = _pick(supplier_map, "email")
            phone_col = _pick(supplier_map, "phone")
            contact_col = _pick(supplier_map, "contact_name")
            supplier_ids = {}
            if name_col:
                for _, row in supplier_raw.iterrows():
                    name = str(row.get(name_col) or "").strip()
                    if not name or name.lower() == "nan":
                        continue
                    existing = db.query(Supplier).filter(Supplier.business_id == user.business_id, Supplier.name == name).first()
                    if not existing:
                        existing = Supplier(id=str(uuid.uuid4()), business_id=user.business_id, name=name)
                        db.add(existing)
                        db.flush()
                    if email_col and pd.notna(row.get(email_col)):
                        existing.email = str(row[email_col]).strip()
                    if phone_col and pd.notna(row.get(phone_col)):
                        existing.phone = str(row[phone_col]).strip()
                    if contact_col and pd.notna(row.get(contact_col)):
                        existing.contact = str(row[contact_col]).strip()
                    if sid_col and pd.notna(row.get(sid_col)):
                        supplier_ids[str(row[sid_col]).strip().casefold()] = existing.id
                    supplier_sync["suppliers_saved"] += 1

            if ps_upload and products_upload:
                product_candidate = _approved_candidate(review, products_upload.file_name, ps_upload.file_name, "product_id")
                supplier_candidate = _approved_candidate(review, ps_upload.file_name, suppliers_upload.file_name, "supplier_id")
                if product_candidate and supplier_candidate:
                    ps_raw, ps_sidecar = _read_table(ps_upload)
                    ps_map = _semantic_columns(ps_raw, ps_sidecar, ps_upload.file_name)
                    ps_pid = (_key_for_file(product_candidate, ps_upload.file_name) or [None])[0] or _pick(ps_map, "product_id")
                    ps_sid = (_key_for_file(supplier_candidate, ps_upload.file_name) or [None])[0] or _pick(ps_map, "supplier_id")
                    ps_lead = _pick(ps_map, "lead_time_days")
                    ps_moq = _pick(ps_map, "minimum_order_quantity")
                    ps_primary = _pick(ps_map, "boolean_flag")
                    ps_status = _pick(ps_map, "status")
                    ps_effective_from = _pick(ps_map, "transaction_date")
                    ps_effective_to = _pick(ps_map, "event_date")
                    # Keep only supplier relationships active for the latest
                    # observed business date. If a pair has multiple active
                    # records, the most recent effective_from row wins.
                    reference_date = pd.to_datetime(sales["date"], errors="coerce").max() if "date" in sales.columns else pd.NaT
                    if pd.isna(reference_date):
                        reference_date = pd.Timestamp.utcnow().tz_localize(None).normalize()
                    if ps_status:
                        status_values = ps_raw[ps_status].astype("string").str.strip().str.casefold()
                        active_mask = status_values.isin({"active", "current", "enabled", "true", "yes", "1"})
                        if active_mask.any():
                            ps_raw = ps_raw.loc[active_mask].copy()
                        elif status_values.notna().any():
                            ps_raw = ps_raw.iloc[0:0].copy()
                    if ps_effective_from:
                        effective_from = _parse_order_dates(ps_raw[ps_effective_from], ps_sidecar.get("date_format", "auto"))
                        raw_from = ps_raw[ps_effective_from].astype("string").str.strip()
                        invalid_from = raw_from.notna() & raw_from.ne("") & effective_from.isna()
                        ps_raw = ps_raw.loc[(effective_from.isna() | (effective_from <= reference_date)) & ~invalid_from].copy()
                        ps_raw["__effective_from_sort"] = effective_from.loc[ps_raw.index]
                    if ps_effective_to:
                        effective_to = _parse_order_dates(ps_raw[ps_effective_to], ps_sidecar.get("date_format", "auto"))
                        raw_to = ps_raw[ps_effective_to].astype("string").str.strip()
                        invalid_to = raw_to.notna() & raw_to.ne("") & effective_to.isna()
                        ps_raw = ps_raw.loc[(effective_to.isna() | (effective_to >= reference_date)) & ~invalid_to].copy()
                    if ps_effective_from and "__effective_from_sort" in ps_raw.columns:
                        ps_raw = ps_raw.sort_values("__effective_from_sort", na_position="first")
                    if ps_pid and ps_sid and sid_col and not ps_raw.empty:
                        # Validate both approved many-to-one links before persisting them.
                        if ps_pid and ps_sid:
                            ps_raw = ps_raw.drop_duplicates([ps_pid, ps_sid], keep="last").copy()
                        ps_product_keys, product_join_keys = _candidate_keys(product_candidate, ps_upload.file_name, products_upload.file_name)
                        ps_with_products, product_link_stats = _safe_merge(
                            ps_raw, products_raw, ps_product_keys, product_join_keys,
                            "many_to_one", "product-supplier-to-products",
                        )
                        ps_supplier_keys, supplier_join_keys = _candidate_keys(supplier_candidate, ps_upload.file_name, suppliers_upload.file_name)
                        ps_full, supplier_link_stats = _safe_merge(
                            ps_with_products, supplier_raw, ps_supplier_keys, supplier_join_keys,
                            "many_to_one", "product-supplier-to-suppliers",
                        )
                        supplier_sync["product_link_unmatched_rows"] = (
                            product_link_stats["unmatched_left_rows"] + supplier_link_stats["unmatched_left_rows"]
                        )
                        for _, row in ps_full.iterrows():
                            supplier_pk = supplier_ids.get(str(row.get(ps_sid)).strip().casefold())
                            product_pk = str(row.get(product_identity_col) or row.get(ps_pid) or "").strip()
                            if not supplier_pk or not product_pk or product_pk.lower() == "nan":
                                continue
                            supplier = db.query(Supplier).filter(
                                Supplier.id == supplier_pk,
                                Supplier.business_id == user.business_id,
                            ).first()
                            if not supplier:
                                continue
                            link = db.query(SupplierProductLink).filter(
                                SupplierProductLink.business_id == user.business_id,
                                SupplierProductLink.supplier_id == supplier.id,
                                SupplierProductLink.product_id == product_pk,
                            ).first()
                            if not link:
                                link = SupplierProductLink(
                                    id=str(uuid.uuid4()), business_id=user.business_id,
                                    supplier_id=supplier.id, product_id=product_pk,
                                )
                                db.add(link)
                            if ps_lead and pd.notna(row.get(ps_lead)):
                                lead = pd.to_numeric(pd.Series([row[ps_lead]]), errors="coerce").iloc[0]
                                if pd.notna(lead) and 0 < float(lead) <= 365 and float(lead).is_integer():
                                    link.lead_time_days = int(lead)
                            if ps_moq and pd.notna(row.get(ps_moq)):
                                moq = _numeric_values(pd.Series([row[ps_moq]])).iloc[0]
                                if pd.notna(moq) and float(moq) > 0:
                                    link.minimum_order_quantity = float(moq)
                            if ps_primary:
                                link.is_primary = int(str(row.get(ps_primary, "")).strip().casefold() in {"true", "yes", "1", "y"})
                            supplier_sync["product_links_saved"] += 1

                        db.flush()

                    # Copy supplier/lead-time attributes to inventory only when
                    # a product has exactly one approved supplier relationship.
                    product_to_family = {
                        str(product_row.get(product_identity_col, "")).strip().casefold(): str(product_row.get(family_source, "")).strip()
                        for _, product_row in products.iterrows()
                        if str(product_row.get(product_identity_col, "")).strip().lower() != "nan"
                        and str(product_row.get(family_source, "")).strip().lower() != "nan"
                    }
                    inventory_items = db.query(Inventory).filter(
                        Inventory.business_id == user.business_id,
                    ).all()
                    for inventory_item in inventory_items:
                        product_ids = [pid for pid, family in product_to_family.items() if family == inventory_item.family]
                        if len(product_ids) != 1:
                            continue
                        links = db.query(SupplierProductLink).filter(
                            SupplierProductLink.business_id == user.business_id,
                            SupplierProductLink.product_id == product_ids[0],
                        ).all()
                        primary_links = [candidate for candidate in links if bool(candidate.is_primary)]
                        if len(primary_links) == 1:
                            link = primary_links[0]
                        elif len(links) == 1:
                            link = links[0]
                        else:
                            continue
                        supplier = db.query(Supplier).filter(
                            Supplier.id == link.supplier_id,
                            Supplier.business_id == user.business_id,
                        ).first()
                        if supplier:
                            inventory_item.supplier_name = supplier.name
                            if link.lead_time_days:
                                inventory_item.lead_time_days = link.lead_time_days
                            if link.minimum_order_quantity:
                                inventory_item.minimum_order_quantity = link.minimum_order_quantity
        except ImportError:
            # Supplier master data remains preserved in original uploads if the optional module is unavailable.
            pass

    # Receipt evidence powers supplier delivery reliability. Supplier risk is
    # measured only from actual receipt dates/statuses; missing history remains
    # unavailable instead of being replaced by assumed on-time performance.
    supplier_delivery_sync = {"deliveries_evaluated": 0, "suppliers_updated": 0}
    receipts_upload = one("receipts")
    if receipts_upload and suppliers_upload:
        from api.intelligence import Supplier
        receipt_raw, receipt_sidecar = _read_table(receipts_upload)
        receipt_map = _semantic_columns(receipt_raw, receipt_sidecar, receipts_upload.file_name)
        supplier_map = _semantic_columns(supplier_raw, supplier_sidecar, suppliers_upload.file_name)
        receipt_supplier_candidate = _approved_candidate(
            review, receipts_upload.file_name, suppliers_upload.file_name,
            "supplier_id", receipt_sidecar, supplier_sidecar,
        )
        receipt_supplier_col = (
            (_key_for_file(receipt_supplier_candidate, receipts_upload.file_name) or [None])[0]
            if receipt_supplier_candidate else None
        ) or _pick(receipt_map, "supplier_id")
        supplier_key_col = (
            (_key_for_file(receipt_supplier_candidate, suppliers_upload.file_name) or [None])[0]
            if receipt_supplier_candidate else None
        ) or _pick(supplier_map, "supplier_id")
        receipt_date_col = _pick(receipt_map, "transaction_date")
        expected_date_col = _pick(receipt_map, "event_date")
        status_col = _pick(receipt_map, "delivery_status")
        purchase_order_col = _pick(receipt_map, "invoice_id")
        if receipt_supplier_candidate and receipt_supplier_col and supplier_key_col and receipt_date_col:
            supplier_lookup = {}
            supplier_name_col = _pick(supplier_map, "supplier_name")
            for _, supplier_row in supplier_raw.iterrows():
                external_id = str(supplier_row.get(supplier_key_col, "")).strip()
                supplier_name = str(supplier_row.get(supplier_name_col, "")).strip() if supplier_name_col else ""
                if not external_id or external_id.lower() == "nan" or not supplier_name or supplier_name.lower() == "nan":
                    continue
                supplier_obj = db.query(Supplier).filter(
                    Supplier.business_id == user.business_id,
                    Supplier.name == supplier_name,
                ).first()
                if supplier_obj:
                    supplier_lookup[external_id.casefold()] = supplier_obj

            receipt_events = pd.DataFrame({
                "supplier_key": receipt_raw[receipt_supplier_col].astype("string").str.strip(),
                "receipt_date": _parse_order_dates(receipt_raw[receipt_date_col], receipt_sidecar.get("date_format", "auto")),
                "expected_date": _parse_order_dates(receipt_raw[expected_date_col], "auto") if expected_date_col else pd.NaT,
                "status": receipt_raw[status_col].astype("string").str.strip() if status_col else pd.NA,
                "purchase_order": receipt_raw[purchase_order_col].astype("string").str.strip() if purchase_order_col else pd.NA,
            })
            receipt_events = receipt_events.dropna(subset=["supplier_key", "receipt_date"])
            # Receipt exports are often line-level. One supplier/PO/receipt-date
            # is one delivery event, not one event per product line.
            if receipt_events["purchase_order"].notna().any():
                receipt_events["event_key"] = (receipt_events["purchase_order"].fillna("") + "|" + receipt_events["receipt_date"].astype("string")).str.casefold()
            else:
                receipt_events["event_key"] = receipt_events["receipt_date"].astype("string").str.casefold()
            receipt_events = receipt_events.drop_duplicates(["supplier_key", "event_key"], keep="last")
            receipt_events["lead_days"] = pd.NA
            receipt_events["on_time"] = pd.NA
            if expected_date_col:
                comparable = receipt_events["expected_date"].notna()
                receipt_events.loc[comparable, "on_time"] = (
                    receipt_events.loc[comparable, "receipt_date"] <= receipt_events.loc[comparable, "expected_date"]
                )
            if status_col:
                status_norm = receipt_events["status"].astype("string").str.casefold().str.replace(r"[^a-z]", "", regex=True)
                receipt_events.loc[status_norm.isin({"ontime", "deliveredontime"}), "on_time"] = True
                receipt_events.loc[status_norm.isin({"late", "delayed", "deliveredlate"}), "on_time"] = False
            # Actual lead time is measured from PO creation to receipt only when
            # the user approved the receipt-to-order identifier relationship.
            po_upload = one("purchase_orders")
            if po_upload:
                po_raw, po_sidecar = _read_table(po_upload)
                po_map = _semantic_columns(po_raw, po_sidecar, po_upload.file_name)
                po_candidate = _approved_candidate(
                    review, receipts_upload.file_name, po_upload.file_name,
                    "order_id", receipt_sidecar, po_sidecar,
                )
                if po_candidate:
                    receipt_po_keys, po_keys = _candidate_keys(po_candidate, receipts_upload.file_name, po_upload.file_name)
                    # Use the raw receipts table so line-level rows remain tied
                    # to their PO; cardinality is checked before using dates.
                    po_joined, po_stats = _safe_merge(
                        receipt_raw, po_raw, receipt_po_keys, po_keys,
                        "many_to_one", "receipts-to-purchase-orders",
                    )
                    po_order_date_col = _pick(po_map, "transaction_date")
                    if po_order_date_col:
                        joined_po_date = po_stats["right_column_renames"].get(po_order_date_col, po_order_date_col)
                        if joined_po_date in po_joined.columns:
                            po_dates = _parse_order_dates(po_joined[joined_po_date], po_sidecar.get("date_format", "auto"))
                            actual_dates = _parse_order_dates(po_joined[receipt_date_col], receipt_sidecar.get("date_format", "auto"))
                            po_lead = (actual_dates - po_dates).dt.days
                            po_supplier_values = po_joined[receipt_supplier_col].astype("string").str.strip()
                            po_event_key = (po_joined[receipt_po_keys[0]].astype("string").str.strip() + "|" + actual_dates.astype("string")).str.casefold()
                            lead_frame = pd.DataFrame({"supplier_key": po_supplier_values, "event_key": po_event_key, "lead_days": po_lead})
                            lead_frame = lead_frame.dropna(subset=["supplier_key", "event_key", "lead_days"])
                            lead_frame = lead_frame[(lead_frame["lead_days"] >= 0) & (lead_frame["lead_days"] <= 365)]
                            lead_frame = lead_frame.drop_duplicates(["supplier_key", "event_key"], keep="last")
                            receipt_events = receipt_events.drop(columns=["lead_days"]).merge(
                                lead_frame, on=["supplier_key", "event_key"], how="left", validate="one_to_one"
                            )
            updated = 0
            deliveries = 0
            for external_id, group in receipt_events.groupby("supplier_key", dropna=True):
                supplier_obj = supplier_lookup.get(str(external_id).casefold())
                if not supplier_obj:
                    continue
                lead_values = pd.to_numeric(group.get("lead_days"), errors="coerce").dropna() if "lead_days" in group else pd.Series(dtype=float)
                on_time_values = group["on_time"].dropna().astype(bool)
                if not lead_values.empty:
                    supplier_obj.avg_lead_time_days = round(float(lead_values.mean()), 2)
                    supplier_obj.lead_time_std_days = round(float(lead_values.std(ddof=0)), 2) if len(lead_values) > 1 else 0.0
                if not on_time_values.empty:
                    supplier_obj.on_time_rate_pct = round(float(on_time_values.mean() * 100), 2)
                supplier_obj.delivery_count = int(len(group))
                deliveries += len(group)
                updated += 1
            supplier_delivery_sync = {"deliveries_evaluated": int(deliveries), "suppliers_updated": int(updated), "source_file": receipts_upload.file_name}
        else:
            supplier_delivery_sync["message"] = "Supplier delivery metrics require an approved receipts-to-suppliers ID relationship and valid receipt dates."

    # Import historical stock movements for audit and explainability. The
    # current inventory snapshot remains authoritative: historical events are
    # recorded but are never replayed on top of today's stock balance.
    from api.saas import StockMovement
    movement_sync = {"events_imported": 0, "events_skipped": 0}
    movement_upload = one("stock_movements")
    return_upload = one("returns") if movement_upload is None else None
    ledger_upload = movement_upload or return_upload
    if ledger_upload:
        ledger_raw, ledger_sidecar = _read_table(ledger_upload)
        ledger_map = _semantic_columns(ledger_raw, ledger_sidecar, ledger_upload.file_name)
        product_col = _pick(ledger_map, "product_id")
        store_id_col = _pick(ledger_map, "store_id")
        date_field = _pick(ledger_map, "transaction_date")
        quantity_col = _pick(ledger_map, "quantity_change") if movement_upload else _pick(ledger_map, "return_quantity")
        movement_type_col = _pick(ledger_map, "movement_type")
        return_flag_col = _pick(ledger_map, "boolean_flag") if return_upload else None
        event_id_col = _pick(ledger_map, "row_id")
        if product_col and store_id_col and date_field and quantity_col:
            ledger_families = ledger_raw[product_col].astype("string").str.strip().map(
                lambda value: product_family_by_id.get(str(value).casefold(), pd.NA)
            )
            ledger_stores = _canonical_location_ids(ledger_raw[store_id_col])
            ledger_dates = _parse_order_dates(ledger_raw[date_field], ledger_sidecar.get("date_format", "auto"))
            ledger_quantities = _numeric_values(ledger_raw[quantity_col])
            inventory_lookup = {
                (int(item.store_nbr), str(item.family)): item
                for item in db.query(Inventory).filter(Inventory.business_id == user.business_id).all()
            }
            existing_markers = {
                movement.note for movement in db.query(StockMovement).filter(
                    StockMovement.business_id == user.business_id,
                    StockMovement.note.like(f"Imported source event:{batch.id}:%"),
                ).all() if movement.note
            }
            for position in range(len(ledger_raw)):
                quantity = ledger_quantities.iloc[position]
                family = ledger_families.iloc[position]
                store_number = ledger_stores.iloc[position]
                event_date = ledger_dates.iloc[position]
                if pd.isna(quantity) or float(quantity) == 0 or pd.isna(family) or pd.isna(store_number) or pd.isna(event_date):
                    movement_sync["events_skipped"] += 1
                    continue
                if return_upload and return_flag_col:
                    restockable = str(ledger_raw.iloc[position][return_flag_col]).strip().casefold() in {"true", "yes", "1", "y"}
                    if not restockable:
                        movement_sync["events_skipped"] += 1
                        continue
                
                if movement_upload:
                    label = (
                        str(ledger_raw.iloc[position][movement_type_col]).strip().casefold()
                        if movement_type_col else ""
                    )
                    compact = re.sub(r"[^a-z]", "", label)

                    if any(token in compact for token in (
                        "sale", "stockout", "transferout", "writeoff", "damage", "expiry"
                    )):
                        normalized_type = "stock_out"

                    elif any(token in compact for token in (
                        "purchase", "receipt", "stockin", "openingbalance",
                        "customerreturn", "transferin"
                    )):
                        normalized_type = "stock_in"

                    elif "adjust" in compact or "cyclecount" in compact:
                        normalized_type = (
                            "stock_in" if float(quantity) > 0 else "stock_out"
                        )

                    else:
                        normalized_type = (
                            "stock_in" if float(quantity) > 0 else "stock_out"
                        )
                else:
                    normalized_type = "stock_in"

                inventory_item = inventory_lookup.get((int(store_number), str(family)))
                if not inventory_item:
                    movement_sync["events_skipped"] += 1
                    continue
                external_event_id = str(ledger_raw.iloc[position][event_id_col]).strip() if event_id_col else str(position)
                marker = f"Imported source event:{batch.id}:{ledger_upload.file_name}:{external_event_id}"
                if marker in existing_markers:
                    continue
                db.add(StockMovement(
                    id=str(uuid.uuid4()), business_id=user.business_id,
                    inventory_id=inventory_item.id, movement_type=normalized_type,
                    quantity=abs(float(quantity)), note=marker,
                    created_at=pd.Timestamp(event_date).to_pydatetime().replace(tzinfo=None),
                ))
                existing_markers.add(marker)
                movement_sync["events_imported"] += 1
        else:
            movement_sync["message"] = "Historical movement/return file did not contain validated product, branch, date and quantity fields."

    output_path = Path(UPLOAD_DIR) / str(user.business_id) / f"{batch.id}_relationship_sales.csv"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    processed.to_csv(output_path, index=False)
    generated = db.query(Upload).filter(Upload.business_id == user.business_id, Upload.dataset_id == batch.id, Upload.file_name == "Processed sales dataset").first()
    if generated is None:
        generated = Upload(id=str(uuid.uuid4()), business_id=user.business_id, user_id=user.id, file_name="Processed sales dataset", country_code=batch.country_code, city=batch.city or "Multiple", original_path=str(output_path), mapped_path=str(output_path), status="ready", rows_accepted=len(processed), dataset_id=batch.id, file_role="sales_history", detected_columns=json.dumps(list(processed.columns)))
        db.add(generated)
    else:
        generated.original_path = str(output_path)
        generated.mapped_path = str(output_path)
        generated.status = "ready"
        generated.rows_accepted = len(processed)
        generated.file_role = "sales_history"
        generated.detected_columns = json.dumps(list(processed.columns))
    batch.status = "processed"
    db.commit()
    return {
        "status": "processed", "dataset_id": batch.id, "processed_upload_id": generated.id,
        "sales_measure": "units", "source_files": 3 + int(customer_stats is not None) + int(one("product_supplier") is not None) + int(suppliers_upload is not None), "rows_before_aggregation": len(sales),
        "rows_after_aggregation": len(processed), "date_range": {"start": processed["date"].min().strftime("%Y-%m-%d"), "end": processed["date"].max().strftime("%Y-%m-%d")},
        "relationship_integration": {"customers_to_orders": customer_stats, "orders_to_line_items": order_stats, "line_items_to_products": product_stats},
        "inventory_sync": inventory_sync_results, "pricing_sync": pricing_sync_results,
        "supplier_sync": {**supplier_sync, "delivery_performance": supplier_delivery_sync},
        "stock_movement_sync": movement_sync,
        "message": "Approved sales, product, inventory, pricing, supplier and historical stock evidence was integrated into this business workspace. Historical movements are recorded for audit; the latest stock snapshot remains authoritative.",
    }


def catalogue_product_maps(batch, uploads, sales_upload) -> dict[str, Any] | None:
    """Product identity from an approved product catalogue for a flat sales file.

    Returns {"family": {source_key_casefold: display_family}, "category": {...},
    "unit_cost": {...}, "catalogue_upload_id": id} when the sales file and the
    catalogue are linked by an approved product relationship; otherwise None.
    The same family values are used for inventory and supplier links, so sales
    history, stock and suppliers refer to one product identity.
    """
    catalogues = [u for u in uploads if u.file_role == "products"]
    if len(catalogues) != 1:
        return None
    products_upload = catalogues[0]
    review_path = Path(products_upload.original_path).parent / f"{batch.id}_relationship_review.json"
    if not review_path.is_file():
        return None
    try:
        review = json.loads(review_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    products_raw, products_sidecar = _read_table(products_upload)
    _, sales_sidecar = _read_table(sales_upload)
    candidate = _approved_candidate(review, sales_upload.file_name, products_upload.file_name,
                                    "product_id", sales_sidecar, products_sidecar)
    if not candidate:
        return None
    _, catalogue_keys = _candidate_keys(candidate, sales_upload.file_name, products_upload.file_name)
    key_col = catalogue_keys[0]
    if key_col not in products_raw.columns:
        return None
    keys = products_raw[key_col].astype("string").str.strip().str.casefold()
    if keys.dropna().duplicated().any():
        return None
    meanings = _semantic_columns(products_raw, products_sidecar, products_upload.file_name)
    name_col = _pick(meanings, "product_name")
    family = _family_lookup(products_raw, key_col, name_col)
    result = {"family": family, "catalogue_upload_id": products_upload.id}
    for field, target in (("category", "category"), ("unit_cost", "unit_cost"), ("pack_size", "pack_size")):
        column = _pick(meanings, field)
        if column and column in products_raw.columns:
            values = products_raw[column] if field == "category" else _numeric_values(products_raw[column])
            result[target] = {
                str(k): v for k, v in zip(keys, values) if pd.notna(k) and pd.notna(v)
            }
    return result


def catalogue_family_lookup_for_batch(db, user, dataset_id) -> dict[str, str]:
    """product-key (casefold) -> family name from a batch's product catalogue."""
    from api.saas import Upload

    catalogue = db.query(Upload).filter(
        Upload.business_id == user.business_id,
        Upload.dataset_id == dataset_id,
        Upload.file_role == "products",
    ).first()
    if catalogue is None:
        return {}
    try:
        raw, sidecar = _read_table(catalogue)
        meanings = _semantic_columns(raw, sidecar, catalogue.file_name)
        id_col = _pick(meanings, "product_id")
        if not id_col:
            return {}
        return _family_lookup(raw, id_col, _pick(meanings, "product_name"))
    except Exception:
        return {}


def sync_products_inventory_only(db, user, batch, uploads) -> dict[str, Any] | None:
    """Synchronize product/inventory tables without requiring sales history."""
    from api.saas import sync_inventory_snapshot

    products_uploads = [u for u in uploads if u.file_role == "products"]
    inventory_uploads = [u for u in uploads if u.file_role == "inventory"]
    if len(products_uploads) > 1:
        raise ValueError("More than one product catalogue was uploaded. Keep one authoritative product master.")
    products_upload = products_uploads[0] if products_uploads else None
    products_raw = products_sidecar = products_map = None
    product_id_col = product_name_col = None
    family_by_product = {}
    review = {}
    review_path = Path((products_upload or (inventory_uploads[0] if inventory_uploads else uploads[0])).original_path).parent / f"{batch.id}_relationship_review.json" if uploads else None
    if review_path and review_path.is_file():
        review = json.loads(review_path.read_text(encoding="utf-8"))
    if products_upload:
        products_raw, products_sidecar = _read_table(products_upload)
        products_map = _semantic_columns(products_raw, products_sidecar, products_upload.file_name)
        product_id_col = _pick(products_map, "product_id")
        product_name_col = _pick(products_map, "product_name")
        if product_id_col:
            family_by_product = _family_lookup(products_raw, product_id_col, product_name_col)

    results = []
    inventory_sources = inventory_uploads or ([products_upload] if products_upload else [])
    for upload in inventory_sources:
        raw, sidecar = _read_table(upload)
        meanings = _semantic_columns(raw, sidecar, upload.file_name)
        stock_col = _pick(meanings, "current_stock")
        store_col = _pick(meanings, "store_id")
        source_product_col = _pick(meanings, "product_id", "product_name", "category")
        if not stock_col:
            continue
        if not (store_col and source_product_col):
            results.append({"source": upload.file_name, "synced": 0, "skipped": len(raw), "message": "Inventory requires product, branch and current-stock fields."})
            continue

        if products_upload and upload.id != products_upload.id:
            candidate = _approved_candidate(review, upload.file_name, products_upload.file_name, "product_id", sidecar, products_sidecar)
            if not candidate:
                raise ValueError(f"Approve the product-ID relationship between {upload.file_name} and {products_upload.file_name} before inventory can be connected to product names and supplier records.")
            left_keys, right_keys = _candidate_keys(candidate, upload.file_name, products_upload.file_name)
            joined, join_stats = _safe_merge(raw, products_raw, left_keys, right_keys, "many_to_one", "inventory-only-to-products", require_full_coverage=True)
            source_product_col = left_keys[0]
            family_values = joined[source_product_col].astype("string").str.strip().map(lambda value: family_by_product.get(str(value).casefold(), pd.NA))
        else:
            join_stats = None
            if products_upload and upload.id == products_upload.id:
                family_col = product_name_col or product_id_col or _pick(meanings, "category")
            else:
                family_col = _pick(meanings, "product_name", "product_id", "category")
            if not family_col:
                continue
            family_values = raw[family_col].astype("string").str.strip()
            if family_col == product_id_col and family_by_product:
                family_values = family_values.map(lambda value: family_by_product.get(str(value).casefold(), value))
            joined = raw

        store_values = _canonical_location_ids(joined[store_col])
        renames = (join_stats or {}).get("right_column_renames", {}) if isinstance(join_stats, dict) else {}

        def value(field, numeric=True):
            """Inventory file value first, then the approved product catalogue's value."""
            own = meanings.get(field)
            series = None
            if own and own in joined.columns:
                series = _numeric_values(joined[own]) if numeric else joined[own].astype("string").str.strip()
            if products_map and joined is not raw:
                cat = products_map.get(field)
                cat = renames.get(cat, cat) if cat else None
                if cat and cat in joined.columns and cat != own:
                    fallback = _numeric_values(joined[cat]) if numeric else joined[cat].astype("string").str.strip()
                    series = fallback if series is None else series.fillna(fallback)
            return series if series is not None else pd.NA

        frame = pd.DataFrame({
            "store_nbr": store_values,
            "family": family_values,
            "current_stock": _numeric_values(joined[stock_col]),
            "unit_cost": value("unit_cost"),
            "current_price": value("unit_price"),
            "lead_time_days": value("lead_time_days"),
            "pack_size": value("pack_size"),
            "supplier_name": value("supplier_name", numeric=False),
        })
        valid = (
            frame["store_nbr"].notna() & (frame["store_nbr"] > 0)
            & frame["family"].notna() & frame["family"].astype("string").str.strip().ne("")
            & frame["current_stock"].notna() & (frame["current_stock"] >= 0)
        )
        skipped_rows = int((~valid).sum())
        frame = frame.loc[valid].copy()
        if not frame.empty:
            frame["store_nbr"] = frame["store_nbr"].astype(int)
            result = sync_inventory_snapshot(db, user, frame, source_name=upload.file_name)
            result.update({"source_rows": len(raw), "skipped": skipped_rows, "relationship_validation": join_stats})
            results.append({"source": upload.file_name, **result})

    supplier_sync = sync_supplier_records_only(db, user, batch, uploads)
    if not results and not supplier_sync.get("suppliers_saved"):
        return None
    batch.status = "processed"
    db.commit()
    return {
        "status": "processed", "dataset_id": batch.id,
        "source_files": len(results) + int(bool(supplier_sync.get("suppliers_saved"))),
        "rows_before_aggregation": 0, "rows_after_aggregation": 0,
        "inventory_sync": results, "supplier_sync": supplier_sync,
        "message": "Product inventory and available supplier records were synchronized. Demand forecasts, stockout risk and dead-stock analysis remain unavailable until dated unit-sales history is connected.",
    }


def sync_supplier_records_only(db, user, batch, uploads) -> dict[str, Any]:
    """Import approved supplier master and product-supplier links without sales."""
    from api.intelligence import Supplier, SupplierProductLink
    from api.saas import Inventory

    supplier_sync = {"suppliers_saved": 0, "product_links_saved": 0}
    suppliers_upload = next((u for u in uploads if u.file_role == "suppliers"), None)
    products_upload = next((u for u in uploads if u.file_role == "products"), None)
    inventory_candidates = [u for u in uploads if u.file_role == "inventory"]
    if products_upload is None and len(inventory_candidates) == 1:
        products_upload = inventory_candidates[0]
    ps_upload = next((u for u in uploads if u.file_role == "product_supplier"), None)
    if not suppliers_upload:
        return supplier_sync

    review_path = Path(suppliers_upload.original_path).parent / f"{batch.id}_relationship_review.json"
    if not review_path.is_file():
        return supplier_sync
    review = json.loads(review_path.read_text(encoding="utf-8"))
    if review.get("business_id") != user.business_id or review.get("dataset_id") != batch.id:
        raise ValueError("The saved supplier relationship review does not belong to this business upload.")

    supplier_raw, supplier_sidecar = _read_table(suppliers_upload)
    supplier_map = _semantic_columns(supplier_raw, supplier_sidecar, suppliers_upload.file_name)
    name_col = _pick(supplier_map, "supplier_name")
    email_col = _pick(supplier_map, "email")
    phone_col = _pick(supplier_map, "phone")
    contact_col = _pick(supplier_map, "contact_name")
    product_candidate = _approved_candidate(review, products_upload.file_name, ps_upload.file_name, "product_id") if products_upload and ps_upload else None
    supplier_candidate = _approved_candidate(review, ps_upload.file_name, suppliers_upload.file_name, "supplier_id") if ps_upload else None
    sid_col = ((_key_for_file(supplier_candidate, suppliers_upload.file_name) or [None])[0]
               if supplier_candidate else None) or _pick(supplier_map, "supplier_id")
    supplier_ids = {}
    for _, row in supplier_raw.iterrows():
        name = str(row.get(name_col) or "").strip() if name_col else ""
        if not name or name.lower() == "nan":
            continue
        supplier = db.query(Supplier).filter(Supplier.business_id == user.business_id, Supplier.name == name).first()
        if not supplier:
            supplier = Supplier(id=str(uuid.uuid4()), business_id=user.business_id, name=name)
            db.add(supplier)
            db.flush()
        if email_col and pd.notna(row.get(email_col)):
            supplier.email = str(row[email_col]).strip()
        if phone_col and pd.notna(row.get(phone_col)):
            supplier.phone = str(row[phone_col]).strip()
        if contact_col and pd.notna(row.get(contact_col)):
            supplier.contact = str(row[contact_col]).strip()
        if sid_col and pd.notna(row.get(sid_col)):
            supplier_ids[str(row[sid_col]).strip().casefold()] = supplier.id
        supplier_sync["suppliers_saved"] += 1

    if not (products_upload and ps_upload):
        return supplier_sync
    if not (product_candidate and supplier_candidate):
        return supplier_sync

    products_raw, products_sidecar = _read_table(products_upload)
    ps_raw, ps_sidecar = _read_table(ps_upload)
    products_map = _semantic_columns(products_raw, products_sidecar, products_upload.file_name)
    ps_map = _semantic_columns(ps_raw, ps_sidecar, ps_upload.file_name)
    ps_status = _pick(ps_map, "status")
    ps_effective_from = _pick(ps_map, "transaction_date")
    ps_effective_to = _pick(ps_map, "event_date")
    reference_date = pd.Timestamp.utcnow().tz_localize(None).normalize()
    if ps_status:
        status_values = ps_raw[ps_status].astype("string").str.strip().str.casefold()
        active_mask = status_values.isin({"active", "current", "enabled", "true", "yes", "1"})
        if active_mask.any():
            ps_raw = ps_raw.loc[active_mask].copy()
        elif status_values.notna().any():
            ps_raw = ps_raw.iloc[0:0].copy()
    if ps_effective_from and not ps_raw.empty:
        effective_from = _parse_order_dates(ps_raw[ps_effective_from], ps_sidecar.get("date_format", "auto"))
        raw_from = ps_raw[ps_effective_from].astype("string").str.strip()
        invalid_from = raw_from.notna() & raw_from.ne("") & effective_from.isna()
        ps_raw = ps_raw.loc[(effective_from.isna() | (effective_from <= reference_date)) & ~invalid_from].copy()
    if ps_effective_to and not ps_raw.empty:
        effective_to = _parse_order_dates(ps_raw[ps_effective_to], ps_sidecar.get("date_format", "auto"))
        raw_to = ps_raw[ps_effective_to].astype("string").str.strip()
        invalid_to = raw_to.notna() & raw_to.ne("") & effective_to.isna()
        ps_raw = ps_raw.loc[(effective_to.isna() | (effective_to >= reference_date)) & ~invalid_to].copy()
    product_id_col = (_key_for_file(product_candidate, products_upload.file_name) or [None])[0] or _pick(products_map, "product_id")
    product_name_col = _pick(products_map, "product_name")
    ps_pid = (_key_for_file(product_candidate, ps_upload.file_name) or [None])[0]
    ps_sid = (_key_for_file(supplier_candidate, ps_upload.file_name) or [None])[0]
    sid_col = (_key_for_file(supplier_candidate, suppliers_upload.file_name) or [None])[0]
    ps_lead = _pick(ps_map, "lead_time_days")
    ps_moq = _pick(ps_map, "minimum_order_quantity")
    ps_primary = _pick(ps_map, "boolean_flag")
    product_id_col = product_id_col or (_key_for_file(product_candidate, products_upload.file_name) or [None])[0]
    if not (product_id_col and ps_pid and ps_sid and sid_col) or ps_raw.empty:
        return supplier_sync

    if ps_effective_from:
        ps_raw["__effective_from_sort"] = _parse_order_dates(ps_raw[ps_effective_from], ps_sidecar.get("date_format", "auto"))
        ps_raw = ps_raw.sort_values("__effective_from_sort", na_position="first")
    ps_raw = ps_raw.drop_duplicates([ps_pid, ps_sid], keep="last").copy()
    ps_product_keys, product_keys = _candidate_keys(product_candidate, ps_upload.file_name, products_upload.file_name)
    ps_with_products, _ = _safe_merge(ps_raw, products_raw, ps_product_keys, product_keys, "many_to_one", "product-supplier-to-products")
    ps_supplier_keys, supplier_keys = _candidate_keys(supplier_candidate, ps_upload.file_name, suppliers_upload.file_name)
    ps_full, _ = _safe_merge(ps_with_products, supplier_raw, ps_supplier_keys, supplier_keys, "many_to_one", "product-supplier-to-suppliers")

    for _, row in ps_full.iterrows():
        supplier_id = supplier_ids.get(str(row.get(ps_sid)).strip().casefold())
        product_id = str(row.get(ps_pid)).strip()
        if not supplier_id or not product_id or product_id.lower() == "nan":
            continue
        link = db.query(SupplierProductLink).filter(
            SupplierProductLink.business_id == user.business_id,
            SupplierProductLink.supplier_id == supplier_id,
            SupplierProductLink.product_id == product_id,
        ).first()
        if not link:
            link = SupplierProductLink(id=str(uuid.uuid4()), business_id=user.business_id, supplier_id=supplier_id, product_id=product_id)
            db.add(link)
        if ps_lead and pd.notna(row.get(ps_lead)):
            lead = pd.to_numeric(pd.Series([row[ps_lead]]), errors="coerce").iloc[0]
            if pd.notna(lead) and 0 < float(lead) <= 365 and float(lead).is_integer():
                link.lead_time_days = int(lead)
        if ps_moq and pd.notna(row.get(ps_moq)):
            moq = _numeric_values(pd.Series([row[ps_moq]])).iloc[0]
            if pd.notna(moq) and float(moq) > 0:
                link.minimum_order_quantity = float(moq)
        if ps_primary:
            link.is_primary = int(str(row.get(ps_primary, "")).strip().casefold() in {"true", "yes", "1", "y"})
        supplier_sync["product_links_saved"] += 1

    db.flush()
    use_name = bool(product_name_col and products_raw[product_name_col].dropna().astype(str).str.strip().nunique() == len(products_raw))
    family_col = product_name_col if use_name else product_id_col
    product_to_family = {
        str(row.get(product_id_col)).strip().casefold(): str(row.get(family_col)).strip()
        for _, row in products_raw.iterrows()
    }
    for product_id, family in product_to_family.items():
        links = db.query(SupplierProductLink).filter(
            SupplierProductLink.business_id == user.business_id,
            SupplierProductLink.product_id == product_id,
        ).all()
        primary_links = [candidate for candidate in links if bool(candidate.is_primary)]
        if len(primary_links) == 1:
            link = primary_links[0]
        elif len(links) == 1:
            link = links[0]
        else:
            continue
        supplier = db.query(Supplier).filter(Supplier.id == link.supplier_id, Supplier.business_id == user.business_id).first()
        if not supplier:
            continue
        for item in db.query(Inventory).filter(
            Inventory.business_id == user.business_id,
            Inventory.family == family,
        ).all():
            item.supplier_name = supplier.name
            if link.lead_time_days:
                item.lead_time_days = link.lead_time_days
            if link.minimum_order_quantity:
                item.minimum_order_quantity = link.minimum_order_quantity
    return supplier_sync
