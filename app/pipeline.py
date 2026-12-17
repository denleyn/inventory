"""One entry point that ties ingestion and storage together.

The API and the dashboard both call run_import(), so they behave identically.
"""
from pathlib import Path

from app import db
from app.ingest import clean_inventory, load_mapping, read_raw

# Which sample file belongs to which customer (used by the demo loader and tests).
DEMO_FILES = {
    "northside": "northside_auto_parts.csv",
    "gulfcoast": "gulf_coast_collision.csv",
    "lonestar": "lone_star_fleet.csv",
}
RAW_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"


def run_import(conn, slug: str, source, filename: str) -> dict:
    """Clean `source` (path or file-like) with the customer's mapping and load it."""
    mapping = load_mapping(slug)
    result = clean_inventory(read_raw(source), mapping)
    customer_id = db.get_or_create_customer(conn, slug, mapping["name"])
    summary = db.load_import(conn, customer_id, filename, result)
    summary["customer"] = mapping["name"]
    summary["filename"] = filename
    return summary


def seed_demo(conn) -> list[dict]:
    """Import the three sample files. Skips if any data is already loaded."""
    if conn.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0] > 0:
        return []
    out = []
    for slug, name in DEMO_FILES.items():
        path = RAW_DIR / name
        out.append(run_import(conn, slug, path, name))
    return out
