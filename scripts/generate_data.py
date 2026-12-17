"""Generate three fictional customers' messy inventory exports.

Each customer exports the same kind of data (auto parts inventory) in a
different shape. The files include deliberate problems so the pipeline has
something real to clean: duplicates, blanks, negative quantities, currency
strings, mixed date formats, stray whitespace and inconsistent casing.

Run:  python scripts/generate_data.py
"""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

RAW_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"
random.seed(42)

PARTS = [
    ("BP-1001", "Front Brake Pad Set", 38.50, 79.99),
    ("BP-1002", "Rear Brake Pad Set", 34.00, 72.99),
    ("RT-2001", "Brake Rotor 300mm", 41.25, 94.99),
    ("OF-3001", "Oil Filter Standard", 3.10, 9.49),
    ("OF-3002", "Oil Filter Premium", 5.60, 14.99),
    ("AF-3101", "Engine Air Filter", 7.80, 19.99),
    ("CF-3201", "Cabin Air Filter", 6.40, 17.99),
    ("SP-4001", "Spark Plug Iridium", 4.95, 12.99),
    ("SP-4002", "Spark Plug Copper", 1.85, 5.49),
    ("WB-5001", "Wiper Blade 22in", 5.20, 15.99),
    ("WB-5002", "Wiper Blade 26in", 6.10, 17.99),
    ("BT-6001", "Battery Group 24F", 88.00, 169.99),
    ("BT-6002", "Battery Group 35", 82.00, 159.99),
    ("AL-7001", "Alternator Remanufactured", 96.00, 219.99),
    ("ST-7101", "Starter Motor Remanufactured", 74.00, 179.99),
    ("TB-8001", "Timing Belt Kit", 52.00, 129.99),
    ("WP-8101", "Water Pump", 31.00, 84.99),
    ("TH-8201", "Thermostat 195F", 6.75, 19.99),
    ("RD-8301", "Radiator Aluminum", 118.00, 279.99),
    ("HL-9001", "Headlight Bulb H11", 8.90, 24.99),
    ("HL-9002", "Headlight Bulb 9005", 8.40, 23.99),
    ("CV-9101", "CV Axle Front", 58.00, 139.99),
    ("TR-9201", "Tie Rod End", 14.50, 38.99),
    ("SH-9301", "Strut Assembly Front", 79.00, 189.99),
    ("FP-9401", "Fuel Pump Module", 67.00, 164.99),
    ("O2-9501", "Oxygen Sensor Downstream", 22.00, 59.99),
    ("CT-9601", "Coolant 50/50 Gallon", 9.25, 21.99),
    ("MO-9701", "Motor Oil 5W-30 5qt", 17.50, 32.99),
    ("TF-9801", "ATF Dexron VI Quart", 6.20, 13.99),
    ("SB-9901", "Serpentine Belt", 15.25, 39.99),
]


def rand_date(days_back=90):
    return date.today() - timedelta(days=random.randint(0, days_back))


def write_northside():
    """Customer 1: Northside Auto Parts. Clean-ish, MM/DD/YYYY dates, a few dupes."""
    path = RAW_DIR / "northside_auto_parts.csv"
    rows = []
    for pn, name, cost, price in PARTS[:24]:
        rows.append({
            "SKU": pn,
            "Description": name,
            "Qty On Hand": random.randint(0, 60),
            "Unit Cost": f"{cost:.2f}",
            "Retail Price": f"{price:.2f}",
            "Last Updated": rand_date().strftime("%m/%d/%Y"),
            "Bin": f"A{random.randint(1, 9)}-{random.randint(1, 20):02d}",
        })
    # problems
    rows[3]["Qty On Hand"] = -4                     # negative quantity
    rows[7]["Unit Cost"] = ""                       # missing cost
    rows[11]["SKU"] = ""                            # missing part number
    rows[15]["Last Updated"] = "13/45/2026"         # impossible date
    dupe = dict(rows[5])                            # duplicate SKU, older date, different qty
    dupe["Qty On Hand"] = 99
    dupe["Last Updated"] = (date.today() - timedelta(days=200)).strftime("%m/%d/%Y")
    rows.append(dupe)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def write_gulf_coast():
    """Customer 2: Gulf Coast Collision Supply. snake_case headers, ISO dates."""
    path = RAW_DIR / "gulf_coast_collision.csv"
    rows = []
    for pn, name, cost, price in PARTS[6:30]:
        rows.append({
            "part_number": pn.lower(),               # lower case, needs normalizing
            "part_name": name,
            "quantity": random.randint(0, 40),
            "cost": f"{cost * 1.03:.2f}",
            "price": f"{price * 0.98:.2f}",
            "updated": rand_date().isoformat(),
            "supplier": random.choice(["AutoSource", "PartsDirect", "Delta Wholesale"]),
        })
    rows[2]["quantity"] = "twelve"                   # non-numeric quantity
    rows[9]["price"] = ""                            # missing retail price
    rows[14]["part_number"] = f"  {rows[14]['part_number'].upper()}  "  # whitespace
    rows[18]["cost"] = "250.00"                      # cost higher than price (warning)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def write_lone_star():
    """Customer 3: Lone Star Fleet Services. Currency strings, DD-Mon-YYYY dates."""
    path = RAW_DIR / "lone_star_fleet.csv"
    rows = []
    for pn, name, cost, price in PARTS[:20] + PARTS[24:]:
        rows.append({
            "Item #": pn,
            "Item Name": name.upper() if random.random() < 0.3 else name,
            "Stock": random.randint(0, 120),
            "Cost (USD)": f"${cost:,.2f}",
            "List Price": f"${price:,.2f}",
            "Modified": rand_date().strftime("%d-%b-%Y"),
            "Location": random.choice(["Warehouse 1", "Warehouse 2", "Truck 14", "Truck 22"]),
        })
    rows[1]["Stock"] = "1,250"                       # thousands separator
    rows[4]["Item #"] = ""                           # missing part number
    rows[6]["List Price"] = "$-5.00"                 # negative price
    rows[10]["Modified"] = ""                        # missing date
    dupe = dict(rows[12])
    dupe["Stock"] = 7
    dupe["Modified"] = (date.today() + timedelta(days=0)).strftime("%d-%b-%Y")  # newest wins
    rows.append(dupe)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main():
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    write_northside()
    write_gulf_coast()
    write_lone_star()
    for p in sorted(RAW_DIR.glob("*.csv")):
        print(f"wrote {p.relative_to(RAW_DIR.parent.parent)}")


if __name__ == "__main__":
    main()
