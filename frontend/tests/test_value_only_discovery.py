"""Run with: python tests/test_value_only_discovery.py"""
from __future__ import annotations

import tempfile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from api.data_discovery import discover_dataset
from api.relationship_integration import _safe_merge


def build_favorita_shaped_files(root: Path):
    dates = pd.date_range("2017-07-01", periods=30)
    stores = range(1, 55)
    families = [f"FAMILY_{i:02d}" for i in range(33)]

    sales_rows = []
    for date in dates:
        for store in stores:
            for index, family in enumerate(families):
                sales_rows.append((
                    len(sales_rows), date.strftime("%Y-%m-%d"), store, family,
                    round((index + 1) * 1.37 + (store % 7), 3), index % 6,
                ))
    pd.DataFrame(
        sales_rows,
        columns=["id", "date", "store_nbr", "family", "sales", "onpromotion"],
    ).to_csv(root / "train.csv", index=False)

    pd.DataFrame({
        "store_nbr": list(stores),
        "city": [f"City {i % 18}" for i in stores],
        "state": [f"Region {i % 7}" for i in stores],
        "type": [f"T{i % 5}" for i in stores],
        "cluster": [i % 13 for i in stores],
    }).to_csv(root / "stores.csv", index=False)

    transaction_rows = [
        (date.strftime("%Y-%m-%d"), store, 500 + (store * 37) % 4500)
        for date in dates for store in stores
    ]
    pd.DataFrame(
        transaction_rows, columns=["date", "store_nbr", "transactions"]
    ).to_csv(root / "transactions.csv", index=False)

    pd.DataFrame({
        "date": dates.strftime("%Y-%m-%d"),
        "dcoilwtico": np.linspace(43.5, 47.2, len(dates)),
    }).to_csv(root / "oil.csv", index=False)

    event_types = ["Holiday", "Transfer", "Additional", "Bridge", "Work Day"]
    scopes = ["Local", "Regional", "National"]
    pd.DataFrame({
        "date": dates.strftime("%Y-%m-%d"),
        "type": [event_types[i % len(event_types)] for i in range(len(dates))],
        "locale": [scopes[i % len(scopes)] for i in range(len(dates))],
        "locale_name": [f"Area {i % 9}" for i in range(len(dates))],
        "description": [f"Event description number {i}" for i in range(len(dates))],
        "transferred": [bool(i % 2) for i in range(len(dates))],
    }).to_csv(root / "holidays_events.csv", index=False)


def check_favorita_structure_is_detected_from_values(root: Path):
    files = [(path.name, str(path)) for path in root.glob("*.csv")]
    result = discover_dataset(files)
    roles = {
        profile["file_name"]: {item["role"] for item in profile["role_candidates"]}
        for profile in result["files"]
    }
    expected = {
        "train.csv": "sales_history",
        "stores.csv": "store_info",
        "transactions.csv": "transactions",
        "oil.csv": "oil_prices",
        "holidays_events.csv": "holiday_calendar",
    }
    for filename, role in expected.items():
        assert role in roles[filename], (filename, roles[filename])
    assert len(result["relationships"]) == 6, result["relationships"]
    assert result["capabilities"]["sales_forecasting"]["state"] == "Supported"

    # Changing every header and filename must not change the inferred roles.
    renamed_files = []
    for index, (_, source_path) in enumerate(files):
        frame = pd.read_csv(source_path)
        frame.columns = [f"field_{index}_{j}" for j in range(frame.shape[1])]
        target = root / f"opaque_{index}.csv"
        frame.to_csv(target, index=False)
        renamed_files.append((target.name, str(target)))
    renamed = discover_dataset(renamed_files)
    renamed_roles = [
        sorted(item["role"] for item in profile["role_candidates"])
        for profile in renamed["files"]
    ]
    original_roles = [
        sorted(item["role"] for item in profile["role_candidates"])
        for profile in result["files"]
    ]
    assert original_roles == renamed_roles


def check_zero_padded_keys_and_safe_cardinality(root: Path):
    fact = pd.DataFrame({
        "a": ["2025-01-01"] * 20,
        "b": ["001"] * 10 + ["002"] * 10,
        "c": ["A", "B"] * 10,
        "d": [x * 1.13 + 0.7 for x in range(20)],
    })
    dimension = pd.DataFrame({
        "x": ["001", "002"], "y": ["Town A", "Town B"], "z": ["Region A", "Region B"],
    })
    fact_path, dimension_path = root / "opaque_fact.csv", root / "opaque_dimension.csv"
    fact.to_csv(fact_path, index=False)
    dimension.to_csv(dimension_path, index=False)
    result = discover_dataset([(fact_path.name, str(fact_path)), (dimension_path.name, str(dimension_path))])
    assert any(
        column.get("suggested_meaning") == "store_id"
        for profile in result["files"] for column in profile["columns"]
    )

    left = pd.DataFrame({"fk": ["A", "A", "B"], "value": [1, 2, 3]})
    right = pd.DataFrame({"pk": ["A", "B"], "label": ["one", "two"]})
    merged, stats = _safe_merge(left, right, ["fk"], ["pk"], "many_to_one", "test", require_full_coverage=True)
    assert len(merged) == 3 and stats["matched_rows"] == 3
    try:
        _safe_merge(left, pd.DataFrame({"pk": ["A", "A", "B"]}), ["fk"], ["pk"], "many_to_one", "duplicate-key-test")
    except ValueError:
        pass
    else:
        raise AssertionError("A duplicate dimension key was not rejected")


def main():
    with tempfile.TemporaryDirectory(prefix="optistock-value-discovery-") as temporary:
        root = Path(temporary)
        build_favorita_shaped_files(root)
        check_favorita_structure_is_detected_from_values(root)
        check_zero_padded_keys_and_safe_cardinality(root)
    with tempfile.TemporaryDirectory(prefix="optistock-india-schema-") as temporary:
        check_indian_multi_file_business_schema_is_classified_and_mapped(Path(temporary))
    check_iso_dates_are_not_reported_as_ambiguous()
    check_mixed_location_ids_are_stable_and_not_dropped()
    with tempfile.TemporaryDirectory(prefix="optistock-cleaning-") as temporary:
        check_working_copy_is_cleaned_without_rewriting_original(Path(temporary))
    print("PASS: value-only fallback, 16-file Indian schema, safe relationships, ISO dates, mixed location IDs, source-preserving cleaning, and cardinality validation")




def check_indian_multi_file_business_schema_is_classified_and_mapped(root: Path):
    """A heterogeneous retailer upload should not collapse into sales/reference roles."""
    frames = {
        "customers.csv": pd.DataFrame({
            "customer_id": ["CUST-001", "CUST-002", "500003"],
            "customer_name": ["Asha Rao", "Kabir Shah", "Mira Das"],
            "city": ["Pune", "Mumbai", "Thane"],
            "email": ["a@example.in", "b@example.in", "c@example.in"],
        }),
        "inventory.csv": pd.DataFrame({
            "inventory_id": ["INV-1", "INV-2", "INV-3"],
            "product_id": ["PRD-1", "PRD-2", "20003"],
            "location_id": ["LOC-1", "1002", "LOC-3"],
            "current_stock": [54, 114, 70],
            "unit_cost": [961.62, 1791.39, 62.34],
            "selling_price": [1475.57, 2000.0, 100.0],
        }),
        "locations.csv": pd.DataFrame({
            "location_id": ["LOC-1", "1002", "LOC-3"],
            "store_name": ["One", "Two", "Three"],
            "city": ["Pune", "Mumbai", "Thane"],
            "state_province": ["MH", "MH", "MH"],
        }),
        "orders.csv": pd.DataFrame({
            "order_id": ["ORD-1", "ORD-2", "ORD-3"],
            "order_date": ["2026-10-04", "2026-10-01", "2026-11-04"],
            "customer_id": ["CUST-001", "CUST-002", "500003"],
            "location_id": ["LOC-1", "1002", "LOC-3"],
        }),
        "order_items.csv": pd.DataFrame({
            "order_item_id": ["OI-1", "OI-2", "OI-3"],
            "order_id": ["ORD-1", "ORD-2", "ORD-3"],
            "product_id": ["PRD-1", "PRD-2", "20003"],
            "quantity": [3, 2, -1],
            "unit_price": [100.0, 200.0, 50.0],
            "unit_cost_at_sale": [60.0, 120.0, 30.0],
            "line_total": [300.0, 400.0, -50.0],
            "location_id": ["LOC-1", "1002", "LOC-3"],
        }),
        "pricing_history.csv": pd.DataFrame({
            "price_record_id": ["P-1", "P-2", "P-3"],
            "product_id": ["PRD-1", "PRD-2", "20003"],
            "location_id": ["LOC-1", "1002", "LOC-3"],
            "effective_date": ["2026-10-04", "2026-10-01", "2026-11-04"],
            "selling_price": [100.0, 200.0, 50.0],
            "unit_cost": [60.0, 120.0, 30.0],
        }),
        "products.csv": pd.DataFrame({
            "product_id": ["PRD-1", "PRD-2", "20003"],
            "item_code": ["SKU-1", "SKU-2", "SKU-3"],
            "product_name": ["Flour", "Butter", "Soap"],
            "category": ["Grocery", "Dairy", "Care"],
        }),
        "suppliers.csv": pd.DataFrame({
            "supplier_id": ["SUP-1", "SUP-2", "8003"],
            "supplier_name": ["Supplier A", "Supplier B", "Supplier C"],
            "default_lead_time_days": [4, 12, 10],
        }),
        "product_suppliers.csv": pd.DataFrame({
            "product_supplier_id": ["PS-1", "PS-2", "PS-3"],
            "product_id": ["PRD-1", "PRD-2", "20003"],
            "supplier_id": ["SUP-1", "SUP-2", "8003"],
            "lead_time_days": [4, 12, 10],
            "minimum_order_quantity": [10, 20, 5],
            "is_primary_supplier": [True, False, True],
        }),
        "DATA_MANIFEST.csv": pd.DataFrame({
            "file_name": ["products.csv", "customers.csv", "orders.csv"],
            "row_count": [3, 3, 3], "primary_key": ["product_id", "customer_id", "order_id"],
            "foreign_keys": ["", "", "customer_id->customers.customer_id"],
            "date_columns": ["", "registration_date", "order_date"],
            "expected_relationships": ["Product catalogue", "Customer master", "Order header"],
        }),
        "promotions.csv": pd.DataFrame({
            "promotion_id": ["PROMO-1", "PROMO-2", "PROMO-3"],
            "promotion_name": ["Seasonal Saver", "Member Offer", "Weekend Deal"],
            "product_family": ["Dairy", "Grocery", "Care"],
            "location_id": ["LOC-1", "1002", "LOC-3"],
            "start_date": ["2026-01-07", "2026-02-07", "2026-03-07"],
            "end_date": ["2026-01-13", "2026-02-13", "2026-03-13"],
            "discount_percent": [15.0, 10.0, 30.0], "campaign_channel": ["POS", "Web", "App"],
        }),
        "purchase_orders.csv": pd.DataFrame({
            "purchase_order_id": ["PO-1", "PO-2", "PO-3"],
            "order_date": ["2026-01-01", "2026-01-02", "2026-01-03"],
            "supplier_id": ["SUP-1", "SUP-2", "8003"],
            "location_id": ["LOC-1", "1002", "LOC-3"],
            "expected_delivery_date": ["2026-01-10", "2026-01-11", "2026-01-12"],
            "status": ["Received", "Open", "Partially Received"],
            "currency": ["INR"] * 3, "payment_terms_days": [30, 60, 45],
        }),
        "purchase_order_items.csv": pd.DataFrame({
            "purchase_order_item_id": ["POI-1", "POI-2", "POI-3"],
            "purchase_order_id": ["PO-1", "PO-2", "PO-3"],
            "product_id": ["PRD-1", "PRD-2", "20003"],
            "ordered_quantity": [200, 50, 150], "unit_cost": [434.21, 1384.34, 1786.26],
            "line_total": [86842.0, 69217.0, 267939.0],
        }),
        "receipts.csv": pd.DataFrame({
            "receipt_id": ["REC-1", "REC-2", "REC-3"],
            "purchase_order_id": ["PO-1", "PO-2", "PO-3"],
            "purchase_order_item_id": ["POI-1", "POI-2", "POI-3"],
            "supplier_id": ["SUP-1", "SUP-2", "8003"], "product_id": ["PRD-1", "PRD-2", "20003"],
            "location_id": ["LOC-1", "1002", "LOC-3"],
            "receipt_date": ["2026-01-10", "2026-01-11", "2026-01-12"],
            "received_quantity": [200, 50, 150], "accepted_quantity": [200, 45, 145],
            "rejected_quantity": [0, 5, 5], "expected_delivery_date": ["2026-01-10", "2026-01-11", "2026-01-12"],
            "delivery_status": ["On Time", "Late", "Partial"], "unit_cost": [434.21, 1384.34, 1786.26],
        }),
        "returns.csv": pd.DataFrame({
            "return_id": ["RET-1", "RET-2", "RET-3"], "order_id": ["ORD-1", "ORD-2", "ORD-3"],
            "order_item_id": ["OI-1", "OI-2", "OI-3"], "product_id": ["PRD-1", "PRD-2", "20003"],
            "location_id": ["LOC-1", "1002", "LOC-3"],
            "return_date": ["2026-02-01", "2026-02-02", "2026-02-03"],
            "return_quantity": [1, 2, 1], "return_reason": ["Damaged", "Wrong Item", "Changed Mind"],
            "refund_amount": [100.0, 200.0, 50.0], "restockable": [True, False, True],
        }),
        "stock_movements.csv": pd.DataFrame({
            "movement_id": ["MOV-1", "MOV-2", "MOV-3"],
            "movement_date": ["2026-01-01", "2026-01-02", "2026-01-03"],
            "product_id": ["PRD-1", "PRD-2", "20003"], "location_id": ["LOC-1", "1002", "LOC-3"],
            "movement_type": ["Opening Balance", "Purchase Receipt", "Sale"],
            "quantity_change": [27, 96, -3], "reference_type": ["INITIAL_LOAD", "RECEIPT", "ORDER"],
            "reference_id": ["INV-1", "REC-2", "ORD-3"], "unit_cost": [961.62, 1791.39, 62.34],
            "notes": ["Opening", "PO receipt", "Order movement"],
        }),
    }
    files = []
    for name, frame in frames.items():
        path = root / name
        frame.to_csv(path, index=False)
        files.append((name, str(path)))

    result = discover_dataset(files)
    roles = {p["file_name"]: {r["role"] for r in p["role_candidates"]} for p in result["files"]}
    top_roles = {p["file_name"]: (p["role_candidates"][0]["role"] if p["role_candidates"] else None) for p in result["files"]}
    assert "inventory" in roles["inventory.csv"]
    assert "orders" in roles["orders.csv"]
    assert "sales_line_items" in roles["order_items.csv"]
    assert "pricing" in roles["pricing_history.csv"]
    assert "products" in roles["products.csv"]
    assert "store_info" in roles["locations.csv"]
    assert "customers" in roles["customers.csv"]
    assert "suppliers" in roles["suppliers.csv"]
    assert "product_supplier" in roles["product_suppliers.csv"]
    expected_top_roles = {
        "inventory.csv": "inventory", "orders.csv": "orders",
        "order_items.csv": "sales_line_items", "pricing_history.csv": "pricing",
        "products.csv": "products", "locations.csv": "store_info",
        "customers.csv": "customers", "suppliers.csv": "suppliers",
        "product_suppliers.csv": "product_supplier", "promotions.csv": "promotions",
        "purchase_orders.csv": "purchase_orders", "purchase_order_items.csv": "purchase_order_items",
        "receipts.csv": "receipts", "returns.csv": "returns", "stock_movements.csv": "stock_movements",
    }
    for filename, expected_role in expected_top_roles.items():
        assert top_roles[filename] == expected_role, (filename, top_roles[filename], roles[filename])
    assert len(result["files"]) == 16
    assert len(result["relationships"]) < 30, "Relationship discovery should not flood the review with redundant cross-fact links."
    for relationship in result["relationships"]:
        assert relationship["left_column"].lower() not in {"unit_cost", "selling_price", "unit_price", "quantity", "line_total", "city", "state_province"}
        assert relationship["right_column"].lower() not in {"unit_cost", "selling_price", "unit_price", "quantity", "line_total", "city", "state_province"}
    for relationship in result["relationships"]:
        if relationship["shared_identifier_meaning"] == "product_id":
            assert "products.csv" in {relationship["left_file"], relationship["right_file"]}
    expected_operational_roles = {
        "promotions.csv": "promotions",
        "purchase_orders.csv": "purchase_orders",
        "purchase_order_items.csv": "purchase_order_items",
        "receipts.csv": "receipts",
        "returns.csv": "returns",
        "stock_movements.csv": "stock_movements",
    }
    for filename, expected_role in expected_operational_roles.items():
        assert expected_role in roles[filename], (filename, roles[filename])
    assert not roles["DATA_MANIFEST.csv"]  # UI defaults metadata-only files to preserved reference data

    by_file = {p["file_name"]: p for p in result["files"]}
    expected_fields = {
        "inventory.csv": {"product_id", "store_id", "current_stock", "unit_cost", "unit_price"},
        "orders.csv": {"invoice_id", "transaction_date", "customer_id", "store_id"},
        "order_items.csv": {"invoice_id", "product_id", "quantity_sold", "unit_price", "unit_cost", "revenue", "store_id"},
        "pricing_history.csv": {"product_id", "store_id", "transaction_date", "unit_price", "unit_cost"},
        "product_suppliers.csv": {"product_id", "supplier_id", "lead_time_days", "minimum_order_quantity", "boolean_flag"},
        "receipts.csv": {"supplier_id", "product_id", "store_id", "transaction_date", "received_quantity", "event_date", "delivery_status"},
        "stock_movements.csv": {"product_id", "store_id", "transaction_date", "movement_type", "quantity_change"},
        "returns.csv": {"product_id", "store_id", "transaction_date", "return_quantity", "return_reason", "boolean_flag"},
    }
    for filename, wanted in expected_fields.items():
        detected = {candidate["field"] for column in by_file[filename]["columns"] for candidate in column["candidate_meanings"]}
        assert wanted.issubset(detected), (filename, wanted - detected)

    def top_field(filename, source_column):
        column = next(c for c in by_file[filename]["columns"] if c["column_name"] == source_column)
        return column["candidate_meanings"][0]["field"]

    assert top_field("inventory.csv", "current_stock") == "current_stock"
    assert top_field("inventory.csv", "unit_cost") == "unit_cost"
    assert top_field("inventory.csv", "selling_price") == "unit_price"
    assert top_field("inventory.csv", "location_id") == "store_id"
    assert top_field("order_items.csv", "quantity") == "quantity_sold"
    assert top_field("order_items.csv", "line_total") == "revenue"
    assert top_field("order_items.csv", "unit_cost_at_sale") == "unit_cost"
    assert top_field("orders.csv", "order_date") == "transaction_date"
    assert "sales_history" not in roles["promotions.csv"]

    # Location identifiers should link; city-name coincidences must not become joins.
    pairs = {(r["left_file"], r["right_file"]) for r in result["relationships"]}
    assert any("inventory.csv" in pair and "locations.csv" in pair for pair in pairs)
    assert any("orders.csv" in pair and "order_items.csv" in pair for pair in pairs)
    assert any("order_items.csv" in pair and "products.csv" in pair for pair in pairs)
    assert any("customers.csv" in pair and "orders.csv" in pair for pair in pairs)
    assert any("product_suppliers.csv" in pair and "suppliers.csv" in pair for pair in pairs)
    assert not any("customers.csv" in pair and "locations.csv" in pair for pair in pairs)


def check_working_copy_is_cleaned_without_rewriting_original(root: Path):
    from api.data_discovery import read_discovery_file
    source = root / "dirty_values.csv"
    source.write_text('sku,city,stock\n"  PRD-001  ","  Pune   City ","1,200"\n', encoding="utf-8")
    original = source.read_bytes()
    cleaned = read_discovery_file(source)
    assert cleaned.iloc[0, 0] == "PRD-001"
    assert cleaned.iloc[0, 1] == "Pune City"
    assert source.read_bytes() == original


def check_mixed_location_ids_are_stable_and_not_dropped():
    from api.relationship_integration import _canonical_location_ids
    first = pd.Series(["LOC-IN-001", "1002", "LOC-IN-003"])
    second = pd.Series(["LOC-IN-001", "1002", "LOC-IN-003"])
    a = _canonical_location_ids(first)
    b = _canonical_location_ids(second)
    assert a.notna().all() and (a > 0).all()
    assert a.tolist() == b.tolist()
    assert len(set(a.tolist())) == 3


def check_iso_dates_are_not_reported_as_ambiguous():
    # The route module imports the application's password utility; provide a
    # tiny test-only stub so this focused parser test does not need auth deps.
    import sys, types
    if "pwdlib" not in sys.modules:
        pwdlib = types.ModuleType("pwdlib")
        class PasswordHash:
            @staticmethod
            def recommended():
                return PasswordHash()
        pwdlib.PasswordHash = PasswordHash
        sys.modules["pwdlib"] = pwdlib
    from api.discovery_routes import _parse_dates
    from api.relationship_integration import _parse_order_dates
    values = pd.Series(["2026-10-04", "2026-10-01", "2026-11-04"])
    parsed = _parse_dates(values, "auto")
    assert parsed.dt.strftime("%Y-%m-%d").tolist() == values.tolist()
    # Two damaged cells in a large export are excluded row-by-row rather than
    # aborting the whole upload or forcing a user to reinterpret ISO dates.
    partly_invalid = _parse_order_dates(pd.Series(["2026-10-04", "not-a-date", "2026-10-01", "2026-02-30"]))
    assert int(partly_invalid.notna().sum()) == 2
    assert int(partly_invalid.isna().sum()) == 2


def test_value_discovery_regression_suite():
    main()


if __name__ == "__main__":
    main()
