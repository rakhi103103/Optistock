"""Realistic 2-year demo dataset for OptiStock (Indian electronics accessories retailer).

    python tests/generate_demo_business.py [output_folder] [end_date YYYY-MM-DD]

Writes a folder of related CSV files that exercise every OptiStock module:

  sales_transactions.csv  daily sales lines per store/product (quantity, price, discount, revenue), incl. a few returns
  products.csv            product catalogue (ID, name, category, brand, cost, selling price, pack size)
  stores.csv              store / branch master
  inventory.csv           current stock snapshot per store/product
  suppliers.csv           supplier master
  product_suppliers.csv   which supplier supplies each product, lead time, minimum order quantity

Built-in behaviour: weekly pattern, Diwali/festive and year-end peaks, discount
uplift, slow growth, intermittent slow movers, one discontinued product with
stock left (dead stock), some low stock (stockout risk), some excess stock
(overstock), some products below the 25% target margin (pricing).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 2026

STORES = [
    ("ST-MUM-01", "OptiMart Andheri", "Mumbai", "Maharashtra", "Flagship", 1.35),
    ("ST-PUN-02", "OptiMart Kothrud", "Pune", "Maharashtra", "Standard", 1.00),
    ("ST-BLR-03", "OptiMart Koramangala", "Bengaluru", "Karnataka", "Flagship", 1.25),
    ("ST-DEL-04", "OptiMart Saket", "Delhi", "Delhi", "Standard", 1.10),
    ("ST-HYD-05", "OptiMart Madhapur", "Hyderabad", "Telangana", "Express", 0.70),
]

SUPPLIERS = [
    ("SUP-01", "Ambrane Distribution Pvt Ltd", "orders@ambrane-dist.example.in", "+91 22 4000 1001", "Mumbai"),
    ("SUP-02", "boAt Trade Partners", "supply@boat-partners.example.in", "+91 22 4000 1002", "Mumbai"),
    ("SUP-03", "Portronics Wholesale", "sales@portronics-wh.example.in", "+91 11 4000 1003", "Delhi"),
    ("SUP-04", "Mi Accessories India", "b2b@mi-acc.example.in", "+91 80 4000 1004", "Bengaluru"),
    ("SUP-05", "Zebronics Supply Co", "trade@zeb-supply.example.in", "+91 44 4000 1005", "Chennai"),
    ("SUP-06", "Generic Cables & Co", "hello@generic-cables.example.in", "+91 40 4000 1006", "Hyderabad"),
]

# name, category, brand, cost, price, base daily units (avg store), pack size, supplier, lead time, MOQ
PRODUCTS = [
    ("Ambrane Classic Portable Bluetooth Mini Speaker", "Speakers", "Ambrane", 520, 799, 1.6, 1, "SUP-01", 5, 10),
    ("Ambrane 10000mAh Power Bank PP-11", "Power Banks", "Ambrane", 610, 899, 3.2, 1, "SUP-01", 5, 20),
    ("Ambrane 20W Fast Charger", "Chargers", "Ambrane", 260, 449, 4.1, 1, "SUP-01", 5, 24),
    ("Ambrane USB-C Cable 1m", "Cables", "Ambrane", 90, 199, 7.5, 5, "SUP-01", 5, 50),
    ("boAt Rockerz 255 Pro+ Neckband", "Earphones", "boAt", 880, 1299, 3.8, 1, "SUP-02", 7, 20),
    ("boAt Airdopes 141 TWS", "Earphones", "boAt", 920, 1299, 4.6, 1, "SUP-02", 7, 20),
    ("boAt Stone 350 Speaker", "Speakers", "boAt", 1250, 1799, 1.4, 1, "SUP-02", 7, 10),
    ("boAt BassHeads 100 Wired", "Earphones", "boAt", 260, 399, 5.2, 1, "SUP-02", 7, 30),
    ("boAt Wave Lite Smartwatch", "Wearables", "boAt", 1150, 1499, 2.1, 1, "SUP-02", 7, 10),
    ("Portronics Konnect L USB-C Cable", "Cables", "Portronics", 110, 249, 6.0, 5, "SUP-03", 9, 50),
    ("Portronics Toad 23 Wireless Mouse", "Computer Accessories", "Portronics", 310, 499, 2.4, 1, "SUP-03", 9, 20),
    ("Portronics Adapto 20 Charger", "Chargers", "Portronics", 300, 449, 2.8, 1, "SUP-03", 9, 24),
    ("Portronics Power Plate 6 Extension", "Power Strips", "Portronics", 820, 999, 0.9, 1, "SUP-03", 9, 10),
    ("Portronics Kronos Smartwatch", "Wearables", "Portronics", 1550, 1999, 0.8, 1, "SUP-03", 9, 5),
    ("Mi 10000mAh Power Bank 3i", "Power Banks", "Mi", 820, 1099, 2.9, 1, "SUP-04", 6, 20),
    ("Mi 22.5W Charger", "Chargers", "Mi", 420, 599, 2.2, 1, "SUP-04", 6, 24),
    ("Mi Dual Driver Earphones", "Earphones", "Mi", 560, 799, 1.9, 1, "SUP-04", 6, 20),
    ("Mi Portable Bluetooth Speaker 16W", "Speakers", "Mi", 2150, 2799, 0.6, 1, "SUP-04", 6, 5),
    ("Mi Wireless Mouse Silent", "Computer Accessories", "Mi", 470, 699, 1.5, 1, "SUP-04", 6, 10),
    ("Zebronics Zeb-Transformer Keyboard Mouse Combo", "Computer Accessories", "Zebronics", 980, 1299, 0.9, 1, "SUP-05", 12, 10),
    ("Zebronics Zeb-Thunder Headphones", "Headphones", "Zebronics", 520, 699, 1.7, 1, "SUP-05", 12, 10),
    ("Zebronics Zeb-County Speaker", "Speakers", "Zebronics", 560, 749, 1.1, 1, "SUP-05", 12, 10),
    ("Zebronics 32GB Pen Drive", "Storage", "Zebronics", 210, 349, 3.3, 1, "SUP-05", 12, 25),
    ("Zebronics Laptop Cooling Pad", "Computer Accessories", "Zebronics", 690, 899, 0.5, 1, "SUP-05", 12, 5),
    ("Generic Micro USB Cable 1m", "Cables", "Generic", 45, 99, 8.0, 10, "SUP-06", 4, 100),
    ("Generic Phone Stand Aluminium", "Mobile Accessories", "Generic", 150, 299, 2.7, 1, "SUP-06", 4, 30),
    ("Generic Tempered Glass Universal", "Mobile Accessories", "Generic", 40, 149, 9.5, 10, "SUP-06", 4, 100),
    ("Generic Silicone Phone Cover", "Mobile Accessories", "Generic", 60, 199, 6.8, 10, "SUP-06", 4, 100),
    ("Generic OTG Adapter Type-C", "Cables", "Generic", 35, 79, 3.9, 10, "SUP-06", 4, 100),
    ("Generic Car Charger Dual USB", "Chargers", "Generic", 170, 249, 1.3, 1, "SUP-06", 4, 30),
    ("SanDisk Ultra 64GB microSD", "Storage", "SanDisk", 520, 649, 2.6, 1, "SUP-04", 6, 20),
    ("SanDisk 128GB Pen Drive", "Storage", "SanDisk", 760, 949, 1.2, 1, "SUP-04", 6, 10),
    ("JBL Go 3 Speaker", "Speakers", "JBL", 2350, 2999, 0.7, 1, "SUP-02", 7, 5),
    ("Realme Buds Wireless 3", "Earphones", "Realme", 1350, 1799, 1.6, 1, "SUP-03", 9, 10),
    ("Noise ColorFit Pulse Smartwatch", "Wearables", "Noise", 1100, 1499, 1.8, 1, "SUP-03", 9, 10),
    ("HP X1000 Wired Mouse", "Computer Accessories", "HP", 260, 399, 1.4, 1, "SUP-05", 12, 10),
    ("Ambrane Ring Light 10 inch", "Photography", "Ambrane", 640, 899, 0.4, 1, "SUP-01", 5, 5),
    ("Portronics Selfie Stick Tripod", "Photography", "Portronics", 390, 599, 0.6, 1, "SUP-03", 9, 10),
    ("Generic HDMI Cable 1.5m", "Cables", "Generic", 120, 249, 1.7, 5, "SUP-06", 4, 50),
    # Discontinued: stops selling ~4 months before the end, stock left on shelves.
    ("boAt Rockerz 330 (Old Model)", "Earphones", "boAt", 900, 1199, 1.5, 1, "SUP-02", 7, 10),
]
DISCONTINUED = "boAt Rockerz 330 (Old Model)"


def seasonality(day: pd.Timestamp) -> float:
    factor = 1.0
    factor *= {5: 1.25, 6: 1.35, 4: 1.05}.get(day.dayofweek, 1.0)          # Fri/Sat/Sun
    doy = day.dayofyear
    # Diwali / festive season (roughly mid Oct - mid Nov) and Big sale weeks
    if day.month == 10 and day.day >= 10 or day.month == 11 and day.day <= 15:
        factor *= 1.6
    if day.month == 12 and day.day >= 20 or day.month == 1 and day.day <= 2:
        factor *= 1.3
    if day.month in (6, 7, 8):                                               # monsoon dip
        factor *= 0.9
    if day.day <= 5:                                                         # salary days
        factor *= 1.1
    return factor * (1 + 0.03 * np.sin(2 * np.pi * doy / 365))


def build(end_date="2026-12-13", years=2):
    rng = np.random.default_rng(SEED)
    end = pd.Timestamp(end_date)
    start = end - pd.DateOffset(years=years) + pd.Timedelta(days=1)
    dates = pd.date_range(start, end, freq="D")
    n_days = len(dates)

    products = pd.DataFrame([
        {"product_id": f"SKU-{i + 1:04d}", "product_name": p[0], "category": p[1], "brand": p[2],
         "unit_cost": float(p[3]), "selling_price": float(p[4]), "pack_size": int(p[6])}
        for i, p in enumerate(PRODUCTS)
    ])
    meta = {f"SKU-{i + 1:04d}": p for i, p in enumerate(PRODUCTS)}
    discontinued_id = products.loc[products["product_name"] == DISCONTINUED, "product_id"].iloc[0]
    discontinue_from = end - pd.Timedelta(days=120)

    # Promotion calendar: ~6 random week-long promos per product, deeper in festive season.
    promo = {}
    for pid in products["product_id"]:
        days = set()
        for _ in range(6):
            s = int(rng.integers(0, n_days - 7))
            days.update(range(s, s + 7))
        promo[pid] = days

    rows = []
    for store_id, _, _, _, _, store_factor in STORES:
        for pid, p in meta.items():
            base = p[5] * store_factor * rng.uniform(0.8, 1.2)
            for i, day in enumerate(dates):
                if pid == discontinued_id and day >= discontinue_from:
                    continue
                trend = 1 + 0.12 * (i / n_days)                                 # gentle growth
                discount = 0.0
                if i in promo[pid]:
                    discount = 15.0 if (day.month in (10, 11)) else 10.0
                lam = base * trend * seasonality(day) * (1 + discount / 100 * 2.2)
                qty = int(rng.poisson(lam))
                if qty == 0:
                    continue  # no line on days without a sale
                price = round(p[4] * (1 - discount / 100), 2)
                rows.append((day.strftime("%Y-%m-%d"), store_id, pid, qty, price, discount, round(qty * price, 2)))
    sales = pd.DataFrame(rows, columns=["sale_date", "store_id", "product_id", "quantity_sold",
                                        "unit_price", "discount_pct", "net_amount"])
    # A few customer returns (negative quantity on the return date).
    returns = sales.sample(60, random_state=SEED).copy()
    returns["quantity_sold"] = -1
    returns["net_amount"] = -returns["unit_price"]
    sales = pd.concat([sales, returns], ignore_index=True).sort_values(["sale_date", "store_id", "product_id"])

    stores = pd.DataFrame([
        {"store_id": s[0], "store_name": s[1], "city": s[2], "state": s[3], "store_type": s[4]} for s in STORES
    ])

    # Current stock snapshot, relative to each item's recent demand.
    recent = sales[pd.to_datetime(sales["sale_date"]) > end - pd.Timedelta(days=28)]
    recent_daily = recent.groupby(["store_id", "product_id"])["quantity_sold"].sum() / 28
    inv_rows = []
    for store_id, *_ in STORES:
        for pid in products["product_id"]:
            daily = float(recent_daily.get((store_id, pid), 0.0))
            roll = rng.random()
            if pid == discontinued_id:
                cover_days = None
                stock = int(rng.integers(18, 40))                                  # dead stock
            else:
                cover_days = (rng.uniform(1, 6) if roll < 0.18                       # stockout risk
                              else rng.uniform(45, 90) if roll > 0.88               # overstock
                              else rng.uniform(12, 30))
                stock = int(round(daily * cover_days))
            inv_rows.append({"product_id": pid, "store_id": store_id, "current_stock": stock,
                             "snapshot_date": end.strftime("%Y-%m-%d")})
    inventory = pd.DataFrame(inv_rows)

    suppliers = pd.DataFrame([
        {"supplier_id": s[0], "supplier_name": s[1], "email": s[2], "phone": s[3], "city": s[4]} for s in SUPPLIERS
    ])
    links = pd.DataFrame([
        {"product_supplier_id": f"PS-{i + 1:04d}", "product_id": pid, "supplier_id": p[7],
         "lead_time_days": int(p[8]), "minimum_order_quantity": int(p[9]), "is_primary_supplier": True}
        for i, (pid, p) in enumerate(meta.items())
    ])

    return {
        "sales_transactions.csv": sales,
        "products.csv": products,
        "stores.csv": stores,
        "inventory.csv": inventory,
        "suppliers.csv": suppliers,
        "product_suppliers.csv": links,
    }


def write(folder: Path, end_date="2026-12-13"):
    folder.mkdir(parents=True, exist_ok=True)
    files = build(end_date)
    for name, frame in files.items():
        frame.to_csv(folder / name, index=False)
    return files


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "sample_data" / "optistock_demo_business"
    end = sys.argv[2] if len(sys.argv) > 2 else "2026-12-13"
    files = write(out, end)
    for name, frame in files.items():
        print(f"{name:26s} {len(frame):>8,} rows  {list(frame.columns)}")
    print("Written to", out)
