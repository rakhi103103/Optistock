"""Two-year Indian supermarket chain dataset for OptiStock.

    python tests/generate_supermarket.py [output_folder] [end_date YYYY-MM-DD | days_ago]

Examples:
    python tests/generate_supermarket.py                         # ends yesterday
    python tests/generate_supermarket.py out/supermarket_10d 10  # ends 10 days ago

Files (upload all of them together on the Upload page):

  sales_transactions.csv  one row per store/product/day with sales (no row = no sale), quantity,
                          unit price, discount %, net amount; a few returns as negative quantities
  products.csv            SKU, name, category, brand, unit of measure, cost, MRP/selling price,
                          pack size, shelf life, perishable flag
  stores.csv              store master (code, name, city, state, format)
  inventory.csv           current stock per store/product (as of the last sales day)
  suppliers.csv           supplier master
  product_suppliers.csv   supplier per product, lead time, minimum order quantity, primary flag

Behaviour built into the numbers: weekly cycle (weekend peak), month-start salary
spend, Diwali / Holi / Christmas-New Year peaks, monsoon dip for some categories,
summer peaks for beverages and ice cream, price inflation, promotions with uplift,
slow growth, a discontinued product (dead stock), new products launched during
the period, low-stock (stockout risk) and over-stocked items, and some products
below the 25 % target margin (pricing).
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20261214

STORES = [
    ("SM-MUM-01", "FreshKart Andheri West", "Mumbai", "Maharashtra", "Hypermarket", 1.45),
    ("SM-THN-02", "FreshKart Thane", "Thane", "Maharashtra", "Supermarket", 1.10),
    ("SM-PUN-03", "FreshKart Baner", "Pune", "Maharashtra", "Supermarket", 1.00),
    ("SM-BLR-04", "FreshKart Indiranagar", "Bengaluru", "Karnataka", "Hypermarket", 1.30),
    ("SM-HYD-05", "FreshKart Kondapur", "Hyderabad", "Telangana", "Express", 0.65),
]

SUPPLIERS = [
    ("VEN-01", "Amul Distributors West", "orders@amul-west.example.in", "+91 22 4100 2001", "Mumbai", 2),
    ("VEN-02", "HUL Trade Partners", "supply@hul-trade.example.in", "+91 22 4100 2002", "Mumbai", 5),
    ("VEN-03", "ITC Foods Wholesale", "b2b@itc-foods.example.in", "+91 80 4100 2003", "Bengaluru", 6),
    ("VEN-04", "Nestle India Supply", "trade@nestle-supply.example.in", "+91 124 4100 2004", "Gurugram", 7),
    ("VEN-05", "Fresh Farms Produce Co", "hello@freshfarms.example.in", "+91 20 4100 2005", "Pune", 1),
    ("VEN-06", "Daily Bread Bakers", "orders@dailybread.example.in", "+91 22 4100 2006", "Mumbai", 1),
    ("VEN-07", "Coca-Cola Bottlers India", "sales@ccbi.example.in", "+91 40 4100 2007", "Hyderabad", 4),
    ("VEN-08", "P&G Household Supply", "supply@pg-house.example.in", "+91 22 4100 2008", "Mumbai", 8),
    ("VEN-09", "Tata Consumer Distribution", "b2b@tata-consumer.example.in", "+91 22 4100 2009", "Mumbai", 5),
    ("VEN-10", "Frozen Express Logistics", "cold@frozenexpress.example.in", "+91 80 4100 2010", "Bengaluru", 3),
]

# name, category, brand, unit, cost, price, base units/day (average store), pack, shelf life days, perishable, supplier, MOQ
PRODUCTS = [
    ("Amul Taaza Toned Milk 500ml", "Dairy", "Amul", "pouch", 26, 28, 95, 12, 3, True, "VEN-01", 120),
    ("Amul Gold Full Cream Milk 1L", "Dairy", "Amul", "pouch", 62, 68, 40, 12, 3, True, "VEN-01", 60),
    ("Amul Butter 100g", "Dairy", "Amul", "pack", 52, 58, 22, 20, 180, True, "VEN-01", 40),
    ("Amul Masti Dahi 400g", "Dairy", "Amul", "cup", 31, 35, 30, 12, 10, True, "VEN-01", 48),
    ("Amul Fresh Paneer 200g", "Dairy", "Amul", "pack", 79, 90, 16, 10, 7, True, "VEN-01", 30),
    ("Mother Dairy Cheese Slices 200g", "Dairy", "Mother Dairy", "pack", 112, 135, 7, 10, 90, True, "VEN-01", 20),
    ("Tomato Local 1kg", "Fruits & Vegetables", "Farm Fresh", "kg", 24, 36, 48, 1, 5, True, "VEN-05", 50),
    ("Onion Nashik 1kg", "Fruits & Vegetables", "Farm Fresh", "kg", 28, 40, 55, 1, 20, True, "VEN-05", 60),
    ("Potato 1kg", "Fruits & Vegetables", "Farm Fresh", "kg", 22, 32, 50, 1, 25, True, "VEN-05", 60),
    ("Banana Robusta 1 dozen", "Fruits & Vegetables", "Farm Fresh", "dozen", 42, 60, 30, 1, 4, True, "VEN-05", 30),
    ("Apple Shimla 1kg", "Fruits & Vegetables", "Farm Fresh", "kg", 130, 180, 14, 1, 21, True, "VEN-05", 20),
    ("Coriander Bunch", "Fruits & Vegetables", "Farm Fresh", "bunch", 6, 10, 38, 1, 3, True, "VEN-05", 40),
    ("Green Chilli 250g", "Fruits & Vegetables", "Farm Fresh", "pack", 12, 20, 26, 1, 6, True, "VEN-05", 30),
    ("Britannia Bread White 400g", "Bakery", "Britannia", "loaf", 36, 45, 34, 10, 5, True, "VEN-06", 40),
    ("Britannia Brown Bread 400g", "Bakery", "Britannia", "loaf", 42, 55, 12, 10, 5, True, "VEN-06", 20),
    ("Pav 6 pcs", "Bakery", "Daily Bread", "pack", 18, 25, 28, 12, 3, True, "VEN-06", 36),
    ("Britannia Fruit Cake 250g", "Bakery", "Britannia", "pack", 48, 65, 6, 24, 60, False, "VEN-06", 24),
    ("Aashirvaad Atta 5kg", "Staples", "Aashirvaad", "bag", 228, 265, 14, 4, 120, False, "VEN-03", 20),
    ("India Gate Basmati Rice 5kg", "Staples", "India Gate", "bag", 520, 599, 6, 4, 365, False, "VEN-09", 10),
    ("Daawat Rozana Rice 5kg", "Staples", "Daawat", "bag", 340, 395, 7, 4, 365, False, "VEN-09", 10),
    ("Tata Salt 1kg", "Staples", "Tata", "pack", 24, 28, 30, 20, 720, False, "VEN-09", 60),
    ("Fortune Sunflower Oil 1L", "Staples", "Fortune", "pouch", 128, 145, 19, 12, 270, False, "VEN-03", 24),
    ("Tata Sampann Toor Dal 1kg", "Staples", "Tata", "pack", 148, 175, 11, 10, 270, False, "VEN-09", 20),
    ("Madhur Sugar 1kg", "Staples", "Madhur", "pack", 44, 50, 21, 20, 720, False, "VEN-09", 40),
    ("Tata Tea Gold 500g", "Beverages", "Tata Tea", "pack", 250, 299, 9, 12, 365, False, "VEN-09", 24),
    ("Nescafe Classic 100g", "Beverages", "Nescafe", "jar", 285, 340, 6, 12, 540, False, "VEN-04", 12),
    ("Coca-Cola 750ml", "Beverages", "Coca-Cola", "bottle", 36, 45, 24, 24, 180, False, "VEN-07", 48),
    ("Thums Up 2L", "Beverages", "Thums Up", "bottle", 78, 99, 14, 9, 180, False, "VEN-07", 18),
    ("Kinley Water 1L", "Beverages", "Kinley", "bottle", 13, 20, 42, 12, 365, False, "VEN-07", 72),
    ("Real Mixed Fruit Juice 1L", "Beverages", "Real", "pack", 95, 120, 9, 12, 180, False, "VEN-03", 24),
    ("Red Bull 250ml", "Beverages", "Red Bull", "can", 98, 125, 6, 24, 365, False, "VEN-07", 24),
    ("Maggi 2-Minute Noodles 70g", "Snacks & Packaged Food", "Maggi", "pack", 11, 14, 70, 48, 270, False, "VEN-04", 96),
    ("Lay's Classic Salted 52g", "Snacks & Packaged Food", "Lay's", "pack", 15, 20, 45, 36, 120, False, "VEN-03", 72),
    ("Haldiram's Aloo Bhujia 400g", "Snacks & Packaged Food", "Haldiram's", "pack", 82, 105, 12, 20, 180, False, "VEN-03", 20),
    ("Parle-G Biscuits 800g", "Snacks & Packaged Food", "Parle", "pack", 78, 90, 16, 12, 270, False, "VEN-03", 24),
    ("Britannia Good Day Cashew 200g", "Snacks & Packaged Food", "Britannia", "pack", 34, 45, 20, 24, 180, False, "VEN-06", 48),
    ("Kissan Mixed Fruit Jam 500g", "Snacks & Packaged Food", "Kissan", "jar", 145, 175, 5, 12, 365, False, "VEN-02", 12),
    ("Kellogg's Corn Flakes 475g", "Snacks & Packaged Food", "Kellogg's", "box", 168, 199, 6, 12, 270, False, "VEN-03", 12),
    ("Cadbury Dairy Milk 50g", "Snacks & Packaged Food", "Cadbury", "bar", 38, 50, 28, 36, 270, False, "VEN-04", 72),
    ("Kwality Walls Vanilla Tub 700ml", "Frozen", "Kwality Walls", "tub", 175, 220, 7, 6, 180, True, "VEN-10", 12),
    ("McCain French Fries 420g", "Frozen", "McCain", "pack", 105, 135, 6, 12, 270, True, "VEN-10", 12),
    ("Sumeru Frozen Green Peas 500g", "Frozen", "Sumeru", "pack", 75, 99, 8, 12, 365, True, "VEN-10", 24),
    ("Amul Vanilla Ice Cream Cone", "Frozen", "Amul", "piece", 28, 40, 18, 24, 180, True, "VEN-01", 48),
    ("Surf Excel Easy Wash 1kg", "Household", "Surf Excel", "pack", 118, 140, 10, 12, 720, False, "VEN-02", 24),
    ("Vim Dishwash Bar 300g", "Household", "Vim", "bar", 24, 30, 20, 24, 720, False, "VEN-02", 48),
    ("Harpic Toilet Cleaner 1L", "Household", "Harpic", "bottle", 165, 199, 7, 12, 720, False, "VEN-08", 12),
    ("Lizol Floor Cleaner 975ml", "Household", "Lizol", "bottle", 195, 229, 6, 12, 720, False, "VEN-08", 12),
    ("Good Knight Gold Flash Refill", "Household", "Good Knight", "pack", 72, 85, 8, 24, 720, False, "VEN-02", 24),
    ("Ariel Matic Front Load 1kg", "Household", "Ariel", "pack", 255, 299, 4, 6, 720, False, "VEN-08", 6),
    ("Colgate Strong Teeth 200g", "Personal Care", "Colgate", "tube", 98, 120, 13, 24, 720, False, "VEN-08", 24),
    ("Dove Cream Beauty Soap 100g", "Personal Care", "Dove", "bar", 52, 65, 14, 24, 720, False, "VEN-02", 48),
    ("Clinic Plus Shampoo 340ml", "Personal Care", "Clinic Plus", "bottle", 175, 210, 6, 12, 720, False, "VEN-02", 12),
    ("Dettol Handwash 200ml", "Personal Care", "Dettol", "bottle", 84, 99, 9, 24, 720, False, "VEN-08", 24),
    ("Whisper Ultra Clean XL 15s", "Personal Care", "Whisper", "pack", 175, 199, 7, 12, 720, False, "VEN-08", 12),
    ("Gillette Guard Razor", "Personal Care", "Gillette", "piece", 42, 50, 4, 24, 720, False, "VEN-08", 24),
    ("Eggs Farm Fresh 6 pcs", "Eggs & Meat", "Farm Fresh", "tray", 38, 48, 36, 1, 10, True, "VEN-05", 40),
    ("Eggs Farm Fresh 30 pcs", "Eggs & Meat", "Farm Fresh", "tray", 175, 210, 7, 1, 10, True, "VEN-05", 10),
    ("Chicken Curry Cut 500g", "Eggs & Meat", "Licious", "pack", 165, 199, 9, 1, 2, True, "VEN-10", 10),
    # Festive / seasonal heavy items
    ("Haldiram's Soan Papdi 500g", "Sweets & Festive", "Haldiram's", "box", 120, 160, 3, 12, 180, False, "VEN-03", 12),
    ("Cadbury Celebrations Gift Pack", "Sweets & Festive", "Cadbury", "box", 255, 299, 2, 12, 270, False, "VEN-04", 6),
    ("Dry Fruit Mix 500g", "Sweets & Festive", "Happilo", "pack", 420, 499, 2.5, 6, 180, False, "VEN-09", 6),
    ("Holi Herbal Colours 4-pack", "Sweets & Festive", "Generic", "pack", 85, 120, 0.2, 12, 365, False, "VEN-02", 24),
    # Low-margin key value items (pricing recommendations)
    ("Amul Toned Milk 1L Tetra", "Dairy", "Amul", "pack", 66, 70, 12, 12, 120, True, "VEN-01", 24),
    ("Fortune Mustard Oil 1L", "Staples", "Fortune", "bottle", 158, 165, 7, 12, 270, False, "VEN-03", 12),
    ("Sunfeast Dark Fantasy 75g", "Snacks & Packaged Food", "Sunfeast", "pack", 37, 40, 15, 24, 180, False, "VEN-03", 48),
    # Discontinued (stops selling ~150 days before the end, stock remains)
    ("Old Pack Tea Premium 250g", "Beverages", "Generic", "pack", 95, 130, 5, 12, 365, False, "VEN-09", 12),
    # Launched part-way through (shorter history)
    ("Amul High Protein Lassi 200ml", "Dairy", "Amul", "bottle", 22, 30, 14, 24, 30, True, "VEN-01", 48),
    ("Epigamia Greek Yogurt 90g", "Dairy", "Epigamia", "cup", 38, 50, 8, 12, 21, True, "VEN-01", 24),
]
DISCONTINUED = "Old Pack Tea Premium 250g"
LAUNCHED = {"Amul High Protein Lassi 200ml": 240, "Epigamia Greek Yogurt 90g": 120}  # days before end


def _festival_windows(years):
    """Approximate festive peaks (date ranges) for the covered years."""
    diwali = {2024: date(2024, 11, 1), 2025: date(2025, 10, 21), 2026: date(2026, 11, 8), 2027: date(2027, 10, 29)}
    holi = {2024: date(2024, 3, 25), 2025: date(2025, 3, 14), 2026: date(2026, 3, 4), 2027: date(2027, 3, 22)}
    windows = []
    for y in years:
        if y in diwali:
            windows.append(("diwali", diwali[y] - timedelta(days=12), diwali[y] + timedelta(days=2)))
        if y in holi:
            windows.append(("holi", holi[y] - timedelta(days=5), holi[y]))
        windows.append(("yearend", date(y, 12, 22), date(y, 12, 31)))
        windows.append(("newyear", date(y, 1, 1), date(y, 1, 2)))
    return windows


def _category_factor(category, name, day, festival):
    month = day.month
    f = 1.0
    if category == "Beverages" and month in (4, 5, 6):
        f *= 1.45
    if category == "Frozen":
        f *= {3: 1.3, 4: 1.7, 5: 1.9, 6: 1.4}.get(month, 0.85 if month in (12, 1) else 1.0)
    if category == "Fruits & Vegetables" and month in (7, 8):
        f *= 0.9
    if category in ("Household", "Personal Care") and day.day <= 7:
        f *= 1.25  # monthly stock-up after salary
    if festival == "diwali":
        f *= {"Sweets & Festive": 6.0, "Snacks & Packaged Food": 1.5, "Staples": 1.35, "Household": 1.4,
              "Dairy": 1.2}.get(category, 1.15)
    if festival == "holi":
        f *= {"Sweets & Festive": 3.0, "Beverages": 1.3, "Snacks & Packaged Food": 1.2}.get(category, 1.05)
        if name.startswith("Holi"):
            f *= 60
    if festival in ("yearend", "newyear"):
        f *= {"Beverages": 1.5, "Snacks & Packaged Food": 1.35, "Sweets & Festive": 2.0, "Bakery": 1.4}.get(category, 1.1)
    return f


def build(end_date=None, years=2):
    rng = np.random.default_rng(SEED)
    end = pd.Timestamp(end_date) if end_date else pd.Timestamp(date.today() - timedelta(days=1))
    start = end - pd.DateOffset(years=years) + pd.Timedelta(days=1)
    dates = pd.date_range(start, end, freq="D")
    n = len(dates)
    windows = _festival_windows(range(start.year, end.year + 1))
    festival_of = {}
    for label, a, b in windows:
        for d in pd.date_range(a, b):
            festival_of[d.normalize()] = label
    weekday = np.array([0.92, 0.88, 0.9, 0.95, 1.08, 1.32, 1.25])

    products = pd.DataFrame([
        {"sku": f"FK{i + 1:05d}", "product_name": p[0], "category": p[1], "brand": p[2], "unit_of_measure": p[3],
         "unit_cost": float(p[4]), "mrp": float(p[5]), "pack_size": int(p[7]), "shelf_life_days": int(p[8]),
         "perishable": "Yes" if p[9] else "No"}
        for i, p in enumerate(PRODUCTS)
    ])
    meta = {f"FK{i + 1:05d}": p for i, p in enumerate(PRODUCTS)}

    rows = []
    inflation_per_day = 0.06 / 365  # ~6 % a year
    for store_code, _, _, _, store_format, store_factor in STORES:
        for sku, p in meta.items():
            name, category = p[0], p[1]
            base = p[6] * store_factor * rng.uniform(0.85, 1.15)
            if store_format == "Express" and category in ("Staples", "Household"):
                base *= 0.6
            promo_days = set()
            for _ in range(10):
                s0 = int(rng.integers(0, max(1, n - 7)))
                promo_days.update(range(s0, s0 + int(rng.integers(3, 8))))
            for i, day in enumerate(dates):
                if name == DISCONTINUED and i >= n - 150:
                    continue
                if name in LAUNCHED and i < n - LAUNCHED[name]:
                    continue
                festival = festival_of.get(day.normalize())
                discount = 0.0
                if i in promo_days:
                    discount = float(rng.choice([5, 10, 15, 20]))
                if festival == "diwali" and category in ("Sweets & Festive", "Snacks & Packaged Food"):
                    discount = max(discount, 10.0)
                trend = 1 + 0.10 * i / n
                lam = (base * trend * weekday[day.dayofweek] * _category_factor(category, name, day, festival)
                       * (1.08 if day.day <= 5 else 1.0) * (1 + discount / 100 * 2.5))
                lam *= float(np.exp(rng.normal(0, 0.12)))  # day-to-day noise beyond Poisson
                qty = int(rng.poisson(lam))
                if qty <= 0:
                    continue
                price = round(p[5] * (1 + inflation_per_day * i) * (1 - discount / 100), 2)
                rows.append((day.strftime("%Y-%m-%d"), store_code, sku, qty, price, discount, round(qty * price, 2)))
    sales = pd.DataFrame(rows, columns=["bill_date", "store_code", "sku", "qty_sold", "selling_price",
                                        "discount_pct", "net_sales"])
    returns = sales.sample(120, random_state=SEED).copy()
    returns["qty_sold"] = -1
    returns["net_sales"] = -returns["selling_price"]
    sales = pd.concat([sales, returns], ignore_index=True).sort_values(["bill_date", "store_code", "sku"]).reset_index(drop=True)

    # Current prices include the inflation over the period.
    products["mrp"] = (products["mrp"] * (1 + inflation_per_day * n)).round(2)
    products["unit_cost"] = (products["unit_cost"] * (1 + inflation_per_day * n)).round(2)

    stores = pd.DataFrame([
        {"store_code": s[0], "store_name": s[1], "city": s[2], "state": s[3], "store_format": s[4]} for s in STORES
    ])

    recent = sales[pd.to_datetime(sales["bill_date"]) > end - pd.Timedelta(days=28)]
    daily = recent.groupby(["store_code", "sku"])["qty_sold"].sum() / 28
    inventory_rows = []
    for store_code, *_ in STORES:
        for sku, p in meta.items():
            d = float(daily.get((store_code, sku), 0.0))
            roll = rng.random()
            if p[0] == DISCONTINUED:
                stock = int(rng.integers(20, 45))
            elif roll < 0.15:
                stock = int(round(d * rng.uniform(0.5, 4)))       # stockout risk
            elif roll > 0.90:
                stock = int(round(d * rng.uniform(45, 80))) + 5   # overstock
            else:
                stock = int(round(d * rng.uniform(8, 25)))
            inventory_rows.append({"sku": sku, "store_code": store_code, "on_hand_qty": stock,
                                   "last_counted": end.strftime("%Y-%m-%d")})
    inventory = pd.DataFrame(inventory_rows)

    suppliers = pd.DataFrame([
        {"vendor_code": s[0], "vendor_name": s[1], "email": s[2], "phone": s[3], "city": s[4]} for s in SUPPLIERS
    ])
    lead = {s[0]: s[5] for s in SUPPLIERS}
    links = pd.DataFrame([
        {"link_id": f"VL-{i + 1:04d}", "sku": sku, "vendor_code": p[10], "lead_time_days": int(lead[p[10]]),
         "minimum_order_quantity": int(p[11]), "is_primary_supplier": True}
        for i, (sku, p) in enumerate(meta.items())
    ])
    return {
        "sales_transactions.csv": sales,
        "products.csv": products,
        "stores.csv": stores,
        "inventory.csv": inventory,
        "suppliers.csv": suppliers,
        "product_suppliers.csv": links,
    }


def write(folder: Path, end_date=None):
    folder.mkdir(parents=True, exist_ok=True)
    files = build(end_date)
    for name, frame in files.items():
        frame.to_csv(folder / name, index=False)
    return files


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "sample_data" / "supermarket_2y"
    end_arg = sys.argv[2] if len(sys.argv) > 2 else None
    if end_arg and end_arg.isdigit():
        end_arg = (date.today() - timedelta(days=int(end_arg))).isoformat()
    files = write(out, end_arg)
    sales = files["sales_transactions.csv"]
    print(f"Sales {sales['bill_date'].min()} → {sales['bill_date'].max()}")
    for name, frame in files.items():
        print(f"{name:26s} {len(frame):>9,} rows  {list(frame.columns)}")
    print("Written to", out)
