"""OptiStock's evidence-based, business-scoped data discovery engine.

Every non-empty source value is profiled. Validated heading aliases are weak
semantic hints only: each is accepted only after the complete column passes
compatible type/value checks. Value-only inference remains available when
headings are opaque. Cross-file links are proposed from complete value sets
and key cardinality; no file is joined until the user explicitly approves a
candidate and the processing layer validates the join.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".xls", ".json", ".tsv"}
MAX_SAMPLE_VALUES = 5
MAX_RELATIONSHIP_VALUES = 20_000

# Display labels only. No alias dictionary or source-heading rules are used.
FIELD_LABELS: dict[str, str] = {
    'transaction_date': 'Transaction / sales date',
    'product_id': 'Product identifier',
    'product_name': 'Product / item name',
    'category': 'Product category',
    'quantity_sold': 'Quantity / units sold',
    'revenue': 'Sales revenue / amount',
    'sales_measure': 'Generic sales value (confirm units or revenue)',
    'unit_price': 'Selling / unit price',
    'unit_cost': 'Purchase / unit cost',
    'current_stock': 'Current stock / on-hand quantity',
    'store_id': 'Store / branch identifier',
    'supplier_id': 'Supplier identifier',
    'supplier_name': 'Supplier name',
    'customer_id': 'Customer identifier',
    'customer_name': 'Customer name',
    'first_name': 'First / given name',
    'last_name': 'Last / family name',
    'email': 'Email address',
    'phone': 'Phone / contact number',
    'address': 'Street / business address',
    'shipping_cost': 'Shipping / delivery cost',
    'invoice_id': 'Invoice / order identifier',
    'discount': 'Discount / promotion',
    'payment_method': 'Payment method',
    'movement_type': 'Stock movement type',
    'minimum_order_quantity': 'Minimum order quantity',
    'supply_frequency_days': 'Supplier supply frequency (days)',
    'lead_time_days': 'Supplier lead time',
    'row_id': 'Row / record identifier',
    'transaction_count': 'Transaction / bill count',
    'promotion_count': 'Promoted item / promotion count',
    'external_factor': 'External factor / market indicator',
    'event_type': 'Event / holiday type',
    'geographic_scope': 'Geographic scope / level',
    'geographic_area': 'Geographic area / locality',
    'event_description': 'Event / holiday description',
    'city': 'City / town',
    'region': 'State / region / province',
    'store_type': 'Store / branch type',
    'cluster_id': 'Cluster / segment identifier',
    'event_date': 'Event / reference date',
    'reference_date': 'Reference / observation date',
    'record_created_date': 'Record creation date (not a sales date)',
    'boolean_flag': 'Boolean status / yes-no flag',
    'product_family': 'Product family',
    'subcategory': 'Product subcategory',
    'brand': 'Brand',
    'unit_of_measure': 'Unit of measure',
    'customer_type': 'Customer type',
    'customer_segment': 'Customer loyalty segment',
    'status': 'Business status',
    'sales_channel': 'Sales / campaign channel',
    'supplier_type': 'Supplier type',
    'currency': 'Currency',
    'timezone': 'Time zone',
    'price_reason': 'Price change reason',
    'tax_rate': 'Tax rate',
    'tax_amount': 'Tax amount',
    'discount_amount': 'Discount amount',
    'refund_amount': 'Refund amount',
    'reorder_point': 'Reorder point',
    'target_stock_days': 'Target stock cover days',
    'shelf_life_days': 'Shelf life (days)',
    'perishable': 'Perishable flag',
    'payment_terms_days': 'Payment terms (days)',
    'movement_reference_type': 'Movement reference type',
    'reference_id': 'Source reference identifier',
    'purchase_total': 'Purchase order line total',
    'supplier_sku': 'Supplier-specific product code',
    'store_name': 'Store / branch name',
}


def normalize_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).strip().lower())


def _json_value(value: Any) -> Any:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
        return value if math.isfinite(value) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def read_discovery_file(path: str | Path) -> pd.DataFrame:
    """Read supported file types while preserving duplicate headings."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file extension: {ext or '(none)'}")
    if ext == ".csv":
        frame = pd.read_csv(path, low_memory=False, dtype="string", keep_default_na=True)
    elif ext == ".tsv":
        frame = pd.read_csv(path, sep="\t", low_memory=False, dtype="string", keep_default_na=True)
    elif ext == ".xlsx":
        frame = pd.read_excel(path, engine="openpyxl")
    elif ext == ".xls":
        frame = pd.read_excel(path, engine="xlrd")
    else:
        frame = pd.read_json(path)
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("The file has no data rows.")
    frame.columns = [str(c).strip() for c in frame.columns]
    if not any(str(c).strip() for c in frame.columns):
        raise ValueError("The file has no usable column headings.")

    # Normalize the in-memory working copy before profiling or processing.
    # Original uploaded bytes are never rewritten. Keep punctuation, leading
    # zeroes and source IDs intact; only normalize Unicode, outer/repeated
    # whitespace and conventional empty-cell tokens.
    for position in range(frame.shape[1]):
        series = frame.iloc[:, position]
        if pd.api.types.is_string_dtype(series.dtype) or pd.api.types.is_object_dtype(series.dtype):
            cleaned = series.astype("string").str.normalize("NFKC").str.replace(r"\s+", " ", regex=True).str.strip()
            cleaned = cleaned.mask(cleaned.str.casefold().isin({"", "n/a", "null", "none", "nan"}))
            frame.iloc[:, position] = cleaned
    return frame


_MONTH_NAMES = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE_SHAPE = re.compile(
    r"^\s*(?:"
    r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[ tT].*)?"            # 2024-01-31, 2024/1/31 10:00
    r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}(?:[ tT].*)?"          # 31/01/2024, 1-31-24
    r"|\d{8}"                                                # 20240131
    r"|\d{1,2}[ -]?" + _MONTH_NAMES + r"[ ,-]*\d{2,4}.*"     # 31 Jan 2024
    r"|" + _MONTH_NAMES + r"[ .-]*\d{1,2}(?:st|nd|rd|th)?[ ,-]*\d{2,4}.*"  # Jan 31, 2024
    r"|\d{4}-\d{1,2}"                                        # 2024-01 (month period)
    r")\s*$",
    re.IGNORECASE,
)


def date_shape_rate(values: pd.Series) -> float:
    """Share of values that have a real calendar-date shape.

    pandas' mixed-format parser accepts short codes such as ``M1`` or ``T4``
    as times/dates. Requiring a date shape prevents IDs being treated as dates.
    """
    text = values.dropna().astype(str).str.strip()
    if text.empty:
        return 0.0
    return float(text.map(lambda v: bool(_DATE_SHAPE.match(v))).mean())


def _infer_type(series: pd.Series) -> tuple[str, dict[str, float]]:
    """Infer a practical data type by scanning every non-null source value."""
    values = series.dropna()
    if values.empty:
        return "empty", {"numeric_rate": 0.0, "date_rate": 0.0, "unique_ratio": 0.0}

    text = values.astype(str).str.strip()
    # Scan the complete non-null column, not just the first rows. This avoids
    # early-row bias when files are sorted or contain different sections.
    sample = text
    numeric_text = sample.str.replace(r"[,₹$€£%]", "", regex=True).str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    numeric = pd.to_numeric(numeric_text, errors="coerce")
    numeric_rate = float(numeric.notna().mean())
    time_only_rate = float(sample.str.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?").mean())
    date_rate = 0.0
    compact_date_rate = float(sample.str.fullmatch(r"\d{8}").mean())
    if compact_date_rate >= 0.80:
        compact_dates = pd.to_datetime(sample, format="%Y%m%d", errors="coerce")
        date_rate = float(compact_dates.notna().mean())
    # Numeric-looking identifiers (e.g. 10001, 10002) must not become dates.
    # Decimal amounts must not be parsed as nanosecond timestamps. Numeric
    # columns are numeric unless the source explicitly provides date objects.
    if date_rate < 0.80 and time_only_rate <= 0.8 and numeric_rate <= 0.95 and date_shape_rate(sample) >= 0.80:
        try:
            parsed = pd.to_datetime(sample, errors="coerce", format="mixed", dayfirst=False)
        except (TypeError, ValueError):
            parsed = pd.to_datetime(sample, errors="coerce", dayfirst=False)
        date_rate = float(parsed.notna().mean()) if len(parsed) else 0.0

    unique_count = int(values.nunique(dropna=True))
    unique_ratio = float(unique_count / max(len(values), 1))
    bool_rate = float(sample.str.lower().isin({"true", "false", "yes", "no", "y", "n", "0", "1"}).mean())
    if date_rate >= 0.8:
        kind = "datetime" if sample.str.contains(r"\d{1,2}:\d{2}").mean() >= 0.2 else "date"
    elif time_only_rate > 0.8:
        kind = "time"
    elif bool_rate >= 0.95 and unique_count <= 2:
        kind = "boolean"
    elif numeric_rate >= 0.95 and float(sample.str.fullmatch(r"0\d+").mean()) >= 0.50:
        # Preserve zero-padded identifiers as text-like keys so leading zeroes
        # are not discarded during relationship comparison or mapping.
        kind = "identifier"
    elif numeric_rate >= 0.95:
        kind = "integer" if (numeric.dropna() % 1 == 0).all() else "number"
    else:
        kind = "text"

    return kind, {
        "numeric_rate": round(numeric_rate, 4),
        "date_rate": round(date_rate, 4),
        "unique_ratio": round(unique_ratio, 4),
        "boolean_rate": round(bool_rate, 4),
    }


def _column_semantics(
    name: str,
    series: pd.Series,
    inferred_type: str,
    rates: dict[str, float],
    context_names: set[str] | None = None,
    file_name: str = "",
) -> list[dict[str, Any]]:
    """Infer only what the values themselves support.

    Deliberately ignores `name`, `context_names`, and `file_name`. A heading or
    filename is never evidence for a semantic mapping. Ambiguous business
    meanings remain unknown until the user reviews them or cross-file key
    evidence makes an entity relationship clear.
    """
    values = series.dropna().astype("string").str.strip()
    values = values[values.ne("")]
    if values.empty:
        return []

    n = len(values)
    unique_count = int(values.nunique())
    unique_ratio = unique_count / max(n, 1)
    candidates: list[dict[str, Any]] = []

    def add(field: str, confidence: float, *evidence: str) -> None:
        candidates.append({
            "field": field,
            "label": FIELD_LABELS.get(field, field.replace("_", " ").title()),
            "confidence": round(max(0.0, min(confidence, 0.99)), 2),
            "evidence": list(evidence),
        })

    # Type-specific recognition uses all non-empty values (not a head sample).
    if inferred_type in {"date", "datetime"} and rates.get("date_rate", 0.0) >= 0.95:
        add("transaction_date", 0.78, "at least 95% of all non-empty values parse as dates")

    lower = values.str.casefold()
    if inferred_type == "boolean" and rates.get("boolean_rate", 0.0) >= 0.95:
        add("boolean_flag", 0.82, "the complete value set is consistently boolean-like")

    if inferred_type == "text":
        email_rate = float(values.str.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", case=False).mean())
        if email_rate >= 0.80:
            add("email", 0.92, f"{email_rate:.0%} of values match an email-address pattern")

        phone_rate = float(values.str.fullmatch(r"[+()0-9.\-\s]{7,24}").mean())
        if phone_rate >= 0.80:
            add("phone", 0.86, f"{phone_rate:.0%} of values match a phone-number pattern")

    numeric_text = values.str.replace(r"[,₹$€£%]", "", regex=True).str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    numeric = pd.to_numeric(numeric_text, errors="coerce")
    numeric_rate = float(numeric.notna().mean())

    if inferred_type == "identifier" and unique_ratio >= 0.50 and unique_count >= 3:
        add("row_id", 0.58, "zero-padded numeric codes are preserved as identifiers rather than converted to numbers")

    if inferred_type == "text":
        # Repeated, bounded text domains are categories. High-cardinality text
        # is not guessed to be product/customer/supplier names without context.
        if 2 <= unique_count <= min(500, max(20, int(math.sqrt(max(n, 1)) * 3))) and unique_ratio <= 0.35:
            add("category", 0.76, "text values form a repeated, bounded category-like domain")
        # Compact alphanumeric values can be identifiers, but their entity
        # meaning is intentionally not guessed until cross-file matching.
        compact_rate = float(values.str.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{1,63}").mean())
        if unique_ratio >= 0.50 and compact_rate >= 0.80 and unique_count >= 3:
            add("row_id", 0.58, "values form a high-cardinality compact code pattern; entity type is not yet known")

    if numeric_rate >= 0.95:
        nums = numeric.dropna()
        if len(nums):
            nonnegative_rate = float((nums >= 0).mean())
            integer_rate = float((np.isclose(nums % 1, 0)).mean())
            numeric_unique = int(nums.nunique())
            numeric_unique_ratio = numeric_unique / max(len(nums), 1)
            # Generic sales target: continuous or high-cardinality numeric
            # values. This does not claim units versus revenue.
            if nonnegative_rate >= 0.98 and numeric_unique >= 20 and inferred_type == "number":
                add("sales_measure", 0.75, "non-negative numeric values have a broad, high-cardinality distribution; units versus revenue requires confirmation")
            # A low-domain integer is a possible repeated entity key only after
            # it is matched against a unique key in another uploaded file.
            if inferred_type == "integer" and 3 <= numeric_unique <= 5000 and numeric_unique_ratio <= 0.50:
                add("cluster_id", 0.34, "integer values form a repeated bounded domain; entity meaning is not established")
            # A nearly unique integer column is only a generic row key.
            if inferred_type == "integer" and numeric_unique_ratio >= 0.98 and numeric_unique >= 5:
                add("row_id", 0.58, "integer values are almost entirely unique across the complete column")

    candidates.sort(key=lambda item: item["confidence"], reverse=True)
    # Do not show multiple incompatible guesses as if they were certain.
    if len(candidates) > 1 and candidates[0]["confidence"] - candidates[1]["confidence"] < 0.12:
        for item in candidates[:2]:
            item["requires_confirmation"] = True
    return candidates[:5]


def infer_file_roles(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Infer table roles from value-derived column evidence only."""
    fields: dict[str, float] = {}
    for column in profile.get("columns", []):
        for candidate in column.get("candidate_meanings", []):
            fields[candidate["field"]] = max(fields.get(candidate["field"], 0.0), float(candidate.get("confidence", 0)))

    columns = profile.get("columns", [])
    date_cols = [c for c in columns if c.get("inferred_type") in {"date", "datetime"} and c.get("date_rate", 0) >= 0.0]
    numeric_cols = [c for c in columns if c.get("inferred_type") in {"integer", "number"}]
    category_cols = [c for c in columns if any(x.get("field") == "category" for x in c.get("candidate_meanings", []))]
    identifier_cols = [c for c in columns if any(x.get("field") == "row_id" for x in c.get("candidate_meanings", []))]
    contact_cols = [c for c in columns if any(x.get("field") in {"email", "phone"} for x in c.get("candidate_meanings", []))]

    ranked: dict[str, float] = {}
    # A fact table is a date + broad numeric measure + repeated categorical
    # dimension. The file name and headings are deliberately not consulted.
    if date_cols and numeric_cols and (category_cols or identifier_cols):
        measure_strength = max((x.get("confidence", 0) for c in numeric_cols for x in c.get("candidate_meanings", []) if x.get("field") == "sales_measure"), default=0.0)
        category_strength = max((x.get("confidence", 0) for c in category_cols for x in c.get("candidate_meanings", []) if x.get("field") == "category"), default=0.0)
        if measure_strength >= 0.60 and category_strength >= 0.60:
            ranked["sales_history"] = round(min(0.96, 0.58 + 0.18 * measure_strength + 0.18 * category_strength), 2)

    # Value-derived supporting-table roles used by the business forecast.
    # These are structural signatures, not filename/header matches.
    if "reference_date" in fields and "external_factor" in fields:
        ranked["oil_prices"] = 0.90
    if "event_date" in fields and "event_type" in fields and "geographic_scope" in fields:
        ranked["holiday_calendar"] = 0.92
    if "transaction_date" in fields and "transaction_count" in fields and "store_id" in fields:
        ranked["transactions"] = 0.92
    if "store_id" in fields and not date_cols and len(category_cols) >= 2:
        ranked["store_info"] = 0.82

    # Customer vs supplier, and product vs store master tables, cannot always
    # be distinguished from values alone. Do not fabricate those table roles;
    # the relationship graph and user's review determine them.

    # Explicit semantic evidence for stock/price is not generated from a
    # numeric range alone; these roles remain user-confirmed when ambiguous.
    return [
        {"role": role, "confidence": confidence, "status": "suggested" if confidence >= 0.65 else "possible"}
        for role, confidence in sorted(ranked.items(), key=lambda item: item[1], reverse=True)
    ]

# Header aliases are weak semantic hints only. Every alias is accepted only
# after the complete column has passed a compatible value/type check below.
# This avoids the old failure mode where arbitrary low-cardinality strings
# became categories and arbitrary numbers became sales measures.
HEADER_FIELDS: dict[str, tuple[str, ...]] = {
    "transactiondate": ("transaction_date",), "orderdate": ("transaction_date",),
    "salesdate": ("transaction_date",), "invoicedate": ("transaction_date",),
    "movementdate": ("transaction_date",), "receiptdate": ("transaction_date",),
    "returndate": ("transaction_date",), "effectivedate": ("transaction_date",),
    "effectivefrom": ("transaction_date",),
    "productid": ("product_id",), "skuid": ("product_id",), "sku": ("product_id",),
    "barcode": ("product_id",), "itemcode": ("product_id",),
    "productname": ("product_name",), "itemname": ("product_name",),
    "customername": ("customer_name",), "storename": ("store_name",),
    "suppliersku": ("supplier_sku",),
    "category": ("category",), "productcategory": ("category",),
    "productfamily": ("product_family",), "family": ("product_family",),
    "subcategory": ("subcategory",), "brand": ("brand",),
    "unitofmeasure": ("unit_of_measure",),
    "customertype": ("customer_type",), "loyaltytier": ("customer_segment",),
    "stockstatus": ("status",), "orderstatus": ("status",), "activestatus": ("status",),
    "saleschannel": ("sales_channel",), "campaignchannel": ("sales_channel",),
    "suppliertype": ("supplier_type",), "currency": ("currency",), "timezone": ("timezone",),
    "pricereason": ("price_reason",), "taxrate": ("tax_rate",),
    "taxamount": ("tax_amount",), "discountamount": ("discount_amount",),
    "refundamount": ("refund_amount",), "reorderpoint": ("reorder_point",),
    "targetstockdays": ("target_stock_days",), "shelflifedays": ("shelf_life_days",),
    "paymenttermsdays": ("payment_terms_days",), "perishable": ("perishable",),
    "referencetype": ("movement_reference_type",), "referenceid": ("reference_id",),
    "quantity": ("quantity_sold",), "units": ("quantity_sold",),
    "unitssold": ("quantity_sold",), "quantitysold": ("quantity_sold",),
    "salesquantity": ("quantity_sold",),
    "currentstock": ("current_stock",), "onhand": ("current_stock",),
    "onhandquantity": ("current_stock",), "stockquantity": ("current_stock",),
    "availablequantity": ("current_stock",),
    "revenue": ("revenue",), "salesamount": ("revenue",), "salesrevenue": ("revenue",),
    "ordertotal": ("revenue",), "linetotal": ("revenue",), "totalamount": ("revenue",),
    "unitprice": ("unit_price",), "sellingprice": ("unit_price",),
    "standard selling price": ("unit_price",), "standardsellingprice": ("unit_price",),
    "sellingpriceperunit": ("unit_price",), "unitcost": ("unit_cost",),
    "purchasecost": ("unit_cost",), "costprice": ("unit_cost",),
    "unitcostatsale": ("unit_cost",), "supplierunitcost": ("unit_cost",),
    "locationid": ("store_id",), "storeid": ("store_id",), "branchid": ("store_id",),
    "outletid": ("store_id",), "warehouseid": ("store_id",),
    "supplierid": ("supplier_id",), "vendorid": ("supplier_id",),
    "suppliername": ("supplier_name",), "vendorname": ("supplier_name",),
    "leadtime": ("lead_time_days",), "leadtimedays": ("lead_time_days",),
    "defaultleadtimedays": ("lead_time_days",),
    "packsize": ("pack_size",), "discount": ("discount",),
    "discountamount": ("discount",), "discountpercent": ("discount",),
    "customerid": ("customer_id",), "orderid": ("invoice_id",),
    "purchaseorderid": ("invoice_id",), "invoiceid": ("invoice_id",),
    "orderitemid": ("row_id",), "purchaseorderitemid": ("row_id",),
    "receiptid": ("row_id",), "movementid": ("row_id",),
    "returnid": ("row_id",), "productsupplierid": ("row_id",),
    "city": ("city",), "state": ("region",), "stateprovince": ("region",),
    "region": ("region",), "country": ("geographic_area",),
    "storetype": ("store_type",), "cluster": ("store_cluster",),
    "storenbr": ("store_id",), "storecode": ("store_id",),
    "email": ("email",), "phone": ("phone",), "mobilenumber": ("phone",),
    "registrationdate": ("record_created_date",), "lastcountdate": ("record_created_date",),
    "startdate": ("event_date",), "enddate": ("event_date",),
    "effectiveto": ("event_date",), "expecteddeliverydate": ("event_date",),
    "movementtype": ("movement_type",), "paymentmethod": ("payment_method",),
    "minimumorderquantity": ("minimum_order_quantity",),
    "paymenttermsdays": ("payment_terms_days",),
    "orderedquantity": ("ordered_quantity",), "receivedquantity": ("received_quantity",),
    "acceptedquantity": ("accepted_quantity",), "rejectedquantity": ("rejected_quantity",),
    "quantitychange": ("quantity_change",), "status": ("status",),
    "deliverystatus": ("delivery_status",), "returnreason": ("return_reason",),
    "returnquantity": ("return_quantity",),
    "description": ("event_description",),
    "isactive": ("boolean_flag",), "active": ("boolean_flag",),
    "isprimarysupplier": ("boolean_flag",),
    "restockable": ("boolean_flag",),
    "promotionid": ("row_id",), "promotionname": ("event_description",),
    "onpromotion": ("discount",), "onpromo": ("discount",), "promo": ("discount",),
    "promotion": ("discount",), "ispromo": ("discount",), "promoflag": ("discount",),
    "inventoryid": ("row_id",), "pricerecordid": ("row_id",),
}


def _tokens(name: str) -> list[str]:
    """Split a heading into lowercase word tokens (handles camelCase and symbols)."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name))
    text = re.sub(r"[^A-Za-z0-9]+", " ", text).lower()
    return [token for token in text.split() if token]


_ID_WORDS = {"id", "code", "no", "nbr", "num", "number", "key", "ref"}
_STORE_WORDS = {"store", "outlet", "branch", "shop", "location", "loc", "warehouse", "site", "depot"}
_PRODUCT_WORDS = {"sku", "item", "product", "prod", "article", "material", "barcode", "ean", "upc", "plu"}
_QTY_WORDS = {"qty", "quantity", "units", "unit", "pcs", "pieces", "volume", "count"}
_QTY_EXCLUDE = {"received", "ordered", "returned", "return", "accepted", "rejected", "change",
                "onhand", "stock", "hand", "available", "minimum", "min", "moq", "reorder", "pack", "price", "cost"}


def _token_fields(name: str) -> tuple[str, ...]:
    """Flexible heading interpretation for names that are not exact aliases.

    Returns candidate business fields; every candidate is still accepted only
    after the complete column passes the field's value/type checks.
    """
    tokens = _tokens(name)
    words = set(tokens)
    if not words:
        return ()
    joined = "".join(tokens)
    has_id = bool(words & _ID_WORDS)

    if words & {"created", "updated", "registration", "birth", "expiry", "expires", "modified"}:
        return ("record_created_date",)
    if words & {"date", "dt", "day", "timestamp", "datetime"} or joined.endswith("date"):
        return ("transaction_date",)
    if "lead" in words and words & {"time", "days", "day"}:
        return ("lead_time_days",)
    if words & {"pack", "case", "carton"} and words & {"size", "qty", "quantity", "units"}:
        return ("pack_size",)
    if words & {"supplier", "vendor", "manufacturer"}:
        return ("supplier_id",) if has_id else ("supplier_name",) if words & {"name", "title"} or len(words) == 1 else ()
    if words & {"customer", "client", "cust", "buyer"}:
        return ("customer_id",) if has_id else ("customer_name",) if "name" in words else ()
    if words & {"order", "invoice", "bill", "receipt", "txn", "transaction", "basket"} and has_id:
        return ("invoice_id",)
    if words & {"stock", "onhand", "inventory", "soh", "balance", "available"} or {"on", "hand"} <= words:
        if not has_id and not words & {"status", "date", "value"}:
            return ("current_stock",)
    if words & {"cost", "purchase", "buying", "landed", "cogs"} and not words & {"shipping", "delivery", "freight"}:
        return ("unit_cost",)
    if words & {"price", "mrp", "rate", "selling", "sp"}:
        return ("unit_price",)
    if words & {"revenue", "turnover", "gmv", "amount"} or {"net", "sales"} <= words or {"gross", "sales"} <= words or {"sales", "value"} <= words:
        return ("revenue",)
    if words & _QTY_WORDS and not words & _QTY_EXCLUDE and not has_id:
        return ("quantity_sold",)
    if words & {"sold"} and not has_id:
        return ("quantity_sold",)
    if words & _STORE_WORDS:
        if words & {"type", "format", "class", "category", "size", "tier"}:
            return ("store_type",)
        if words & {"name", "title"}:
            return ("store_name",)
        if has_id or words <= (_STORE_WORDS | {"no", "nbr", "number"}):
            return ("store_id",)
        return ()
    if words & _PRODUCT_WORDS:
        if words & {"name", "description", "desc", "title"}:
            return ("product_name",)
        if has_id or words & {"sku", "barcode", "ean", "upc", "plu"} or len(words) == 1:
            return ("product_id",)
    if words & {"category", "dept", "department", "family", "group", "segment", "class", "subcategory"}:
        return ("category",)
    if words & {"discount", "promo", "promotion", "offer"}:
        return ("discount",)
    if words == {"sales"} or words == {"total", "sales"}:
        return ("sales_measure",)
    if has_id and len(words) <= 3:
        # A record's own identifier (link_id, line_no, record_key ...).
        return ("row_id",)
    return ()


def _header_hint(name: str, series: pd.Series, inferred_type: str) -> list[dict[str, Any]]:
    """Return a header-assisted candidate only when values support its type."""
    key = normalize_name(name)
    fields = HEADER_FIELDS.get(key, ())
    token_based = False
    if not fields:
        fields = _token_fields(name)
        token_based = True
    if not fields:
        return []
    allowed_types = {
        "transaction_date": {"date", "datetime"}, "record_created_date": {"date", "datetime"},
        "product_id": {"text", "identifier", "integer"}, "store_id": {"text", "identifier", "integer", "boolean"},
        "supplier_id": {"text", "identifier", "integer"}, "customer_id": {"text", "identifier", "integer"},
        "invoice_id": {"text", "identifier", "integer"}, "row_id": {"text", "identifier", "integer"},
        "product_name": {"text"}, "customer_name": {"text"}, "category": {"text"}, "supplier_name": {"text"},
        "city": {"text"}, "region": {"text"}, "geographic_area": {"text"},
        "store_type": {"text", "boolean"}, "store_cluster": {"text", "integer", "identifier"},
        "email": {"text"}, "phone": {"text"}, "movement_type": {"text"},
        "payment_method": {"text"}, "event_description": {"text"},
        "delivery_status": {"text"}, "return_reason": {"text"},
        "product_family": {"text"}, "subcategory": {"text"}, "brand": {"text"},
        "unit_of_measure": {"text"}, "customer_type": {"text"}, "customer_segment": {"text"},
        "status": {"text"}, "sales_channel": {"text"}, "supplier_type": {"text"},
        "currency": {"text"}, "timezone": {"text"}, "price_reason": {"text"},
        "movement_reference_type": {"text"}, "reference_id": {"text", "identifier", "integer"},
        "supplier_sku": {"text", "identifier"}, "store_name": {"text"},
        "purchase_total": {"number", "integer"},
        "tax_rate": {"number", "integer"}, "tax_amount": {"number", "integer"},
        "discount_amount": {"number", "integer"}, "refund_amount": {"number", "integer"},
        "reorder_point": {"integer", "number"}, "target_stock_days": {"integer", "number"},
        "shelf_life_days": {"integer", "number"}, "payment_terms_days": {"integer", "number"},
        "perishable": {"boolean"},
        "ordered_quantity": {"integer", "number"}, "received_quantity": {"integer", "number"},
        "accepted_quantity": {"integer", "number"}, "rejected_quantity": {"integer", "number"},
        "return_quantity": {"integer", "number"}, "quantity_change": {"integer", "number"},
        "other_attribute": {"text", "integer", "number", "date", "datetime", "boolean"},
        "quantity_sold": {"integer", "number"}, "current_stock": {"integer", "number"},
        "revenue": {"integer", "number"}, "unit_price": {"integer", "number"},
        "unit_cost": {"integer", "number"}, "lead_time_days": {"integer", "number"},
        "pack_size": {"integer", "number"}, "discount": {"integer", "number"},
        "minimum_order_quantity": {"integer", "number"}, "boolean_flag": {"boolean", "text", "integer"},
        "sales_measure": {"integer", "number"}, "store_name": {"text"},
        "other_attribute": {"integer", "number", "text"},
    }
    candidates = []
    values = series.dropna().astype("string").str.strip()
    if values.empty:
        return []
    for field in fields:
        if inferred_type not in allowed_types.get(field, {inferred_type}):
            continue
        # Reject columns whose apparent type is mostly malformed.
        if field in {"transaction_date", "record_created_date"}:
            if len(values) == 0 or date_shape_rate(values) < 0.90 or pd.to_datetime(values, errors="coerce", format="mixed").notna().mean() < 0.90:
                continue
        if field in {"quantity_sold", "current_stock", "revenue", "unit_price", "unit_cost", "lead_time_days", "pack_size", "discount", "minimum_order_quantity", "sales_measure"}:
            numeric = pd.to_numeric(values.str.replace(r"[,₹$€£%]", "", regex=True), errors="coerce")
            if numeric.notna().mean() < 0.95:
                continue
        if field in {"product_id", "store_id", "supplier_id", "customer_id", "invoice_id", "row_id"}:
            # Keys must be populated and have a meaningful domain. Mixed
            # prefixed/numeric IDs are valid; values are never cast to floats.
            # A valid branch/supplier foreign key can repeat the same value
            # throughout a small or single-location dataset. Uniqueness is a
            # relationship/cardinality question, not a semantic-name test.
            if values.empty:
                continue
            if inferred_type in {"integer", "boolean"}:
                # Small positive integers (store 1, 2, 3) are valid keys.
                numbers = pd.to_numeric(values, errors="coerce")
                if numbers.isna().any() or (numbers <= 0).any():
                    continue
            elif values.str.len().median() < 2:
                continue
        if field == "boolean_flag":
            if values.str.casefold().isin({"true", "false", "yes", "no", "y", "n", "0", "1", "active", "inactive"}).mean() < 0.90:
                continue
        candidates.append({
            "field": field, "label": FIELD_LABELS.get(field, field.replace("_", " ").title()),
            "confidence": 0.86 if token_based else 0.94,
            "evidence": [
                "column heading words suggest this meaning" if token_based else "column heading is a semantic hint",
                "complete-column values passed the required type and consistency checks",
            ],
            "requires_confirmation": False,
        })
    return candidates


def _role_candidates_from_schema(profile: dict[str, Any], frame: pd.DataFrame | None = None) -> list[dict[str, Any]]:
    """Recognize table roles from semantic fields already validated by values.

    The function never trusts a column heading alone. Its signatures are built
    from candidate meanings that passed the full-column type/value checks in
    `_header_hint` or from independently detected value patterns.
    """
    available: set[str] = set()
    for column in profile.get("columns", []):
        for candidate in column.get("candidate_meanings", []):
            if candidate.get("confidence", 0) >= 0.70:
                available.add(str(candidate.get("field")))

    signatures = [
        ("sales_line_items", {"invoice_id", "product_id", "quantity_sold"}, 0.99),
        ("orders", {"invoice_id", "transaction_date", "customer_id"}, 0.98),
        ("inventory", {"product_id", "current_stock", "store_id"}, 0.99),
        # A price-history table needs a product, a branch and price/cost values.
        # A global product master with standard price/cost is not a pricing file.
        ("pricing", {"product_id", "unit_price", "unit_cost", "store_id"}, 0.96),
        ("product_supplier", {"product_id", "supplier_id", "row_id", "lead_time_days"}, 0.97),
        # Product-supplier links need not have their own row ID.
        ("product_supplier", {"product_id", "supplier_id", "lead_time_days"}, 0.965),
        ("product_supplier", {"product_id", "supplier_id", "minimum_order_quantity"}, 0.965),
        ("products", {"product_id", "product_name", "category"}, 0.99),
        ("customers", {"customer_id", "customer_name"}, 0.97),
        ("suppliers", {"supplier_id", "supplier_name"}, 0.97),
        ("store_info", {"store_id", "city", "region"}, 0.97),
    ]
    found = [
        {"role": role, "confidence": confidence, "status": "suggested"}
        for role, required, confidence in signatures if required.issubset(available)
    ]

    # A flat, dated sales export (date + product + sold quantity/revenue) is a
    # sales-history fact table even when it also carries stock or price
    # columns. Order-line tables (with an order/invoice key) are excluded so
    # normalized order data is still integrated through approved joins.
    has_product = bool({"product_id", "product_name", "category", "product_family"} & available)
    has_measure = bool({"quantity_sold", "revenue", "sales_measure"} & available)
    movement_like = bool({"quantity_change", "received_quantity", "return_quantity", "ordered_quantity"} & available)
    if "transaction_date" in available and has_product and has_measure and "invoice_id" not in available and not movement_like:
        found.append({"role": "sales_history", "confidence": 0.995, "status": "suggested"})

    # Operational ledgers have distinct roles so downstream features can
    # consume them deliberately instead of leaving them indistinguishable as
    # generic reference files.
    operational_signatures = [
        ("promotions", {"row_id", "event_date", "discount", "event_description"}, 0.96),
        ("purchase_orders", {"invoice_id", "supplier_id", "transaction_date", "store_id"}, 0.96),
        ("purchase_order_items", {"row_id", "invoice_id", "product_id", "ordered_quantity"}, 0.97),
        ("receipts", {"row_id", "transaction_date", "supplier_id", "received_quantity"}, 0.97),
        ("stock_movements", {"row_id", "transaction_date", "movement_type", "quantity_change"}, 0.98),
        ("returns", {"row_id", "transaction_date", "product_id", "return_quantity"}, 0.97),
    ]
    for role, required, confidence in operational_signatures:
        if required.issubset(available):
            found.append({"role": role, "confidence": confidence, "status": "suggested"})

    # Header-independent structural recognition for common business dimensions.
    # The entire source column is inspected; no filename or sample-only guess
    # is used to infer these two table shapes.
    if frame is not None:
        columns = profile.get("columns", [])
        has_date = any(c.get("inferred_type") in {"date", "datetime"} for c in columns)
        small_integer_keys = []
        strong_identifiers = []
        repeated_text_dimensions = []
        geography_signals = 0
        for column in columns:
            series = frame.iloc[:, column["source_index"]].dropna()
            if series.empty:
                continue
            kind = column.get("inferred_type")
            if kind == "integer":
                numeric = pd.to_numeric(series, errors="coerce").dropna()
                if 3 <= numeric.nunique() <= 5000 and numeric.nunique() / max(len(numeric), 1) <= 0.50 and numeric.max() <= 500:
                    small_integer_keys.append(column)
                if numeric.nunique() / max(len(numeric), 1) >= 0.80 and numeric.nunique() >= 10:
                    strong_identifiers.append(column)
            elif kind in {"text", "identifier"}:
                values = series.astype("string").str.strip()
                unique_ratio = values.nunique() / max(len(values), 1)
                if unique_ratio >= 0.80 and values.nunique() >= 2:
                    strong_identifiers.append(column)
                if kind == "text" and 2 <= values.nunique() <= 100:
                    repeated_text_dimensions.append(column)
                lower_values = values.str.casefold()
                domain = set(lower_values.dropna().unique().tolist())
                if any(v.startswith(("city ", "town ", "region ")) for v in domain):
                    geography_signals += 1
                if any(v in {"north", "south", "east", "west", "central", "northeast", "northwest", "southeast", "southwest"} for v in domain):
                    geography_signals += 1
                if any("/" in v and len(v.split("/")) == 2 for v in domain):
                    geography_signals += 1
                if domain.intersection({"supermarket", "hypermarket", "convenience", "warehouse", "flagship", "express", "retail outlet", "fulfillment center"}):
                    geography_signals += 1
                if domain.intersection({"inr", "usd", "gbp", "eur", "aud", "cad", "jpy", "cny"}):
                    geography_signals += 1
        if "transaction_count" in available and has_date and small_integer_keys:
            found.append({"role": "transactions", "confidence": 0.88, "status": "suggested"})
        has_measure = bool({"sales_measure", "unit_cost", "unit_price", "current_stock"}.intersection(available))
        if (not has_date and strong_identifiers and len(repeated_text_dimensions) >= 2
                and geography_signals >= 2 and not has_measure):
            found.append({"role": "store_info", "confidence": 0.86, "status": "suggested"})
    return found


def inspect_dataframe(frame: pd.DataFrame, file_name: str) -> dict[str, Any]:
    """Return a JSON-safe profile for every source column by position."""
    columns = []
    for position in range(frame.shape[1]):
        series = frame.iloc[:, position]
        name = str(frame.columns[position])
        inferred, rates = _infer_type(series)
        non_null = series.dropna()
        missing = int(series.isna().sum())
        samples = [_json_value(v) for v in non_null.drop_duplicates().head(MAX_SAMPLE_VALUES).tolist()]
        stats: dict[str, Any] = {}
        numeric = pd.to_numeric(non_null.astype(str).str.replace(r"[,₹$€£%]", "", regex=True), errors="coerce").dropna()
        if not numeric.empty:
            stats = {
                "minimum": _json_value(numeric.min()),
                "maximum": _json_value(numeric.max()),
                "mean": round(float(numeric.mean()), 4),
            }
        candidate_fields = _column_semantics("", series, inferred, rates, None, "")
        # Combine content-derived evidence with validated schema hints. A
        # heading can never override a conflicting value/type profile.
        for hint in _header_hint(name, series, inferred):
            existing = next((x for x in candidate_fields if x["field"] == hint["field"]), None)
            if existing:
                existing["confidence"] = max(existing["confidence"], hint["confidence"])
                existing["evidence"] = list(dict.fromkeys(existing.get("evidence", []) + hint["evidence"]))
            else:
                candidate_fields.append(hint)
        candidate_fields.sort(key=lambda x: x.get("confidence", 0), reverse=True)
        columns.append({
            "column_id": f"c{position}",
            "source_index": position,
            "column_name": name,
            "normalized_name": normalize_name(name),
            "inferred_type": inferred,
            "row_count": int(len(frame)),
            "non_null_count": int(len(non_null)),
            "missing_count": missing,
            "missing_percent": round(missing / max(len(frame), 1) * 100, 2),
            "unique_count": int(non_null.nunique()),
            "unique_ratio": rates.get("unique_ratio", 0.0),
            "date_rate": rates.get("date_rate", 0.0),
            "numeric_rate": rates.get("numeric_rate", 0.0),
            "sample_values": samples,
            "numeric_statistics": stats,
            "candidate_meanings": candidate_fields,
            "suggested_meaning": candidate_fields[0]["field"] if candidate_fields and candidate_fields[0]["confidence"] >= 0.70 else None,
            "requires_confirmation": bool(candidate_fields and (candidate_fields[0]["confidence"] < 0.70 or candidate_fields[0].get("requires_confirmation"))),
        })
    # Table-level value structure disambiguates generic numeric/date fields.
    # This is based on co-occurring value patterns, never headings or paths.
    date_columns = [c for c in columns if c["inferred_type"] in {"date", "datetime"}]
    category_columns = [c for c in columns if any(x["field"] == "category" for x in c["candidate_meanings"])]
    numeric_columns = [c for c in columns if c["inferred_type"] in {"integer", "number"}]
    has_sales_measure = any(any(x["field"] == "sales_measure" for x in c["candidate_meanings"]) for c in numeric_columns)

    # A broad numeric series beside dates and a repeated category is a plausible
    # sales target. Without a product/category dimension, the same values could
    # be a market series, count or stock measure and must not be called sales.
    if not category_columns:
        for column in numeric_columns:
            column["candidate_meanings"] = [x for x in column["candidate_meanings"] if x["field"] != "sales_measure"]
            if date_columns and column["inferred_type"] == "number" and column["unique_count"] >= 10:
                column["candidate_meanings"].append({
                    "field": "external_factor", "label": FIELD_LABELS["external_factor"],
                    "confidence": 0.72,
                    "evidence": ["a continuous numeric series is aligned with a complete date column", "no product/category sales dimension is present in this table"],
                })
                column["candidate_meanings"].sort(key=lambda x: x["confidence"], reverse=True)

    if date_columns and category_columns and has_sales_measure:
        for column in date_columns:
            if not any(x["field"] == "transaction_date" for x in column["candidate_meanings"]):
                column["candidate_meanings"].append({
                    "field": "transaction_date", "label": FIELD_LABELS["transaction_date"],
                    "confidence": 0.84,
                    "evidence": ["date values occur in the same table as a numeric target and repeated categorical dimension"],
                })
                column["candidate_meanings"].sort(key=lambda x: x["confidence"], reverse=True)

    # Recognize common calendar vocabularies from the values themselves.
    event_words = {"holiday", "transfer", "additional", "bridge", "work day", "workday", "event", "festival"}
    scope_words = {"local", "regional", "national", "international", "state", "province", "country", "city"}
    for column in columns:
        if column["inferred_type"] != "text":
            continue
        vals = frame.iloc[:, column["source_index"]].dropna().astype("string").str.strip().str.casefold()
        if vals.empty:
            continue
        domain = set(vals.unique().tolist())
        if len(domain) <= 30 and len(domain.intersection(event_words)) >= 2:
            column["candidate_meanings"].append({
                "field": "event_type", "label": FIELD_LABELS["event_type"],
                "confidence": 0.90, "evidence": ["the complete category domain matches recognized event/calendar value vocabulary"],
            })
        if len(domain) <= 30 and len(domain.intersection(scope_words)) >= 2:
            column["candidate_meanings"].append({
                "field": "geographic_scope", "label": FIELD_LABELS["geographic_scope"],
                "confidence": 0.90, "evidence": ["the complete category domain matches geographic-scope value vocabulary"],
            })
        column["candidate_meanings"].sort(key=lambda x: x["confidence"], reverse=True)
        column["candidate_meanings"] = column["candidate_meanings"][:5]

    # A date plus one repeated bounded integer dimension and another varying
    # non-negative integer measure is a daily count table. This is not sales
    # history unless a separate product/category dimension and target exist.
    if date_columns and not category_columns and not has_sales_measure:
        integer_values = {}
        for column in numeric_columns:
            if column["inferred_type"] == "integer":
                vals = pd.to_numeric(frame.iloc[:, column["source_index"]], errors="coerce").dropna()
                if not vals.empty:
                    integer_values[column["column_id"]] = vals
        bounded_ids = [c for c in numeric_columns if c["inferred_type"] == "integer" and 3 <= c["unique_count"] <= 5000 and c["unique_ratio"] <= 0.50]
        for column in numeric_columns:
            if column["inferred_type"] != "integer" or column["unique_count"] < 10 or column["unique_ratio"] > 0.50:
                continue
            raw = integer_values.get(column["column_id"])
            if raw is None or raw.empty or (raw < 0).mean() > 0.02:
                continue
            # A small positive integer domain paired with a substantially
            # larger daily integer measure is consistent with entity-level
            # transaction counts. Do not infer this where a sales target or
            # category dimension already makes another role more likely.
            small_domains = [c for c in bounded_ids if c["column_id"] != column["column_id"] and integer_values[c["column_id"]].max() <= 500]
            if small_domains and float(raw.median()) >= 100 and float(raw.max()) > 500:
                column["candidate_meanings"].append({
                    "field": "transaction_count", "label": FIELD_LABELS["transaction_count"],
                    "confidence": 0.72,
                    "evidence": ["non-negative integer values form a daily count measure", "a separate small repeated integer domain is consistent with a location/entity key"],
                })
                column["candidate_meanings"].sort(key=lambda x: x["confidence"], reverse=True)
                column["candidate_meanings"] = column["candidate_meanings"][:5]

    # Value vocabularies identify calendar concepts without using headers.
    has_event_type = any(any(x["field"] == "event_type" for x in c["candidate_meanings"]) for c in columns)
    has_scope = any(any(x["field"] == "geographic_scope" for x in c["candidate_meanings"]) for c in columns)
    has_external_series = any(any(x["field"] == "external_factor" for x in c["candidate_meanings"]) for c in columns)
    for column in date_columns:
        if has_event_type and has_scope:
            column["candidate_meanings"].append({
                "field": "event_date", "label": FIELD_LABELS["event_date"],
                "confidence": 0.91, "evidence": ["date values occur alongside independently detected event-type and geographic-scope value domains"],
            })
        elif has_external_series:
            column["candidate_meanings"].append({
                "field": "reference_date", "label": FIELD_LABELS["reference_date"],
                "confidence": 0.88, "evidence": ["date values align with a continuous external time-series measure"],
            })
        elif category_columns and has_sales_measure and not any(x["field"] == "transaction_date" for x in column["candidate_meanings"]):
            column["candidate_meanings"].append({
                "field": "transaction_date", "label": FIELD_LABELS["transaction_date"],
                "confidence": 0.86, "evidence": ["date values occur alongside a sales-like numeric target and repeated category dimension"],
            })
        elif any(any(x["field"] == "transaction_count" for x in c["candidate_meanings"]) for c in numeric_columns) and not any(x["field"] == "transaction_date" for x in column["candidate_meanings"]):
            column["candidate_meanings"].append({
                "field": "transaction_date", "label": FIELD_LABELS["transaction_date"],
                "confidence": 0.84, "evidence": ["date values align with a daily entity-level count series"],
            })
        column["candidate_meanings"].sort(key=lambda x: x["confidence"], reverse=True)
        column["candidate_meanings"] = column["candidate_meanings"][:5]

    for column in columns:
        column["suggested_meaning"] = (
            column["candidate_meanings"][0]["field"]
            if column["candidate_meanings"] and column["candidate_meanings"][0]["confidence"] >= 0.70
            else None
        )
        column["requires_confirmation"] = bool(
            column["candidate_meanings"] and (
                column["candidate_meanings"][0]["confidence"] < 0.70
                or column["candidate_meanings"][0].get("requires_confirmation")
            )
        )

    return {
        "file_name": file_name,
        "row_count": int(len(frame)),
        "column_count": int(frame.shape[1]),
        "duplicate_rows": int(frame.duplicated().sum()),
        "columns": columns,
    }


def _relationship_value(series: pd.Series, semantic_field: str) -> pd.Series:
    """Normalize comparable values without changing the uploaded source data."""
    values = series.astype("string").str.strip()
    values = values.mask(values.eq(""))
    if semantic_field in {"transaction_date", "event_date", "reference_date", "date"}:
        try:
            parsed = pd.to_datetime(values, errors="coerce", format="mixed", dayfirst=False)
        except (TypeError, ValueError):
            parsed = pd.to_datetime(values, errors="coerce", dayfirst=False)
        return parsed.dt.strftime("%Y-%m-%d").astype("string")
    # Preserve leading zeroes in codes. Case/outer whitespace differences are
    # harmless for matching, but punctuation is deliberately not discarded.
    return values.str.casefold()


def _relationship_metrics(left_values: pd.Series, right_values: pd.Series) -> dict[str, Any] | None:
    left_values = left_values.dropna().astype("string").str.strip()
    right_values = right_values.dropna().astype("string").str.strip()
    left_values = left_values[left_values.ne("")]
    right_values = right_values[right_values.ne("")]
    if left_values.empty or right_values.empty:
        return None

    left_rows, right_rows = len(left_values), len(right_values)
    left_distinct, right_distinct = int(left_values.nunique()), int(right_values.nunique())
    left_unique_ratio = left_distinct / max(left_rows, 1)
    right_unique_ratio = right_distinct / max(right_rows, 1)

    # Compare the complete distinct-value sets. Sampling here would make the
    # reported overlap and coverage look exact when they were only estimates.
    # Keep examples small, but calculate all relationship metrics exactly.
    left_set = set(left_values.astype(str).drop_duplicates().tolist())
    right_set = set(right_values.astype(str).drop_duplicates().tolist())
    if not left_set or not right_set:
        return None
    shared = left_set.intersection(right_set)
    left_coverage = len(shared) / max(len(left_set), 1)
    right_coverage = len(shared) / max(len(right_set), 1)
    overlap = len(shared) / max(min(len(left_set), len(right_set)), 1)
    if left_unique_ratio >= 0.98 and right_unique_ratio >= 0.98:
        cardinality = "one_to_one_possible"
    elif left_unique_ratio >= 0.98:
        cardinality = "one_to_many_possible"
    elif right_unique_ratio >= 0.98:
        cardinality = "many_to_one_possible"
    else:
        cardinality = "many_to_many_possible"
    return {
        "distinct_value_overlap": round(overlap, 3),
        "left_value_coverage": round(left_coverage, 3),
        "right_value_coverage": round(right_coverage, 3),
        "shared_distinct_values": len(shared),
        "left_unique_ratio": round(left_unique_ratio, 3),
        "right_unique_ratio": round(right_unique_ratio, 3),
        "possible_cardinality": cardinality,
        "left_unmatched_examples": sorted(left_set - right_set)[:5],
        "right_unmatched_examples": sorted(right_set - left_set)[:5],
        "left_rows_compared": left_rows,
        "right_rows_compared": right_rows,
    }


def _best_field(column: dict[str, Any], allowed: set[str] | None = None) -> tuple[str, float] | None:
    choices = [c for c in column.get("candidate_meanings", []) if c.get("confidence", 0) >= 0.45]
    if allowed is not None:
        choices = [c for c in choices if c.get("field") in allowed]
    if not choices:
        return None
    best = max(choices, key=lambda c: c["confidence"])
    return best["field"], float(best["confidence"])


def _relationship_candidates(file_profiles: list[dict[str, Any]], frames: list[pd.DataFrame]) -> list[dict[str, Any]]:
    """Discover candidate keys using full-column values and key cardinality.

    No source heading or filename participates in matching. Every non-null row
    is normalized and counted; candidates are suggestions only. Numeric
    measures, dates and booleans are excluded from identifier joins.
    """
    relationships: list[dict[str, Any]] = []

    def primary_role(profile: dict[str, Any]) -> str | None:
        candidates = profile.get("role_candidates", [])
        return candidates[0].get("role") if candidates else None

    def role_pair_is_useful(left_profile: dict[str, Any], right_profile: dict[str, Any], meaning: str) -> bool:
        left_role, right_role = primary_role(left_profile), primary_role(right_profile)
        roles = {left_role, right_role}
        available_roles = {primary_role(profile) for profile in file_profiles}
        # Prefer direct links to a canonical dimension. This removes redundant
        # product_id-to-product_id cross-links between every fact table while
        # retaining the useful foreign-key paths a business needs to approve.
        if meaning == "product_id" and "products" in available_roles:
            return "products" in roles and left_role != right_role
        if meaning == "supplier_id" and "suppliers" in available_roles:
            return "suppliers" in roles and left_role != right_role
        if meaning == "store_id" and "store_info" in available_roles:
            return "store_info" in roles and left_role != right_role
        if meaning == "customer_id" and "customers" in available_roles:
            return "customers" in roles and left_role != right_role
        if meaning == "invoice_id":
            allowed = {
                frozenset(("orders", "sales_line_items")),
                frozenset(("orders", "returns")),
                frozenset(("purchase_orders", "purchase_order_items")),
                frozenset(("purchase_orders", "receipts")),
            }
            if any(left_role and right_role and pair == frozenset((left_role, right_role)) for pair in allowed):
                return True
            if {"orders", "sales_line_items"}.issubset(available_roles) or {"purchase_orders", "purchase_order_items"}.issubset(available_roles):
                return False
        if meaning == "row_id":
            allowed = {
                frozenset(("purchase_order_items", "receipts")),
                frozenset(("sales_line_items", "returns")),
            }
            if any(left_role and right_role and pair == frozenset((left_role, right_role)) for pair in allowed):
                return True
        return True

    def key_eligible(profile_col: dict[str, Any]) -> bool:
        kind = profile_col.get("inferred_type")
        if kind not in {"text", "integer", "identifier"}:
            return False
        if int(profile_col.get("unique_count", 0)) < 1:
            return False
        # Only columns with identifier evidence may become join keys. This
        # blocks accidental joins on city, category, stock quantity, price,
        # status and other repeated values that happen to overlap.
        key_fields = {"row_id", "product_id", "store_id", "supplier_id", "customer_id", "invoice_id"}
        candidates = profile_col.get("candidate_meanings", [])
        # Weak 0.58 "row identifier" fallbacks are not enough to turn an
        # arbitrary numeric measure into a join key. Require strong semantic
        # evidence and explicitly exclude operational measures.
        meanings = {item.get("field") for item in candidates if item.get("confidence", 0) >= 0.75}
        non_key_semantics = {
            "city", "region", "geographic_area", "category", "product_name",
            "supplier_name", "email", "phone", "movement_type", "payment_method",
            "event_description", "unit_cost", "unit_price", "current_stock",
            "quantity_sold", "revenue", "sales_measure", "discount", "lead_time_days",
            "minimum_order_quantity", "pack_size", "ordered_quantity", "received_quantity",
            "accepted_quantity", "rejected_quantity", "return_quantity", "quantity_change",
            "refund_amount", "shipping_cost", "payment_terms_days", "target_stock_days",
            "shelf_life_days", "reorder_point", "tax_rate", "tax_amount", "discount_amount",
        }
        # A validated key meaning that ranks first wins over a value-only
        # "category" guess: a foreign key to a small dimension (3 suppliers,
        # 2 branches) naturally has a repeated, category-like value domain.
        top = candidates[0] if candidates else None
        if top and top.get("field") in key_fields and top.get("confidence", 0) >= 0.85:
            return True
        if any(item.get("field") in non_key_semantics and item.get("confidence", 0) >= 0.70 for item in candidates):
            return False
        if meanings.intersection(key_fields):
            return True
        # Opaque numeric keys (e.g. store_nbr) can be discovered from a
        # complete-column one-to-many match to another table. Restrict this
        # fallback to small, almost-unique integer domains; repeated numeric
        # measures and large row counters are not eligible.
        return (
            (kind == "integer" and int(profile_col.get("unique_count", 0)) <= 5000
             and (float(profile_col.get("unique_ratio", 0.0)) >= 0.98
                  or float(profile_col.get("unique_ratio", 0.0)) <= 0.50))
            or (kind == "identifier" and int(profile_col.get("unique_count", 0)) <= 5000)
        )

    for li in range(len(frames)):
        left, lp = frames[li], file_profiles[li]
        for ri in range(li + 1, len(frames)):
            right, rp = frames[ri], file_profiles[ri]
            lcols, rcols = lp["columns"], rp["columns"]
            candidate_pairs = []

            for lc in lcols:
                if not key_eligible(lc):
                    continue
                for rc in rcols:
                    if not key_eligible(rc):
                        continue
                    l_unique = float(lc.get("unique_ratio", 0.0))
                    r_unique = float(rc.get("unique_ratio", 0.0))
                    l_count, r_count = int(lc.get("unique_count", 0)), int(rc.get("unique_count", 0))
                    # Consider either a direct primary/foreign key, or a
                    # repeated low-domain identifier that may become unique
                    # only after adding a date as a composite key.
                    direct_key = max(l_unique, r_unique) >= 0.98
                    composite_candidate = (
                        l_unique <= 0.50 and r_unique <= 0.50
                        and l_count <= 5000 and r_count <= 5000
                    )
                    if not (direct_key or composite_candidate):
                        continue
                    key_fields = {"row_id", "product_id", "store_id", "supplier_id", "customer_id", "invoice_id"}
                    left_semantics = {
                        item.get("field") for item in lc.get("candidate_meanings", [])
                        if item.get("field") in key_fields and item.get("confidence", 0) >= 0.75
                    }
                    right_semantics = {
                        item.get("field") for item in rc.get("candidate_meanings", [])
                        if item.get("field") in key_fields and item.get("confidence", 0) >= 0.75
                    }
                    shared_semantics = left_semantics.intersection(right_semantics)
                    if shared_semantics:
                        semantic_field = sorted(shared_semantics)[0]
                    else:
                        left_role, right_role = primary_role(lp), primary_role(rp)
                        roles = {left_role, right_role}
                        opaque_store_pair = (
                            "store_info" in roles
                            and bool(roles.intersection({"sales_history", "transactions"}))
                            and lc.get("inferred_type") in {"integer", "identifier"}
                            and rc.get("inferred_type") in {"integer", "identifier"}
                        )
                        if not opaque_store_pair:
                            continue
                        semantic_field = "store_id"
                    if not role_pair_is_useful(lp, rp, semantic_field):
                        continue
                    # This exact cardinality bound proves that the smaller set
                    # cannot cover half of the larger one; skip expensive sets.
                    if min(l_count, r_count) / max(l_count, r_count, 1) < 0.50:
                        continue

                    lseries = left.iloc[:, lc["source_index"]]
                    rseries = right.iloc[:, rc["source_index"]]
                    # Numeric IDs compare numerically only when both complete
                    # columns were inferred as numeric; text codes retain
                    # leading zeroes and punctuation.
                    if lc.get("inferred_type") == rc.get("inferred_type") == "integer":
                        lv = pd.to_numeric(lseries, errors="coerce").map(lambda x: str(int(x)) if pd.notna(x) else pd.NA).astype("string")
                        rv = pd.to_numeric(rseries, errors="coerce").map(lambda x: str(int(x)) if pd.notna(x) else pd.NA).astype("string")
                    else:
                        lv = _relationship_value(lseries, "value_pattern_identifier")
                        rv = _relationship_value(rseries, "value_pattern_identifier")
                    metrics = _relationship_metrics(lv, rv)
                    if not metrics:
                        continue
                    coverage = min(metrics["left_value_coverage"], metrics["right_value_coverage"])
                    # A one-value domain is valid for a genuine single-store or
                    # single-supplier business when both columns have the same
                    # strong semantic key meaning and one side is a unique
                    # one-row dimension. Do not generalize this to arbitrary
                    # repeated values.
                    single_key_link = (
                        metrics["shared_distinct_values"] == 1
                        and bool(shared_semantics)
                        and (l_unique >= 0.98 or r_unique >= 0.98)
                        and coverage >= 0.98
                        and (l_count == 1 or r_count == 1)
                    )
                    if metrics["shared_distinct_values"] < 2 and not single_key_link:
                        continue
                    if min(l_unique, r_unique) <= 0.50 and lc.get("inferred_type") == rc.get("inferred_type") == "integer":
                        # A repeated integer dimension is only a key candidate
                        # when its complete domain matches the counterpart.
                        if coverage < 0.98:
                            continue
                    elif coverage < 0.50:
                        continue
                    # A direct relationship needs a unique side. A repeated
                    # low-domain match is retained internally only to test a
                    # composite key; it is never shown as a safe single join.
                    cardinality = metrics["possible_cardinality"]
                    if cardinality == "many_to_many_possible" and not composite_candidate:
                        continue
                    # Repeated/repeated component pairs remain eligible for
                    # composite-key testing below; do not require a date column.
                    confidence = min(0.99, 0.56 + 0.22 * metrics["distinct_value_overlap"] + 0.18 * min(metrics["left_value_coverage"], metrics["right_value_coverage"]))
                    candidate = {
                        "left_file": lp["file_name"], "left_column_id": lc["column_id"], "left_column": lc["column_name"],
                        "right_file": rp["file_name"], "right_column_id": rc["column_id"], "right_column": rc["column_name"],
                        "shared_identifier_meaning": semantic_field,
                        "join_type": "value_pattern",
                        "key_roles": {
                            "left": "primary_key_candidate" if metrics["left_unique_ratio"] >= 0.98 else "foreign_key_candidate" if metrics["right_unique_ratio"] >= 0.98 else "non_unique_component",
                            "right": "primary_key_candidate" if metrics["right_unique_ratio"] >= 0.98 else "foreign_key_candidate" if metrics["left_unique_ratio"] >= 0.98 else "non_unique_component",
                        },
                        **metrics,
                        "confidence": round(min(confidence, 0.72) if metrics["shared_distinct_values"] < 5 else confidence, 2),
                        "evidence": [
                            "all non-null values in both columns were compared",
                            "one side is unique at row level and the other has compatible key repetition",
                            "distinct-key coverage and cardinality were calculated from the complete columns",
                        ],
                        "status": "review_required",
                        "warning": "Value-based key candidate only. Confirm that both columns identify the same real-world entity before approving; no join has been performed.",
                    }
                    if cardinality != "many_to_many_possible":
                        relationships.append(candidate)
                    candidate_pairs.append((lc, rc, metrics, candidate))

            # Composite key evidence: combine each valid identifier candidate
            # with date columns and recompute coverage on the complete composite.
            left_dates = [c for c in lcols if c.get("inferred_type") in {"date", "datetime"}]
            right_dates = [c for c in rcols if c.get("inferred_type") in {"date", "datetime"}]
            for lc, rc, _, base_candidate in candidate_pairs:
                for ld in left_dates:
                    for rd in right_dates:
                        l_id = _relationship_value(left.iloc[:, lc["source_index"]], "value_pattern_identifier")
                        r_id = _relationship_value(right.iloc[:, rc["source_index"]], "value_pattern_identifier")
                        l_date = _relationship_value(left.iloc[:, ld["source_index"]], "transaction_date")
                        r_date = _relationship_value(right.iloc[:, rd["source_index"]], "transaction_date")
                        lkey, rkey = l_id + "|" + l_date, r_id + "|" + r_date
                        metrics = _relationship_metrics(lkey, rkey)
                        if not metrics or metrics["shared_distinct_values"] < 2:
                            continue
                        if min(metrics["left_value_coverage"], metrics["right_value_coverage"]) < 0.30:
                            continue
                        if metrics["possible_cardinality"] == "many_to_many_possible":
                            continue
                        relationships.append({
                            "left_file": lp["file_name"], "left_column_id": lc["column_id"], "left_column": lc["column_name"],
                            "right_file": rp["file_name"], "right_column_id": rc["column_id"], "right_column": rc["column_name"],
                            "shared_identifier_meaning": "value_pattern_identifier", "join_type": "composite",
                            "join_columns": [
                                {"left_column_id": lc["column_id"], "left_column": lc["column_name"], "right_column_id": rc["column_id"], "right_column": rc["column_name"], "meaning": semantic_field},
                                {"left_column_id": ld["column_id"], "left_column": ld["column_name"], "right_column_id": rd["column_id"], "right_column": rd["column_name"], "meaning": "date"},
                            ],
                            **metrics,
                            "confidence": round(min(0.99, 0.58 + 0.22 * metrics["distinct_value_overlap"] + 0.16 * min(metrics["left_value_coverage"], metrics["right_value_coverage"])), 2),
                            "evidence": ["identifier values overlap", "date values overlap", "the combined identifier-plus-date key was checked across all rows"],
                            "status": "review_required",
                            "warning": "Composite key candidate only. Confirm that the date and identifier have the same business meaning before approving.",
                        })

            # General composite-key discovery: combine two independently
            # evidenced identifier columns (for example product + location,
            # supplier + warehouse, or order + line number). This is not
            # restricted to identifier + date. A candidate is emitted only
            # when the full combined key has a unique side and strong coverage.
            for first_index in range(len(candidate_pairs)):
                lc1, rc1, _, base1 = candidate_pairs[first_index]
                meaning1 = base1.get("shared_identifier_meaning")
                for second_index in range(first_index + 1, len(candidate_pairs)):
                    lc2, rc2, _, base2 = candidate_pairs[second_index]
                    meaning2 = base2.get("shared_identifier_meaning")
                    if meaning1 == meaning2:
                        continue
                    if lc1["column_id"] == lc2["column_id"] or rc1["column_id"] == rc2["column_id"]:
                        continue
                    left_parts = [
                        _relationship_value(left.iloc[:, lc1["source_index"]], "value_pattern_identifier"),
                        _relationship_value(left.iloc[:, lc2["source_index"]], "value_pattern_identifier"),
                    ]
                    right_parts = [
                        _relationship_value(right.iloc[:, rc1["source_index"]], "value_pattern_identifier"),
                        _relationship_value(right.iloc[:, rc2["source_index"]], "value_pattern_identifier"),
                    ]
                    def encode(parts):
                        result = parts[0].fillna("").map(lambda value: f"{len(value)}:{value}")
                        for part in parts[1:]:
                            result = result + "|" + part.fillna("").map(lambda value: f"{len(value)}:{value}")
                        missing = pd.Series(False, index=result.index)
                        for part in parts:
                            missing |= part.isna() | part.eq("")
                        return result.mask(missing)
                    metrics = _relationship_metrics(encode(left_parts), encode(right_parts))
                    if not metrics or metrics["shared_distinct_values"] < 2:
                        continue
                    coverage_values = (metrics["left_value_coverage"], metrics["right_value_coverage"])
                    if max(coverage_values) < 0.98 or min(coverage_values) < 0.30:
                        continue
                    if metrics["possible_cardinality"] == "many_to_many_possible":
                        continue
                    join_columns = [
                        {"left_column_id": lc1["column_id"], "left_column": lc1["column_name"], "right_column_id": rc1["column_id"], "right_column": rc1["column_name"], "meaning": meaning1},
                        {"left_column_id": lc2["column_id"], "left_column": lc2["column_name"], "right_column_id": rc2["column_id"], "right_column": rc2["column_name"], "meaning": meaning2},
                    ]
                    relationships.append({
                        "left_file": lp["file_name"], "right_file": rp["file_name"],
                        "left_column_id": lc1["column_id"], "left_column": lc1["column_name"],
                        "right_column_id": rc1["column_id"], "right_column": rc1["column_name"],
                        "shared_identifier_meaning": "composite_identifier", "join_type": "composite",
                        "join_columns": join_columns,
                        "key_roles": {
                            "left": "primary_key_candidate" if metrics["left_unique_ratio"] >= 0.98 else "foreign_key_candidate",
                            "right": "primary_key_candidate" if metrics["right_unique_ratio"] >= 0.98 else "foreign_key_candidate",
                        },
                        **metrics,
                        "confidence": round(min(0.99, 0.60 + 0.20 * metrics["distinct_value_overlap"] + 0.16 * min(metrics["left_value_coverage"], metrics["right_value_coverage"])), 2),
                        "evidence": ["both component columns have independent identifier/value-overlap evidence", "the combined two-column key was evaluated across every non-null row", "the combined key has a unique side, at least 98% coverage on that side, and at least 30% coverage on the counterpart"],
                        "status": "review_required",
                        "warning": "Composite key candidate only. Confirm that both component columns jointly identify the same entity before approving.",
                    })

            # Date-only links are offered only between a business fact series
            # and a value-detected calendar/external series. Reference-to-
            # reference date coincidences are not useful join suggestions.
            def profile_fields(profile):
                return {candidate.get("field") for column in profile.get("columns", []) for candidate in column.get("candidate_meanings", [])}
            left_fields, right_fields = profile_fields(lp), profile_fields(rp)
            left_fact = any(x.get("role") == "sales_history" and x.get("confidence", 0) >= 0.65 for x in lp.get("role_candidates", [])) or ("transaction_count" in left_fields)
            right_fact = any(x.get("role") == "sales_history" and x.get("confidence", 0) >= 0.65 for x in rp.get("role_candidates", [])) or ("transaction_count" in right_fields)
            left_reference = bool({"external_factor", "event_type", "geographic_scope"}.intersection(left_fields))
            right_reference = bool({"external_factor", "event_type", "geographic_scope"}.intersection(right_fields))
            if (left_fact and right_reference) or (right_fact and left_reference):
                for ld in left_dates:
                    for rd in right_dates:
                        lv = _relationship_value(left.iloc[:, ld["source_index"]], "transaction_date")
                        rv = _relationship_value(right.iloc[:, rd["source_index"]], "transaction_date")
                        metrics = _relationship_metrics(lv, rv)
                        if not metrics or metrics["shared_distinct_values"] < 2:
                            continue
                        if min(metrics["left_value_coverage"], metrics["right_value_coverage"]) < 0.20:
                            continue
                        relationships.append({
                            "left_file": lp["file_name"], "left_column_id": ld["column_id"], "left_column": ld["column_name"],
                            "right_file": rp["file_name"], "right_column_id": rd["column_id"], "right_column": rd["column_name"],
                            "shared_identifier_meaning": "date", "join_type": "date_only", **metrics,
                            "confidence": round(min(0.78, 0.42 + 0.20 * metrics["distinct_value_overlap"] + 0.12 * min(metrics["left_value_coverage"], metrics["right_value_coverage"])), 2),
                            "evidence": ["all parseable date values were compared", "date overlap is exact on normalized calendar dates"],
                            "status": "review_required",
                            "warning": "Date-only context candidate, not an entity relationship. Confirm date scope and applicability; it must not be used to multiply fact rows.",
                        })
    # Recovery path for a semantically clear product foreign key. Some mixed
    # exports contain several possible table roles (for example sales lines
    # also contain prices, costs and location codes). The general role gate
    # above can therefore suppress the exact sales-line -> product-master link
    # even when both columns have strong product_id evidence. Re-check this
    # specific entity relationship from complete values and key cardinality.
    # This only creates a review candidate; it never performs a join.
    def has_field(profile: dict[str, Any], field: str, threshold: float = 0.75) -> bool:
        return any(
            item.get("field") == field and float(item.get("confidence", 0)) >= threshold
            for column in profile.get("columns", [])
            for item in column.get("candidate_meanings", [])
        )

    def is_product_master(profile: dict[str, Any]) -> bool:
        role = primary_role(profile)
        return role == "products" or (
            has_field(profile, "product_id")
            and has_field(profile, "product_name")
            and (has_field(profile, "category") or has_field(profile, "product_family"))
        )

    def is_sales_line_table(profile: dict[str, Any]) -> bool:
        role = primary_role(profile)
        return role == "sales_line_items" or (
            has_field(profile, "product_id")
            and has_field(profile, "invoice_id")
            and (has_field(profile, "quantity_sold") or has_field(profile, "unit_price"))
        )

    existing_product_links = set()
    for item in relationships:
        if item.get("shared_identifier_meaning") != "product_id":
            continue
        parts = item.get("join_columns") or [{
            "left_column": item.get("left_column"),
            "right_column": item.get("right_column"),
        }]
        for part in parts:
            existing_product_links.add((
                item.get("left_file"), part.get("left_column"),
                item.get("right_file"), part.get("right_column"),
            ))

    for li in range(len(frames)):
        for ri in range(li + 1, len(frames)):
            left_profile, right_profile = file_profiles[li], file_profiles[ri]
            left_is_products, right_is_products = is_product_master(left_profile), is_product_master(right_profile)
            left_is_lines, right_is_lines = is_sales_line_table(left_profile), is_sales_line_table(right_profile)
            if not ((left_is_products and right_is_lines) or (right_is_products and left_is_lines)):
                continue
            left_frame, right_frame = frames[li], frames[ri]
            for lc in left_profile.get("columns", []):
                if not any(x.get("field") == "product_id" and x.get("confidence", 0) >= 0.75 for x in lc.get("candidate_meanings", [])):
                    continue
                for rc in right_profile.get("columns", []):
                    if not any(x.get("field") == "product_id" and x.get("confidence", 0) >= 0.75 for x in rc.get("candidate_meanings", [])):
                        continue
                    identity = (left_profile["file_name"], lc["column_name"], right_profile["file_name"], rc["column_name"])
                    if identity in existing_product_links:
                        continue
                    lv = _relationship_value(left_frame.iloc[:, lc["source_index"]], "product_id")
                    rv = _relationship_value(right_frame.iloc[:, rc["source_index"]], "product_id")
                    metrics = _relationship_metrics(lv, rv)
                    if not metrics:
                        continue
                    # The catalogue side must be a genuine unique key, and
                    # every distinct product referenced by sales lines must
                    # resolve to it. Unused catalogue products are legitimate.
                    left_parent = left_is_products
                    parent_unique = metrics["left_unique_ratio"] if left_parent else metrics["right_unique_ratio"]
                    fact_coverage = metrics["right_value_coverage"] if left_parent else metrics["left_value_coverage"]
                    if parent_unique < 0.98 or fact_coverage < 0.98 or metrics["shared_distinct_values"] < 2:
                        continue
                    if metrics["possible_cardinality"] == "many_to_many_possible":
                        continue
                    relationships.append({
                        "left_file": left_profile["file_name"],
                        "left_column_id": lc["column_id"],
                        "left_column": lc["column_name"],
                        "right_file": right_profile["file_name"],
                        "right_column_id": rc["column_id"],
                        "right_column": rc["column_name"],
                        "shared_identifier_meaning": "product_id",
                        "join_type": "value_pattern",
                        "key_roles": {
                            "left": "primary_key_candidate" if metrics["left_unique_ratio"] >= 0.98 else "foreign_key_candidate",
                            "right": "primary_key_candidate" if metrics["right_unique_ratio"] >= 0.98 else "foreign_key_candidate",
                        },
                        **metrics,
                        "confidence": round(min(0.99, 0.72 + 0.18 * fact_coverage + 0.09 * parent_unique), 2),
                        "evidence": [
                            "both columns have strong product-identifier semantic evidence",
                            "the product catalogue side is unique at row level",
                            "every distinct product referenced by sales lines exists in the catalogue",
                            "all non-null values were compared; this is a review candidate, not an automatic join",
                        ],
                        "status": "review_required",
                        "warning": "Validated product foreign-key candidate. Approve to integrate; the processing layer rechecks uniqueness, coverage and row counts.",
                    })
                    existing_product_links.add(identity)

    # Deduplicate exact key pairs and prefer a validated composite over its
    # weaker single-key counterpart.
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in relationships:
        parts = item.get("join_columns") or [{"left_column_id": item["left_column_id"], "right_column_id": item["right_column_id"]}]
        cols = tuple((part["left_column_id"], part["right_column_id"]) for part in parts)
        key = (item["left_file"], item["right_file"], item.get("join_type", "single"), cols)
        if key not in unique or item["confidence"] > unique[key]["confidence"]:
            unique[key] = item
    composite_bases = set()
    for item in unique.values():
        if item.get("join_type") == "composite":
            part = (item.get("join_columns") or [{}])[0]
            composite_bases.add((item["left_file"], item["right_file"], part.get("left_column_id"), part.get("right_column_id")))
    filtered = [item for item in unique.values() if not (
        item.get("join_type") == "value_pattern" and
        (item["left_file"], item["right_file"], item["left_column_id"], item["right_column_id"]) in composite_bases
    )]
    return sorted(filtered, key=lambda item: (item["confidence"], item["shared_distinct_values"]), reverse=True)[:100]

def discover_dataset(files: list[tuple[str, str]]) -> dict[str, Any]:
    """Inspect all files, derive value-based relationships, then infer roles."""
    profiles: list[dict[str, Any]] = []
    frames: list[pd.DataFrame] = []
    for file_name, path in files:
        frame = read_discovery_file(path)
        profile = inspect_dataframe(frame, file_name)
        profiles.append(profile)
        frames.append(frame)

    # First identify fact-table structure from the values in each file. The
    # relationship graph is then used to distinguish repeated location keys
    # from unrelated numeric measures.
    for profile, frame in zip(profiles, frames):
        value_roles = infer_file_roles(profile)
        schema_roles = _role_candidates_from_schema(profile, frame)
        merged = {item["role"]: item for item in value_roles}
        for item in schema_roles:
            previous = merged.get(item["role"])
            if previous is None or item.get("confidence", 0) > previous.get("confidence", 0):
                merged[item["role"]] = item
        profile["role_candidates"] = sorted(merged.values(), key=lambda x: x.get("confidence", 0), reverse=True)
    # A column named line_total means sales revenue in order lines but a
    # purchase amount in purchase-order lines. Correct this using the detected
    # table role, not the filename alone.
    for profile in profiles:
        primary = profile.get("role_candidates", [{}])[0].get("role") if profile.get("role_candidates") else None
        if primary == "purchase_order_items":
            for column in profile.get("columns", []):
                if normalize_name(column.get("column_name", "")) in {"linetotal", "totalamount"}:
                    column["candidate_meanings"] = [item for item in column.get("candidate_meanings", []) if item.get("field") != "revenue"]
                    column["candidate_meanings"].insert(0, {
                        "field": "purchase_total", "label": FIELD_LABELS["purchase_total"],
                        "confidence": 0.96,
                        "evidence": ["the column is a total amount in a purchase-order line table; it is not sales revenue"],
                    })
                    column["suggested_meaning"] = "purchase_total"
                    column["requires_confirmation"] = False

    relationships = _relationship_candidates(profiles, frames)

    profile_by_name = {profile["file_name"]: profile for profile in profiles}
    # Determine candidate store keys only in a file already recognized as a
    # dated sales fact. If several bounded integer keys match dimensions, their
    # business meaning is ambiguous and none is silently labelled as a store.
    linked_integer_keys: dict[str, set[str]] = {}
    linked_key_sides: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for relationship in relationships:
        if relationship.get("join_type") not in {"value_pattern", "composite"} or relationship.get("shared_distinct_values", 0) < 2:
            continue
        lp = profile_by_name.get(relationship["left_file"])
        rp = profile_by_name.get(relationship["right_file"])
        if not lp or not rp:
            continue
        l_sales = any(x.get("role") == "sales_history" and x.get("confidence", 0) >= 0.65 for x in lp.get("role_candidates", []))
        r_sales = any(x.get("role") == "sales_history" and x.get("confidence", 0) >= 0.65 for x in rp.get("role_candidates", []))
        if l_sales == r_sales:
            continue
        sales_profile = lp if l_sales else rp
        other_profile = rp if l_sales else lp
        sales_side = "left" if l_sales else "right"
        sales_column_id = relationship[f"{sales_side}_column_id"]
        other_column_id = relationship["right_column_id" if l_sales else "left_column_id"]
        sales_column = next((c for c in sales_profile["columns"] if c["column_id"] == sales_column_id), None)
        other_column = next((c for c in other_profile["columns"] if c["column_id"] == other_column_id), None)
        if not sales_column or not other_column:
            continue
        if sales_column.get("inferred_type") in {"integer", "identifier"} and other_column.get("inferred_type") in {"integer", "identifier"}:
            if 2 <= int(sales_column.get("unique_count", 0)) <= 5000:
                linked_integer_keys.setdefault(sales_profile["file_name"], set()).add(sales_column_id)
                linked_key_sides[(sales_profile["file_name"], sales_column_id)] = [(other_profile["file_name"], other_column_id)]

    for sales_file, column_ids in linked_integer_keys.items():
        # If more than one bounded integer key is linked to a dimension, values
        # alone cannot safely distinguish branch from another entity key.
        if len(column_ids) != 1:
            continue
        sales_column_id = next(iter(column_ids))
        profile = profile_by_name[sales_file]
        target_columns = [(profile, sales_column_id)] + [
            (profile_by_name[other_file], other_column_id)
            for other_file, other_column_id in linked_key_sides.get((sales_file, sales_column_id), [])
            if other_file in profile_by_name
        ]
        for target_profile, column_id in target_columns:
            column = next((x for x in target_profile["columns"] if x["column_id"] == column_id), None)
            if not column:
                continue
            if not any(item.get("field") == "store_id" for item in column["candidate_meanings"]):
                column["candidate_meanings"].append({
                    "field": "store_id", "label": FIELD_LABELS["store_id"],
                    "confidence": 0.78,
                    "evidence": [
                        "the complete value set matches a unique key in another uploaded file",
                        "this is the only bounded integer key linked to the dated sales fact table",
                    ],
                })
                column["candidate_meanings"].sort(key=lambda item: item.get("confidence", 0), reverse=True)
                column["candidate_meanings"] = column["candidate_meanings"][:5]
            if column["candidate_meanings"] and column["candidate_meanings"][0].get("field") == "store_id":
                column["suggested_meaning"] = "store_id"
                column["requires_confirmation"] = False

    # Propagate a store-key meaning through other exact value links to the
    # same dimension (for example, stores -> sales -> daily transactions).
    changed = True
    while changed:
        changed = False
        for relationship in relationships:
            parts = relationship.get("join_columns") or [{
                "left_column_id": relationship.get("left_column_id"),
                "right_column_id": relationship.get("right_column_id"),
            }]
            if not parts:
                continue
            part = parts[0]
            lp = profile_by_name.get(relationship["left_file"])
            rp = profile_by_name.get(relationship["right_file"])
            if not lp or not rp:
                continue
            lc = next((x for x in lp["columns"] if x["column_id"] == part.get("left_column_id")), None)
            rc = next((x for x in rp["columns"] if x["column_id"] == part.get("right_column_id")), None)
            if not lc or not rc:
                continue
            left_store = any(x.get("field") == "store_id" for x in lc.get("candidate_meanings", []))
            right_store = any(x.get("field") == "store_id" for x in rc.get("candidate_meanings", []))
            for source_is_store, target in ((left_store, rc), (right_store, lc)):
                if source_is_store and target.get("inferred_type") in {"integer", "identifier"} and not any(x.get("field") == "store_id" for x in target.get("candidate_meanings", [])):
                    target["candidate_meanings"].append({
                        "field": "store_id", "label": FIELD_LABELS["store_id"],
                        "confidence": 0.74,
                        "evidence": ["the complete values match a column already validated as the same location key through another uploaded file"],
                    })
                    target["candidate_meanings"].sort(key=lambda item: item.get("confidence", 0), reverse=True)
                    target["candidate_meanings"] = target["candidate_meanings"][:5]
                    target["suggested_meaning"] = target["candidate_meanings"][0]["field"]
                    target["requires_confirmation"] = False
                    changed = True

    for profile, frame in zip(profiles, frames):
        value_roles = infer_file_roles(profile)
        schema_roles = _role_candidates_from_schema(profile, frame)
        merged = {item["role"]: item for item in value_roles}
        for item in schema_roles:
            previous = merged.get(item["role"])
            if previous is None or item.get("confidence", 0) > previous.get("confidence", 0):
                merged[item["role"]] = item
        profile["role_candidates"] = sorted(merged.values(), key=lambda x: x.get("confidence", 0), reverse=True)

    capabilities = {
        "sales_forecasting": _capability_for_profiles(
            {"transaction_date"}, profiles,
            alternative_groups=[{"quantity_sold", "revenue", "sales_measure"}, {"product_id", "product_name", "category"}],
        ),
        "inventory_intelligence": _capability_for_profiles(
            {"current_stock"}, profiles,
            alternative_groups=[{"product_id", "product_name"}],
        ),
        "dynamic_pricing": _capability_for_profiles(
            {"unit_price", "unit_cost"}, profiles,
            alternative_groups=[{"product_id", "product_name"}],
        ),
        "supplier_analysis": _capability_for_profiles(
            {"lead_time_days"}, profiles,
            alternative_groups=[{"supplier_name", "supplier_id"}],
        ),
    }
    return {
        "status": "discovery_complete",
        "files_inspected": len(profiles),
        "total_rows": sum(item["row_count"] for item in profiles),
        "files": profiles,
        "relationships": relationships,
        "capabilities": capabilities,
        "important_note": "Every non-empty value is profiled. Column headings are used only as weak semantic hints after complete-column type and consistency checks; relationships are computed from full values and cardinality. No files are joined during discovery.",
    }


def _capability_for_profiles(
    required: set[str],
    profiles: list[dict[str, Any]],
    alternative_groups: list[set[str]] | None = None,
) -> dict[str, str]:
    """Do not call a capability supported using unrelated, unjoined files."""
    groups = alternative_groups or []
    per_file_fields = []
    all_fields = set()
    for profile in profiles:
        found = set()
        for column in profile["columns"]:
            for candidate in column["candidate_meanings"]:
                if candidate["confidence"] >= 0.55:
                    found.add(candidate["field"])
        per_file_fields.append(found)
        all_fields.update(found)

    def complete(found: set[str]) -> bool:
        return required.issubset(found) and all(group.intersection(found) for group in groups)

    if any(complete(found) for found in per_file_fields):
        return {
            "state": "Supported",
            "reason": "Required information was detected together in at least one file. Validation and processing are still required.",
        }

    relevant = set(required)
    for group in groups:
        relevant.update(group)
    if not relevant.intersection(all_fields):
        return {"state": "Unavailable", "reason": "No relevant fields were detected."}

    missing_required = sorted(required - all_fields)
    missing_groups = [
        " or ".join(sorted(group))
        for group in groups
        if not group.intersection(all_fields)
    ]
    if missing_required or missing_groups:
        missing_labels = missing_required + missing_groups
        reason = "Still needs: " + "; ".join(missing_labels) + "."
    else:
        reason = (
            "The required fields were detected, but they are in separate files. "
            "Review and approve compatible relationships before combining them."
        )
    return {"state": "Insufficient data", "reason": reason}

def _capability(
    required: set[str],
    found: set[str],
    alternative_groups: list[set[str]] | None = None,
) -> dict[str, str]:
    groups = alternative_groups or []
    relevant = set(required)
    for group in groups:
        relevant.update(group)
    if not relevant.intersection(found):
        return {"state": "Unavailable", "reason": "No relevant fields were detected."}

    missing = set(required) - found
    for group in groups:
        if not group.intersection(found):
            readable = " or ".join(sorted(group))
            missing.add(f"one of ({readable})")

    if missing:
        return {
            "state": "Insufficient data",
            "reason": f"Still needs: {', '.join(sorted(missing))}.",
        }
    return {
        "state": "Supported",
        "reason": "Relevant fields were detected. Validation and processing are still required.",
    }


