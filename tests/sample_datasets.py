"""Synthetic business datasets with deliberately different schemas.

None of these use the Favorita column names except the 'favorita_like'
set, which checks that the legacy shape still works as an ordinary upload.
Run directly to write them to tests/sample_data/ for manual UI testing:

    python tests/sample_datasets.py
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

RNG_SEED = 7


def _demand(rng, base, day):
    weekly = 1.35 if day.dayofweek >= 5 else 1.0
    return rng.poisson(base * weekly)


def retail_single_file(days=130):
    """One flat export: text outlet codes, SKU, quantity, prices, on-hand, DD/MM/YYYY dates, returns."""
    rng = np.random.default_rng(RNG_SEED)
    dates = pd.date_range("2026-03-01", periods=days, freq="D")
    rows = []
    outlets = ["OUT-MUM-01", "OUT-PUN-02", "OUT-BLR-03"]
    for outlet in outlets:
        for sku in range(1, 19):
            base = rng.uniform(0.2, 9)
            price = round(rng.uniform(40, 400), 2)
            cost = round(price * rng.uniform(0.55, 0.92), 2)
            on_hand = int(rng.integers(0, 260))
            for day in dates:
                qty = _demand(rng, base, day)
                if qty == 0:
                    continue  # transactional export: no row on zero-sale days
                rows.append({
                    "Txn Date": day.strftime("%d/%m/%Y"),
                    "Outlet Code": outlet,
                    "Item SKU": f"SKU{sku:03d}",
                    "Qty Sold": int(qty),
                    "Unit Selling Price": price,
                    "Unit Cost": cost,
                    "On Hand": on_hand,
                })
    # A slow mover that stopped selling 50 days before the end but still has stock.
    for day in dates[:days - 50]:
        if day.day % 3 == 0:
            rows.append({"Txn Date": day.strftime("%d/%m/%Y"), "Outlet Code": "OUT-MUM-01", "Item SKU": "SKU099",
                         "Qty Sold": 1, "Unit Selling Price": 99.0, "Unit Cost": 60.0, "On Hand": 75})
    frame = pd.DataFrame(rows)
    # A few customer returns recorded as negative quantities.
    returns = frame.sample(6, random_state=1).copy()
    returns["Qty Sold"] = -1
    frame = pd.concat([frame, returns], ignore_index=True).sort_values("Txn Date", kind="stable")
    return {"pos_export.csv": frame}


def normalized_tables(days=120):
    """Order headers, order lines, catalogue, stock, suppliers and links with unusual headings."""
    rng = np.random.default_rng(RNG_SEED + 1)
    dates = pd.date_range("2026-02-01", periods=days, freq="D")
    branches = ["BR-NORTH", "BR-SOUTH"]
    products = pd.DataFrame({
        "product_id": [f"P-{i:04d}" for i in range(1, 31)],
        "product_name": [f"Product {i}" for i in range(1, 31)],
        "category": [["Grocery", "Dairy", "Snacks", "Beverages"][i % 4] for i in range(30)],
        "cost_price": np.round(rng.uniform(20, 300, 30), 2),
    })
    products["selling_price"] = np.round(products["cost_price"] * rng.uniform(1.05, 1.6, 30), 2)
    orders, lines = [], []
    order_no = 1000
    base = {pid: rng.uniform(0.3, 6) for pid in products["product_id"]}
    for day in dates:
        for branch in branches:
            for _ in range(int(rng.integers(4, 9))):
                order_no += 1
                orders.append({"order_id": f"ORD{order_no}", "order_date": day.strftime("%Y-%m-%d"),
                               "customer_id": f"C{int(rng.integers(1, 200)):04d}", "location_id": branch})
                for pid in rng.choice(products["product_id"], size=int(rng.integers(1, 4)), replace=False):
                    qty = max(1, _demand(rng, base[pid] / 3, day))
                    price = float(products.loc[products["product_id"] == pid, "selling_price"].iloc[0])
                    lines.append({"order_item_id": f"L{len(lines) + 1:06d}", "order_id": f"ORD{order_no}",
                                  "product_id": pid, "quantity": int(qty), "unit_price": price})
    stock = pd.DataFrame([
        {"inventory_id": f"INV{i:04d}", "product_id": pid, "location_id": branch, "current_stock": int(rng.integers(0, 150))}
        for i, (pid, branch) in enumerate((p, b) for p in products["product_id"] for b in branches)
    ])
    suppliers = pd.DataFrame({
        "supplier_id": ["SUP-A", "SUP-B", "SUP-C"],
        "supplier_name": ["Asha Traders", "Bharat Foods", "Coastal Supply"],
        "email": ["asha@example.in", "bharat@example.in", "coastal@example.in"],
    })
    links = pd.DataFrame({
        "product_supplier_id": [f"PS{i:03d}" for i in range(30)],
        "product_id": products["product_id"],
        "supplier_id": [["SUP-A", "SUP-B", "SUP-C"][i % 3] for i in range(30)],
        "lead_time_days": [[3, 5, 9][i % 3] for i in range(30)],
        "minimum_order_quantity": [[10, 24, 6][i % 3] for i in range(30)],
    })
    return {
        "orders.csv": pd.DataFrame(orders),
        "order_items.csv": pd.DataFrame(lines),
        "products.csv": products,
        "inventory.csv": stock,
        "suppliers.csv": suppliers,
        "product_suppliers.csv": links,
    }


def revenue_only(days=100):
    """Only money values: forecasting is allowed on revenue, stock maths is not."""
    rng = np.random.default_rng(RNG_SEED + 2)
    dates = pd.date_range("2026-01-05", periods=days, freq="D")
    rows = []
    for store in (1, 2):
        for item in ("Tea", "Coffee", "Sugar", "Rice", "Atta"):
            base = rng.uniform(500, 4000)
            for day in dates:
                rows.append({"sale_date": day.strftime("%Y-%m-%d"), "store_id": store, "product_name": item,
                             "revenue": round(float(rng.normal(base, base * 0.2)), 2)})
    return {"daily_revenue.csv": pd.DataFrame(rows)}


def favorita_like(days=90):
    rng = np.random.default_rng(RNG_SEED + 3)
    dates = pd.date_range("2017-05-01", periods=days, freq="D")
    rows = []
    for store in range(1, 4):
        for index, family in enumerate(["GROCERY I", "BEVERAGES", "PRODUCE", "DAIRY", "BREAD/BAKERY"]):
            base = (index + 1) * 12 + store * 3
            for day in dates:
                rows.append((len(rows), day.strftime("%Y-%m-%d"), store, family,
                             float(_demand(rng, base, day)), int(rng.integers(0, 3))))
    return {"train.csv": pd.DataFrame(rows, columns=["id", "date", "store_nbr", "family", "sales", "onpromotion"])}


def inventory_only():
    return {"stock_snapshot.csv": pd.DataFrame({
        "product_id": [f"X-{i}" for i in range(1, 11)] * 2,
        "location_id": ["W1"] * 10 + ["W2"] * 10,
        "current_stock": list(range(5, 105, 5)),
        "unit_cost": [10.0] * 20,
        "selling_price": [12.0] * 20,
    })}


def weekly_sales():
    dates = pd.date_range("2025-01-06", periods=40, freq="7D")
    return {"weekly.csv": pd.DataFrame({
        "week_start": np.repeat(dates.strftime("%Y-%m-%d"), 3),
        "store_id": [1, 1, 1] * 40,
        "product_name": ["A", "B", "C"] * 40,
        "quantity": np.arange(120) % 17 + 3,
    })}


ALL = {
    "retail_single_file": retail_single_file,
    "normalized_tables": normalized_tables,
    "revenue_only": revenue_only,
    "favorita_like": favorita_like,
    "inventory_only": inventory_only,
    "weekly_sales": weekly_sales,
}


def write_all(root: Path):
    for name, builder in ALL.items():
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        for file_name, frame in builder().items():
            frame.to_csv(folder / file_name, index=False)


if __name__ == "__main__":
    target = Path(__file__).resolve().parent / "sample_data"
    write_all(target)
    print("Wrote sample datasets to", target)
