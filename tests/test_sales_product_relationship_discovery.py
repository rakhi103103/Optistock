import pandas as pd

from api.data_discovery import discover_dataset


def test_sales_line_product_fk_is_offered_even_with_competing_table_roles(tmp_path):
    # Mirrors the mixed identifier format in the uploaded OptiStock sample:
    # alphanumeric product IDs mixed with numeric-looking IDs, repeated in
    # sales lines and unique in the product master.
    product_ids = [f"PRD-IN-{i:04d}" for i in range(1, 121)]
    product_ids[2] = "20003"
    product_ids[18] = "20019"
    products = pd.DataFrame({
        "product_id": product_ids,
        "item_code": [f"SKU-IN-{i:05d}" for i in range(1, 121)],
        "barcode": [8900000000000 + i for i in range(120)],
        "product_name": [f"Product {i}" for i in range(120)],
        "brand": ["Brand A"] * 120,
        "category": ["Grocery"] * 120,
        "product_family": ["Food"] * 120,
        "subcategory": ["Food standard"] * 120,
        "unit_of_measure": ["PCS"] * 120,
        "pack_size": [1] * 120,
        "unit_cost": [10.0] * 120,
        "standard_selling_price": [15.0] * 120,
        "tax_rate": [0.05] * 120,
        "currency": ["INR"] * 120,
        "reorder_point": [5] * 120,
        "target_stock_days": [30] * 120,
        "shelf_life_days": [365] * 120,
        "perishable": [False] * 120,
        "active_status": ["Active"] * 120,
    })
    line_product_ids = (product_ids * 4)[:480]
    order_items = pd.DataFrame({
        "order_item_id": [f"OI-{i:07d}" for i in range(1, 481)],
        "order_id": [f"ORD-{i // 2:06d}" for i in range(1, 481)],
        "product_id": line_product_ids,
        "quantity": [1] * 480,
        "unit_price": [15.0] * 480,
        "unit_cost_at_sale": [10.0] * 480,
        "discount_amount": [0.0] * 480,
        "tax_amount": [0.75] * 480,
        "line_total": [15.75] * 480,
        "currency": ["INR"] * 480,
        "location_id": ["LOC-IN-001"] * 480,
    })

    products_path = tmp_path / "products.csv"
    lines_path = tmp_path / "order_items.csv"
    products.to_csv(products_path, index=False)
    order_items.to_csv(lines_path, index=False)

    result = discover_dataset([
        ("products.csv", str(products_path)),
        ("order_items.csv", str(lines_path)),
    ])

    matches = [
        rel for rel in result["relationships"]
        if {rel["left_file"], rel["right_file"]} == {"products.csv", "order_items.csv"}
        and rel.get("shared_identifier_meaning") == "product_id"
    ]
    assert len(matches) == 1
    candidate = matches[0]
    assert candidate["possible_cardinality"] in {"one_to_many_possible", "many_to_one_possible"}
    assert min(candidate["left_value_coverage"], candidate["right_value_coverage"]) == 1.0
    assert candidate["shared_distinct_values"] == len(set(product_ids))
    assert candidate["status"] == "review_required"
