"""OptiStock's evidence-based, business-scoped data discovery engine.

This module inspects uploaded tabular files without modifying them, guesses
column meanings from both headings and values, and proposes (never executes)
relationships between files. It deliberately does not train models, merge
files, or mark a capability Ready. Those actions require explicit validation
and a later processing step.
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

# These are semantic concepts, not mandatory source column names. A candidate
# still needs value evidence before it receives a strong confidence score.
FIELD_RULES: dict[str, dict[str, Any]] = {
    "transaction_date": {
        "label": "Transaction / sales date",
        "aliases": {"date", "saledate", "salesdate", "transactiondate", "orderdate", "invoicedate", "timestamp", "datetime", "billdate"},
        "tokens": {"date", "time", "timestamp"},
        "types": {"date", "datetime"},
    },
    "product_id": {
        "label": "Product identifier",
        "aliases": {"productid", "itemid", "skuid", "sku", "stockcode", "itemcode", "barcode", "ean", "upc", "articleid", "articlecode", "itemcode", "productcode"},
        "tokens": {"product", "item", "sku", "stock", "barcode", "article", "code"},
        "types": {"text", "integer", "identifier"},
    },
    "product_name": {
        "label": "Product / item name",
        "aliases": {"product", "productname", "item", "itemname", "productdescription", "itemdescription", "article", "name"},
        "tokens": {"product", "item", "article"},
        "types": {"text"},
    },
    "category": {
        "label": "Product category",
        "aliases": {"category", "productcategory", "productline", "family", "department", "group", "subcategory"},
        "tokens": {"category", "family", "department", "group", "line"},
        "types": {"text"},
    },
    "quantity_sold": {
        "label": "Quantity / units sold",
        "aliases": {"quantity", "qty", "units", "unitssold", "quantitysold", "soldquantity", "salesquantity", "numberofunits", "itemsold"},
        "tokens": {"quantity", "qty", "units", "sold"},
        "types": {"integer", "number"},
    },
    "revenue": {
        "label": "Sales revenue / amount",
        "aliases": {"revenue", "salesamount", "totalamount", "totalrevenue", "grossincome", "grosssales", "netsales", "salesvalue", "total", "amount"},
        "tokens": {"revenue", "sales", "amount", "income", "total"},
        "types": {"number", "integer"},
    },
    "sales_measure": {
        "label": "Generic sales value (confirm units or revenue)",
        "aliases": {"sales", "totalsales", "salesvalue"},
        "tokens": {"sales"},
        "types": {"number", "integer"},
    },
    "unit_price": {
        "label": "Selling / unit price",
        "aliases": {"unitprice", "sellingprice", "saleprice", "retailprice", "currentprice", "priceperunit", "price"},
        "tokens": {"price", "selling", "retail"},
        "types": {"number", "integer"},
    },
    "unit_cost": {
        "label": "Purchase / unit cost",
        "aliases": {"unitcost", "purchaseprice", "costprice", "buyingprice", "costperunit", "cogs"},
        "tokens": {"cost", "purchase", "buying", "cogs"},
        "types": {"number", "integer"},
    },
    "current_stock": {
        "label": "Current stock / on-hand quantity",
        "aliases": {"stock", "currentstock", "stockquantity", "inventory", "available stock", "availablestock", "closingstock", "onhand", "quantityonhand", "stockonhand", "stocklevel", "quantityinstock", "onhandquantity"},
        "tokens": {"stock", "inventory", "onhand", "available"},
        "types": {"number", "integer"},
    },
    "store_id": {
        "label": "Store / branch identifier",
        "aliases": {"store", "storenbr", "storeid", "shopid", "branch", "branchid", "outletid", "locationid", "warehouseid"},
        "tokens": {"store", "shop", "branch", "outlet", "warehouse", "location"},
        "types": {"text", "integer", "identifier"},
    },
    "supplier_id": {
        "label": "Supplier identifier",
        "aliases": {"supplierid", "vendorid", "suppliercode", "vendorcode"},
        "tokens": {"supplier", "vendor"},
        "types": {"text", "integer", "identifier"},
    },
    "supplier_name": {
        "label": "Supplier name",
        "aliases": {"supplier", "suppliername", "vendor", "vendorname", "name"},
        "tokens": {"supplier", "vendor"},
        "types": {"text"},
    },
    "customer_id": {
        "label": "Customer identifier",
        "aliases": {"customerid", "clientid", "buyerid", "memberid"},
        "tokens": {"customer", "client", "buyer", "member"},
        "types": {"text", "integer", "identifier"},
    },
    "invoice_id": {
        "label": "Invoice / order identifier",
        "aliases": {"invoice", "invoiceid", "ordernumber", "orderid", "transactionid", "billno", "receiptno"},
        "tokens": {"invoice", "order", "receipt", "bill"},
        "types": {"text", "integer", "identifier"},
    },
    "discount": {
        "label": "Discount / promotion",
        "aliases": {"discount", "discountpercentage", "discountamount", "promotionaldiscount", "promocode"},
        "tokens": {"discount", "promo"},
        "types": {"number", "integer", "boolean", "text"},
    },
    "payment_method": {
        "label": "Payment method",
        "aliases": {"payment", "paymentmethod", "paymenttype", "tender"},
        "tokens": {"payment", "tender"},
        "types": {"text"},
    },
    "movement_type": {
        "label": "Stock movement type",
        "aliases": {"movementtype", "stockmovement", "transactiontype", "movement", "adjustmenttype"},
        "tokens": {"movement", "adjustment", "stocktransaction"},
        "types": {"text"},
    },
    "minimum_order_quantity": {
        "label": "Minimum order quantity",
        "aliases": {"minimumorderquantity", "minorderquantity", "moq", "minimumqty"},
        "tokens": {"minimumorder", "moq"},
        "types": {"number", "integer"},
    },
    "supply_frequency_days": {
        "label": "Supplier supply frequency (days)",
        "aliases": {"supplyfrequencydays", "frequencydays", "deliveryfrequencydays"},
        "tokens": {"supplyfrequency", "frequencydays"},
        "types": {"number", "integer"},
    },
    "lead_time_days": {
        "label": "Supplier lead time",
        "aliases": {"leadtimedays", "leadtime", "deliverydays", "supplierleadtime"},
        "tokens": {"leadtime", "delivery"},
        "types": {"number", "integer"},
    },
    "row_id": {
        "label": "Row / record identifier",
        "aliases": {"id", "rowid", "recordid", "lineid", "rownumber", "recordnumber"},
        "tokens": {"row", "record", "rownumber"},
        "types": {"text", "integer"},
    },
    "transaction_count": {
        "label": "Transaction / bill count",
        "aliases": {"transactions", "transactioncount", "numberoftransactions", "txncount", "billcount", "ordercount"},
        "tokens": {"transactions", "txncount", "transactioncount", "billcount", "ordercount"},
        "types": {"integer", "number"},
    },
    "promotion_count": {
        "label": "Promoted item / promotion count",
        "aliases": {"onpromotion", "promotioncount", "promoteditems", "itemsonpromotion", "numberofpromotions"},
        "tokens": {"promotioncount", "promoted", "onpromotion"},
        "types": {"integer", "number", "boolean"},
    },
    "external_factor": {
        "label": "External factor / market indicator",
        "aliases": {"oilprice", "commodityprice", "crudeoilprice", "exchange rate", "exchangerate", "inflationrate", "benchmarkprice"},
        "tokens": {"oil", "commodity", "exchange", "inflation", "benchmark", "index"},
        "types": {"integer", "number"},
    },
    "event_type": {
        "label": "Event / holiday type",
        "aliases": {"eventtype", "holidaytype", "eventcategory"},
        "tokens": {"event", "holiday"},
        "types": {"text"},
    },
    "geographic_scope": {
        "label": "Geographic scope / level",
        "aliases": {"locale", "geographicscope", "locationscope", "regionlevel", "scopetype"},
        "tokens": {"locale", "geography", "scope"},
        "types": {"text"},
    },
    "geographic_area": {
        "label": "Geographic area / locality",
        "aliases": {"localename", "geographicarea", "locality", "areaname", "localgovernmentarea"},
        "tokens": {"locality", "areaname", "geographicarea"},
        "types": {"text"},
    },
    "event_description": {
        "label": "Event / holiday description",
        "aliases": {"description", "eventdescription", "holidaydescription", "eventname", "holidayname"},
        "tokens": {"eventdescription", "holidaydescription", "eventname", "holidayname"},
        "types": {"text"},
    },
    "city": {
        "label": "City / town",
        "aliases": {"city", "town", "municipality"},
        "tokens": {"city", "town", "municipality"},
        "types": {"text"},
    },
    "region": {
        "label": "State / region / province",
        "aliases": {"state", "region", "province", "county", "district"},
        "tokens": {"state", "region", "province", "county", "district"},
        "types": {"text"},
    },
    "store_type": {
        "label": "Store / branch type",
        "aliases": {"storetype", "branchtype", "outlettype", "shoptype"},
        "tokens": {"storetype", "branchtype", "outlettype"},
        "types": {"text"},
    },
    "cluster_id": {
        "label": "Cluster / segment identifier",
        "aliases": {"cluster", "clusterid", "segmentid", "groupid"},
        "tokens": {"cluster", "segment"},
        "types": {"text", "integer"},
    },
    "event_date": {
        "label": "Event / reference date",
        "aliases": {"eventdate", "holidaydate", "effective date", "effectivedate"},
        "tokens": {"eventdate", "holidaydate"},
        "types": {"date", "datetime"},
    },
    "reference_date": {
        "label": "Reference / observation date",
        "aliases": {"observationdate", "referencedate", "pricedate", "marketdate", "effectivedate"},
        "tokens": {"observationdate", "referencedate", "pricedate"},
        "types": {"date", "datetime"},
    },
    "record_created_date": {
        "label": "Record creation date (not a sales date)",
        "aliases": {"createdat", "createddate", "datecreated", "registeredat", "registrationdate"},
        "tokens": {"created", "registered"},
        "types": {"date", "datetime"},
    },
    "boolean_flag": {
        "label": "Boolean status / yes-no flag",
        "aliases": {"transferred", "isactive", "activeflag", "enabled", "isenabled", "isdeleted", "flag", "statusflag"},
        "tokens": {"transferred", "activeflag", "enabled", "isdeleted", "statusflag"},
        "types": {"boolean"},
    },
}

ROLE_REQUIREMENTS = {
    "sales_line_items": set(),
    "orders": set(),
    "products": set(),
    "customers": set(),
    "suppliers": set(),
    "product_supplier": set(),
    "sales_history": set(),
    "inventory": {"current_stock"},
    "pricing": {"unit_price"},
    "purchases": {"transaction_date", "unit_cost"},
    "suppliers": {"supplier_name"},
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
    return frame


def _infer_type(series: pd.Series) -> tuple[str, dict[str, float]]:
    """Infer a practical data type using a bounded sample of actual values."""
    values = series.dropna()
    if values.empty:
        return "empty", {"numeric_rate": 0.0, "date_rate": 0.0, "unique_ratio": 0.0}

    text = values.astype(str).str.strip()
    sample = text.head(2000)
    numeric_text = sample.str.replace(r"[,₹$€£%]", "", regex=True).str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    numeric = pd.to_numeric(numeric_text, errors="coerce")
    numeric_rate = float(numeric.notna().mean())
    time_only_rate = float(sample.str.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?").mean())
    date_rate = 0.0
    # Numeric-looking identifiers (e.g. 10001, 10002) must not become dates.
    numeric_integer_rate = float(sample.str.fullmatch(r"\d+").mean())
    if time_only_rate <= 0.8 and not (numeric_rate > 0.95 and numeric_integer_rate > 0.95):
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
    """Rank meanings using header, values, neighbouring columns and file context."""
    normalized = normalize_name(name)
    tokens = set(re.findall(r"[a-z0-9]+", str(name).lower()))
    context_names = context_names or set()
    context_text = " ".join(context_names)
    context_tokens = set(re.findall(r"[a-z0-9]+", context_text.lower()))
    file_tokens = set(re.findall(r"[a-z0-9]+", str(file_name).lower()))
    context_tokens.update(file_tokens)
    non_null = series.dropna()
    sample = non_null.astype(str).str.strip().head(2000)
    unique_count = int(non_null.nunique())
    unique_ratio = rates.get("unique_ratio", 0.0)
    is_identifier = unique_count > 1 and unique_ratio >= 0.55 and inferred_type in {"text", "integer"}
    numeric_text = sample.str.replace(r"[,₹$€£%]", "", regex=True).str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    numeric = pd.to_numeric(numeric_text, errors="coerce").dropna()
    lower_values = sample.str.lower()
    candidates: list[dict[str, Any]] = []

    event_context = bool(context_tokens.intersection({"holiday", "holidays", "event", "events", "festival", "calendar"})) or any(
        any(marker in item for marker in ("holiday", "event", "festival", "calendar"))
        for item in context_names
    ) or bool({"locale", "localename", "transferred"}.intersection(context_names))
    store_context = bool(context_tokens.intersection({"store", "stores", "branch", "outlet", "shop", "warehouse"})) or any(
        any(marker in item for marker in ("store", "branch", "outlet", "warehouse", "shop"))
        for item in context_names
    )
    product_context = bool(context_tokens.intersection({"product", "products", "item", "items", "sku", "catalog", "catalogue"})) or any(
        any(marker in item for marker in ("product", "item", "sku", "catalog"))
        for item in context_names
    )
    external_context = bool(context_tokens.intersection({"oil", "weather", "economic", "economy", "commodity", "market", "external"})) or any(
        any(marker in item for marker in ("oil", "weather", "economic", "commodity", "market", "external", "exchange"))
        for item in context_names
    )

    for field, rule in FIELD_RULES.items():
        score = 0.0
        evidence: list[str] = []
        aliases = {normalize_name(alias) for alias in rule["aliases"]}
        if normalized in aliases:
            score += 0.48
            evidence.append("heading matches a known business term")
        else:
            overlap = tokens.intersection(rule["tokens"])
            if overlap:
                score += min(0.32, 0.16 * len(overlap))
                evidence.append("heading contains a relevant business term")

        if inferred_type in rule["types"]:
            score += 0.12
            evidence.append(f"values have a compatible {inferred_type} type")
        elif inferred_type not in {"empty", "text"} and rule["types"] == {"text"}:
            score -= 0.15

        if field in {"transaction_date", "event_date", "reference_date"} and rates.get("date_rate", 0) >= 0.8:
            score += 0.27
            evidence.append("sampled values consistently parse as dates")
        if field == "event_date" and event_context and inferred_type in {"date", "datetime"}:
            score += 0.50
            evidence.append("file or neighbouring columns indicate event/calendar data")
            if normalized == "date":
                score += 0.16
        if field == "transaction_date" and event_context:
            score -= 0.30
        if field == "reference_date" and external_context and inferred_type in {"date", "datetime"}:
            score += 0.38
            evidence.append("file context indicates an external series with observation dates")
        if field == "transaction_date" and external_context:
            score -= 0.18
        if field == "event_type" and event_context and (normalized == "type" or tokens.intersection({"event", "holiday"})):
            score += 0.24
            if normalized == "type":
                score += 0.34
            evidence.append("surrounding fields indicate event or holiday records")
        if field == "geographic_scope" and event_context and (normalized in {"locale", "scope", "geographicscope", "locationscope"} or tokens.intersection({"locale", "scope", "geography"})):
            score += 0.18
            evidence.append("surrounding fields indicate geographic event scope")
        if field == "geographic_area" and event_context and (normalized in {"localename", "geographicarea", "locality"} or tokens.intersection({"locality", "areaname"})):
            score += 0.12
            evidence.append("surrounding fields indicate an event locality")
        if field == "event_description" and event_context and (normalized == "description" or tokens.intersection({"event", "holiday"})):
            score += 0.28
            evidence.append("surrounding fields indicate event descriptions")
        if field == "product_name" and normalized == "description":
            if product_context:
                score += 0.20
                evidence.append("other columns indicate a product catalogue")
            else:
                score -= 0.28
        if field == "event_description" and normalized == "description" and not event_context:
            score -= 0.08
        if field == "store_type" and store_context and (normalized == "type" or tokens.intersection({"storetype", "branchtype", "outlettype"})):
            score += 0.22
            if normalized == "type":
                score += 0.34
            evidence.append("surrounding fields indicate store or branch records")
        if field in {"city", "region"} and store_context and (tokens.intersection({"city", "town", "state", "region", "province", "district"})):
            score += 0.10
            evidence.append("surrounding fields indicate location records")
        if field == "external_factor" and external_context and inferred_type in {"integer", "number"}:
            score += 0.30
            if len(numeric) and float(sample.str.contains(r"\.\d+", regex=True).mean()) > 0.20:
                score += 0.08
            evidence.append("file context and numeric values indicate an external market or operating factor")

        if field in {"revenue", "unit_price", "unit_cost", "external_factor"} and len(sample):
            currency_rate = float(sample.str.contains(r"[$₹€£]|\b(?:usd|eur|inr|gbp)\b", case=False, regex=True).mean())
            decimal_rate = float(sample.str.contains(r"\.\d{1,2}$", regex=True).mean())
            if currency_rate > 0.05:
                score += 0.18
                evidence.append("values contain currency symbols or currency codes")
            elif decimal_rate > 0.35 and inferred_type in {"number", "integer"}:
                score += 0.04
                evidence.append("values commonly use decimal amounts")

        if field in {"product_id", "store_id", "supplier_id", "customer_id", "invoice_id", "row_id", "cluster_id"} and is_identifier:
            score += 0.12
            evidence.append("values have identifier-like uniqueness")
            if inferred_type == "text" and sample.str.match(r"^[A-Za-z0-9_-]+$").mean() > 0.8:
                score += 0.04
                evidence.append("values follow a compact code pattern")
        if field == "row_id" and normalized in {"id", "rowid", "recordid"} and unique_ratio >= 0.90:
            score += 0.28
            evidence.append("values are almost entirely unique, consistent with a row key")
        if field == "invoice_id" and "transaction" in tokens and unique_ratio < 0.50:
            score -= 0.20
        if field == "transaction_count" and len(numeric) and (tokens.intersection({"transaction", "transactions", "txn", "count", "bills", "orders"}) or normalized in aliases):
            if (numeric >= 0).mean() >= 0.98:
                score += 0.10
                evidence.append("values are non-negative counts")
        if field == "promotion_count" and len(numeric) and (tokens.intersection({"promotion", "promotions", "promo", "promoted", "onpromotion"}) or normalized in aliases):
            if inferred_type == "integer" and (numeric >= 0).mean() >= 0.98:
                score += 0.18
                evidence.append("values are non-negative whole-number promotion counts")
        if field == "discount" and (tokens.intersection({"discount", "promo"}) or normalized in aliases) and (inferred_type == "boolean" or (len(numeric) and numeric.between(0, 100).mean() > 0.9)):
            score += 0.08
            evidence.append("values resemble a boolean discount flag or percentage")
        if field in {"product_name", "category", "supplier_name", "payment_method", "movement_type", "event_type", "geographic_scope", "geographic_area", "city", "region", "store_type"} and inferred_type == "text":
            if field in {"category", "payment_method", "movement_type", "event_type", "geographic_scope", "store_type"} and unique_count <= 100:
                score += 0.08
                evidence.append("values form a limited set of repeated categories")
            elif field in {"product_name", "supplier_name", "event_description", "geographic_area", "city", "region"} and unique_count > 1:
                score += 0.04
                evidence.append("values contain descriptive text labels")
        if field in {"quantity_sold", "current_stock", "lead_time_days", "transaction_count", "promotion_count"} and not numeric.empty:
            if float((numeric >= 0).mean()) >= 0.98:
                score += 0.06
                evidence.append("numeric values are almost entirely non-negative")

        # Generic `id` and `name` headers are interpreted from the table context.
        file_name_norm = normalize_name(file_name)
        if normalized in {"id", "customerid", "productid", "supplierid", "orderid"}:
            if "customer" in file_name_norm and normalized == "id":
                if field == "customer_id": score += 0.70; evidence.append("primary key in a customer table")
                if field == "row_id": score -= 0.55
            if "product" in file_name_norm and "supplier" not in file_name_norm and normalized == "id":
                if field == "product_id": score += 0.70; evidence.append("primary key in a product catalogue")
                if field == "row_id": score -= 0.55
            if "supplier" in file_name_norm and "productsupplier" not in file_name_norm and normalized == "id":
                if field == "supplier_id": score += 0.70; evidence.append("primary key in a supplier table")
                if field == "row_id": score -= 0.55
            if ("order" in file_name_norm or "invoice" in file_name_norm) and not any(token in file_name_norm for token in ("orderitem", "orderline")) and normalized == "id":
                if field == "invoice_id": score += 0.70; evidence.append("primary key in an order table")
                if field == "row_id": score -= 0.55
        if normalized == "name":
            if "supplier" in file_name_norm and field == "supplier_name":
                score += 0.58; evidence.append("name column in a supplier table")
            if "product" in file_name_norm and "supplier" not in file_name_norm and field == "product_name":
                score += 0.58; evidence.append("name column in a product catalogue")
        if normalized in {"createdat", "createddate"} and inferred_type in {"date", "datetime"}:
            if any(token in file_name_norm for token in ("customer", "product", "supplier")):
                if field == "record_created_date":
                    score += 0.58; evidence.append("creation timestamp in an entity/master-data table")
                if field == "transaction_date":
                    score -= 0.42
        if normalized == "stocklevel" and field == "current_stock":
            score += 0.52; evidence.append("explicit stock-level heading")
        if normalized in {"minimumorderquantity", "minorderquantity", "moq"} and field == "minimum_order_quantity":
            score += 0.42; evidence.append("supplier minimum-order quantity")
        if normalized in {"supplyfrequencydays", "frequencydays"} and field == "lead_time_days":
            score -= 0.18
        score = max(0.0, min(score, 0.99))
        if score >= 0.28:
            candidates.append({"field": field, "label": rule["label"], "confidence": round(score, 2), "evidence": evidence})

    # Resolve known ambiguous headers conservatively: a generic description is
    # not a product name unless catalogue context supports that interpretation.
    if normalized == "description" and not product_context and not event_context:
        candidates = [c for c in candidates if c["field"] not in {"product_name", "event_description"}]
    candidates.sort(key=lambda item: item["confidence"], reverse=True)
    if len(candidates) > 1 and candidates[0]["confidence"] - candidates[1]["confidence"] < 0.12:
        for item in candidates[:2]:
            item["requires_confirmation"] = True
    return candidates[:5]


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
        context_names = {normalize_name(str(frame.columns[i])) for i in range(frame.shape[1]) if i != position}
        candidate_fields = _column_semantics(name, series, inferred, rates, context_names, file_name)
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
            "sample_values": samples,
            "numeric_statistics": stats,
            "candidate_meanings": candidate_fields,
            "suggested_meaning": candidate_fields[0]["field"] if candidate_fields and candidate_fields[0]["confidence"] >= 0.70 else None,
            "requires_confirmation": bool(candidate_fields and (candidate_fields[0]["confidence"] < 0.70 or candidate_fields[0].get("requires_confirmation"))),
        })
    return {
        "file_name": file_name,
        "row_count": int(len(frame)),
        "column_count": int(frame.shape[1]),
        "duplicate_rows": int(frame.duplicated().sum()),
        "columns": columns,
    }


def infer_file_roles(profile: dict[str, Any]) -> list[dict[str, Any]]:
    best: dict[str, float] = {}
    fields: dict[str, float] = {}
    for column in profile["columns"]:
        for candidate in column["candidate_meanings"]:
            field = candidate["field"]
            fields[field] = max(fields.get(field, 0.0), candidate["confidence"])
    for role, required in ROLE_REQUIREMENTS.items():
        if not required:
            continue
        # Sales history can be units OR revenue, not necessarily both.
        if role == "sales_history":
            date_found = "transaction_date" in fields
            product_found = bool({"product_id", "product_name", "category"}.intersection(fields))
            measure_found = bool({"quantity_sold", "revenue", "sales_measure"}.intersection(fields))
            parts = [date_found, product_found, measure_found]
            if any(parts):
                date_score = fields.get("transaction_date", 0.0)
                product_score = max(
                    [fields[x] for x in {"product_id", "product_name", "category"}.intersection(fields)]
                    or [0.0]
                )
                measure_score = max(
                    [fields[x] for x in {"quantity_sold", "revenue", "sales_measure"}.intersection(fields)]
                    or [0.0]
                )
                best[role] = (sum(parts) / 3) * min(date_score, product_score, measure_score)
            continue
        matched = [field for field in required if field in fields]
        if role == "inventory":
            has_product = bool({"product_id", "product_name"}.intersection(fields))
            if matched and has_product:
                best[role] = min(fields[matched[0]], max(fields[x] for x in {"product_id", "product_name"}.intersection(fields)))
        elif role == "pricing":
            has_product = bool({"product_id", "product_name"}.intersection(fields))
            if matched and has_product:
                best[role] = min(fields[matched[0]], max(fields[x] for x in {"product_id", "product_name"}.intersection(fields)))
        elif role == "suppliers":
            supplier_identifier = (fields.get("supplier_id", 0.0) >= 0.75
                                   or fields.get("supplier_name", 0.0) >= 0.80)
            if matched and supplier_identifier:
                best[role] = max(fields[x] for x in {"supplier_id", "supplier_name"}.intersection(fields))
        elif role == "purchases":
            has_supplier_or_purchase_context = bool(
                {"supplier_id", "supplier_name"}.intersection(fields)
                or any(
                    re.search(r"purchase|received|vendor", str(column["column_name"]), re.I)
                    for column in profile["columns"]
                )
            )
            has_product = bool({"product_id", "product_name", "category"}.intersection(fields))
            if len(matched) == len(required) and has_product and has_supplier_or_purchase_context:
                best[role] = sum(fields[x] for x in matched) / len(matched)
        elif len(matched) == len(required):
            best[role] = sum(fields[x] for x in matched) / len(matched)
    file_name = normalize_name(profile.get("file_name", ""))
    # Table-level roles are semantic suggestions, not processing instructions.
    # They preserve normalized business tables that the current ML pipeline
    # cannot yet safely canonicalize on their own.
    table_role = None
    if "productsupplier" in file_name or ("product" in file_name and "supplier" in file_name):
        table_role = "product_supplier"
    elif "orderitem" in file_name or "orderline" in file_name or "salesline" in file_name:
        table_role = "sales_line_items"
    elif "customer" in file_name:
        table_role = "customers"
    elif "supplier" in file_name or "vendor" in file_name:
        table_role = "suppliers"
    elif "product" in file_name or "catalog" in file_name or "catalogue" in file_name:
        table_role = "products"
    elif "order" in file_name or "invoice" in file_name:
        table_role = "orders"
    if table_role:
        best[table_role] = max(best.get(table_role, 0.0), 0.96)
    ranked = sorted(best.items(), key=lambda pair: pair[1], reverse=True)
    # A 0.55+ sales-history score is enough to preselect a role for review.
    # The UI still exposes every source column and the user must confirm before
    # canonical processing; this threshold only prevents obvious sales files
    # (for example train.csv with date/family/sales/store_nbr) defaulting to
    # Reference data because one generic field has a moderate confidence.
    return [
        {"role": role, "confidence": round(score, 2), "status": "suggested" if score >= 0.55 else "possible"}
        for role, score in ranked if score >= 0.45
    ]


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
    """Suggest links from semantic agreement and value evidence; never merge."""
    relationships: list[dict[str, Any]] = []
    identifier_fields = {"product_id", "store_id", "supplier_id", "customer_id", "invoice_id"}

    for left_index in range(len(frames)):
        left, left_profile = frames[left_index], file_profiles[left_index]
        for right_index in range(left_index + 1, len(frames)):
            right, right_profile = frames[right_index], file_profiles[right_index]
            left_columns, right_columns = left_profile["columns"], right_profile["columns"]
            single_matches: list[tuple[dict[str, Any], dict[str, Any], str, dict[str, Any]]] = []

            for lc in left_columns:
                lbest = _best_field(lc, identifier_fields)
                if not lbest:
                    continue
                for rc in right_columns:
                    rbest = _best_field(rc, identifier_fields)
                    if not rbest or lbest[0] != rbest[0]:
                        continue
                    meaning = lbest[0]
                    lv = _relationship_value(left.iloc[:, lc["source_index"]], meaning)
                    rv = _relationship_value(right.iloc[:, rc["source_index"]], meaning)
                    metrics = _relationship_metrics(lv, rv)
                    if not metrics or metrics["shared_distinct_values"] < 2:
                        continue
                    if metrics["distinct_value_overlap"] < 0.65 or min(metrics["left_value_coverage"], metrics["right_value_coverage"]) < 0.50:
                        continue
                    confidence = min(0.98, 0.40 + 0.32 * metrics["distinct_value_overlap"] + 0.16 * min(metrics["left_value_coverage"], metrics["right_value_coverage"]) + 0.08 * min(lbest[1], rbest[1]))
                    record = {
                        "left_file": left_profile["file_name"], "left_column_id": lc["column_id"], "left_column": lc["column_name"],
                        "right_file": right_profile["file_name"], "right_column_id": rc["column_id"], "right_column": rc["column_name"],
                        "shared_identifier_meaning": meaning, "join_type": "single", **metrics,
                        "confidence": round(confidence, 2),
                        "evidence": ["both columns have the same high-ranking identifier meaning", "actual normalized values overlap", "coverage and uniqueness use full-column row counts"],
                        "status": "review_required",
                        "warning": "Identifier-only match. If both files contain repeated records, review a date or other key before joining.",
                    }
                    relationships.append(record)
                    single_matches.append((lc, rc, meaning, metrics))

            # Identifier + date is preferred for transaction-level facts.
            left_dates = [c for c in left_columns if _best_field(c, {"transaction_date", "event_date", "reference_date"})]
            right_dates = [c for c in right_columns if _best_field(c, {"transaction_date", "event_date", "reference_date"})]
            for lc, rc, meaning, _ in single_matches:
                for ld in left_dates:
                    for rd in right_dates:
                        if ld["column_id"] == lc["column_id"] or rd["column_id"] == rc["column_id"]:
                            continue
                        lkey = _relationship_value(left.iloc[:, lc["source_index"]], meaning) + "|" + _relationship_value(left.iloc[:, ld["source_index"]], "transaction_date")
                        rkey = _relationship_value(right.iloc[:, rc["source_index"]], meaning) + "|" + _relationship_value(right.iloc[:, rd["source_index"]], "transaction_date")
                        metrics = _relationship_metrics(lkey, rkey)
                        if not metrics or metrics["shared_distinct_values"] < 2 or metrics["distinct_value_overlap"] < 0.20:
                            continue
                        relationships.append({
                            "left_file": left_profile["file_name"], "left_column_id": lc["column_id"], "left_column": lc["column_name"],
                            "right_file": right_profile["file_name"], "right_column_id": rc["column_id"], "right_column": rc["column_name"],
                            "shared_identifier_meaning": meaning, "join_type": "composite",
                            "join_columns": [
                                {"left_column_id": lc["column_id"], "left_column": lc["column_name"], "right_column_id": rc["column_id"], "right_column": rc["column_name"], "meaning": meaning},
                                {"left_column_id": ld["column_id"], "left_column": ld["column_name"], "right_column_id": rd["column_id"], "right_column": rd["column_name"], "meaning": "date"},
                            ],
                            **metrics,
                            "confidence": round(min(0.98, 0.48 + 0.30 * metrics["distinct_value_overlap"] + 0.14 * min(metrics["left_value_coverage"], metrics["right_value_coverage"])), 2),
                            "evidence": ["shared identifier values overlap", "date values overlap", "combined identifier + date keys were compared"],
                            "status": "review_required", "warning": "Suggested composite relationship only. No files have been merged.",
                        })

            # Date-only links are useful for external series and event calendars,
            # but intentionally receive lower confidence and a strong warning.
            left_context = normalize_name(left_profile["file_name"])
            right_context = normalize_name(right_profile["file_name"])
            reference_tokens = ("holiday", "event", "oil", "weather", "economic", "commodity", "market")
            left_is_reference = any(token in left_context for token in reference_tokens)
            right_is_reference = any(token in right_context for token in reference_tokens)
            left_is_fact = any(token in left_context for token in ("sales", "train", "transaction", "order", "invoice")) or any(x.get("role") == "sales_history" for x in left_profile.get("role_candidates", []))
            right_is_fact = any(token in right_context for token in ("sales", "train", "transaction", "order", "invoice")) or any(x.get("role") == "sales_history" for x in right_profile.get("role_candidates", []))
            contextual = (left_is_fact and right_is_reference) or (right_is_fact and left_is_reference)
            if contextual:
                for ld in left_dates:
                    for rd in right_dates:
                        lv = _relationship_value(left.iloc[:, ld["source_index"]], "transaction_date")
                        rv = _relationship_value(right.iloc[:, rd["source_index"]], "transaction_date")
                        metrics = _relationship_metrics(lv, rv)
                        if not metrics or metrics["shared_distinct_values"] < 2 or metrics["distinct_value_overlap"] < 0.20:
                            continue
                        relationships.append({
                            "left_file": left_profile["file_name"], "left_column_id": ld["column_id"], "left_column": ld["column_name"],
                            "right_file": right_profile["file_name"], "right_column_id": rd["column_id"], "right_column": rd["column_name"],
                            "shared_identifier_meaning": "date", "join_type": "date_only", **metrics,
                            "confidence": round(min(0.78, 0.42 + 0.25 * metrics["distinct_value_overlap"] + 0.10 * min(metrics["left_value_coverage"], metrics["right_value_coverage"])), 2),
                            "evidence": ["both columns contain parseable dates", "one or both file names indicate event or external-factor data", "date overlap measured without assuming geographic or business applicability"],
                            "status": "review_required",
                            "warning": "Date-only candidate: confirm geographic scope, effective dates and business applicability before joining.",
                        })

    # Keep one strongest candidate for each exact join-column combination.
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in relationships:
        parts = item.get("join_columns") or [{"left_column_id": item["left_column_id"], "right_column_id": item["right_column_id"]}]
        cols = tuple((part["left_column_id"], part["right_column_id"]) for part in parts)
        key = (item["left_file"], item["right_file"], item.get("join_type", "single"), cols)
        if key not in unique or item["confidence"] > unique[key]["confidence"]:
            unique[key] = item
    # If an identifier + date composite was found for the same pair of
    # source columns, do not also show the weaker identifier-only candidate.
    # This avoids duplicate/conflicting cardinality suggestions for fact files.
    composite_keys = set()
    for item in unique.values():
        if item.get("join_type") != "composite":
            continue
        parts = item.get("join_columns") or []
        if len(parts) >= 2:
            composite_keys.add((
                item["left_file"], item["right_file"],
                parts[0]["left_column_id"], parts[0]["right_column_id"],
            ))
    filtered = []
    for item in unique.values():
        if item.get("join_type") == "single" and (
            item["left_file"], item["right_file"],
            item["left_column_id"], item["right_column_id"],
        ) in composite_keys:
            continue
        filtered.append(item)
    ranked = sorted(filtered, key=lambda item: (item["confidence"], item["shared_distinct_values"]), reverse=True)
    return ranked[:100]


def discover_dataset(files: list[tuple[str, str]]) -> dict[str, Any]:
    """Inspect all supplied file paths; each tuple is (file name, path)."""
    profiles = []
    frames = []
    for file_name, path in files:
        frame = read_discovery_file(path)
        profile = inspect_dataframe(frame, file_name)
        profile["role_candidates"] = infer_file_roles(profile)
        profiles.append(profile)
        frames.append(frame)
    relationships = _relationship_candidates(profiles, frames)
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
            {"unit_price"}, profiles,
            alternative_groups=[{"product_id", "product_name"}],
        ),
        "supplier_analysis": _capability_for_profiles(
            set(), profiles,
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
        "important_note": "Discovery produces suggestions only. No files have been joined, no forecasts have been trained, and no capability is marked Ready.",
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

    return {
        "state": "Insufficient data",
        "reason": "Some required information is missing or spread across files. Confirm compatible relationships before using it together.",
    }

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


