"""SQLite storage: schema, loading, and read queries."""
import os
import sqlite3
from pathlib import Path

import pandas as pd

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "inventory.db"
LOW_STOCK_THRESHOLD = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id    INTEGER PRIMARY KEY,
    slug  TEXT NOT NULL UNIQUE,
    name  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS import_runs (
    id             INTEGER PRIMARY KEY,
    customer_id    INTEGER NOT NULL REFERENCES customers(id),
    filename       TEXT NOT NULL,
    imported_at    TEXT NOT NULL DEFAULT (datetime('now')),
    rows_read      INTEGER NOT NULL,
    rows_inserted  INTEGER NOT NULL,
    rows_updated   INTEGER NOT NULL,
    rows_stale     INTEGER NOT NULL,
    rows_rejected  INTEGER NOT NULL,
    rows_warned    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS inventory (
    id             INTEGER PRIMARY KEY,
    customer_id    INTEGER NOT NULL REFERENCES customers(id),
    part_number    TEXT NOT NULL,
    description    TEXT,
    quantity       INTEGER NOT NULL,
    unit_cost      REAL,
    retail_price   REAL,
    location       TEXT,
    last_updated   TEXT,
    import_run_id  INTEGER REFERENCES import_runs(id),
    UNIQUE (customer_id, part_number)
);

CREATE TABLE IF NOT EXISTS import_issues (
    id           INTEGER PRIMARY KEY,
    run_id       INTEGER NOT NULL REFERENCES import_runs(id),
    source_row   INTEGER,
    part_number  TEXT,
    severity     TEXT NOT NULL,
    reason       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_inventory_customer ON inventory(customer_id);
CREATE INDEX IF NOT EXISTS idx_issues_run ON import_issues(run_id);
"""


def get_db_path() -> Path:
    return Path(os.environ.get("INVENTORY_DB", DEFAULT_DB))


def connect(path=None) -> sqlite3.Connection:
    """Open the database (creating it and the tables if needed)."""
    path = Path(path) if path else get_db_path()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def get_or_create_customer(conn, slug: str, name: str) -> int:
    conn.execute("INSERT OR IGNORE INTO customers (slug, name) VALUES (?, ?)", (slug, name))
    row = conn.execute("SELECT id FROM customers WHERE slug = ?", (slug,)).fetchone()
    conn.commit()
    return row["id"]


def _date_text(value):
    return None if pd.isna(value) else pd.Timestamp(value).date().isoformat()


def _none_if_nan(value):
    return None if pd.isna(value) else value


def load_import(conn, customer_id: int, filename: str, result) -> dict:
    """Write one cleaned file into the database inside a single transaction.

    Upsert rule: a record is inserted if new, updated if the incoming date is
    the same or newer than what is stored, and counted as 'stale' (left
    alone) if the stored record is newer. Blank dates never block an update.
    """
    inserted = updated = stale = 0
    with conn:  # commit on success, roll back if anything raises
        cur = conn.execute(
            """INSERT INTO import_runs
               (customer_id, filename, rows_read, rows_inserted, rows_updated,
                rows_stale, rows_rejected, rows_warned)
               VALUES (?, ?, ?, 0, 0, 0, ?, ?)""",
            (customer_id, filename, result.rows_read, result.rows_rejected, result.rows_warned),
        )
        run_id = cur.lastrowid

        for rec in result.clean.to_dict("records"):
            new_date = _date_text(rec["last_updated"])
            existing = conn.execute(
                "SELECT id, last_updated FROM inventory WHERE customer_id = ? AND part_number = ?",
                (customer_id, rec["part_number"]),
            ).fetchone()
            values = (
                rec["description"],
                int(rec["quantity"]),
                _none_if_nan(rec["unit_cost"]),
                _none_if_nan(rec["retail_price"]),
                rec["location"],
                new_date,
                run_id,
            )
            if existing is None:
                conn.execute(
                    """INSERT INTO inventory
                       (customer_id, part_number, description, quantity, unit_cost,
                        retail_price, location, last_updated, import_run_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (customer_id, rec["part_number"], *values),
                )
                inserted += 1
            elif existing["last_updated"] and new_date and new_date < existing["last_updated"]:
                stale += 1
            else:
                conn.execute(
                    """UPDATE inventory SET description = ?, quantity = ?, unit_cost = ?,
                       retail_price = ?, location = ?, last_updated = ?, import_run_id = ?
                       WHERE id = ?""",
                    (*values, existing["id"]),
                )
                updated += 1

        conn.executemany(
            """INSERT INTO import_issues (run_id, source_row, part_number, severity, reason)
               VALUES (?, ?, ?, ?, ?)""",
            [
                (run_id, int(r.source_row), r.part_number, r.severity, r.reason)
                for r in result.issues.itertuples()
            ],
        )
        conn.execute(
            "UPDATE import_runs SET rows_inserted = ?, rows_updated = ?, rows_stale = ? WHERE id = ?",
            (inserted, updated, stale, run_id),
        )

    return {
        "run_id": run_id,
        "rows_read": result.rows_read,
        "rows_inserted": inserted,
        "rows_updated": updated,
        "rows_stale": stale,
        "rows_rejected": result.rows_rejected,
        "rows_warned": result.rows_warned,
    }


# ---------- read queries (return DataFrames so the dashboard can use them directly) ----------

def customers_df(conn) -> pd.DataFrame:
    return pd.read_sql_query("SELECT id, slug, name FROM customers ORDER BY name", conn)


def inventory_df(conn, slug=None, search=None, low_stock=False, limit=None) -> pd.DataFrame:
    sql = """
        SELECT c.name AS customer, c.slug, i.part_number, i.description, i.quantity,
               i.unit_cost, i.retail_price, i.location, i.last_updated
        FROM inventory i JOIN customers c ON c.id = i.customer_id
        WHERE 1 = 1
    """
    params: list = []
    if slug:
        sql += " AND c.slug = ?"
        params.append(slug)
    if search:
        sql += " AND (i.part_number LIKE ? OR i.description LIKE ?)"
        params += [f"%{search}%", f"%{search}%"]
    if low_stock:
        sql += " AND i.quantity <= ?"
        params.append(LOW_STOCK_THRESHOLD)
    sql += " ORDER BY c.name, i.part_number"
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
    return pd.read_sql_query(sql, conn, params=params)


def imports_df(conn) -> pd.DataFrame:
    return pd.read_sql_query(
        """SELECT r.id AS run_id, c.name AS customer, r.filename, r.imported_at,
                  r.rows_read, r.rows_inserted, r.rows_updated, r.rows_stale,
                  r.rows_rejected, r.rows_warned
           FROM import_runs r JOIN customers c ON c.id = r.customer_id
           ORDER BY r.id DESC""",
        conn,
    )


def issues_df(conn, run_id=None) -> pd.DataFrame:
    sql = """SELECT r.id AS run_id, c.name AS customer, r.filename, x.source_row,
                    x.part_number, x.severity, x.reason
             FROM import_issues x
             JOIN import_runs r ON r.id = x.run_id
             JOIN customers c ON c.id = r.customer_id"""
    params: list = []
    if run_id is not None:
        sql += " WHERE x.run_id = ?"
        params.append(run_id)
    sql += " ORDER BY x.run_id DESC, x.source_row"
    return pd.read_sql_query(sql, conn, params=params)


def summary(conn) -> dict:
    row = conn.execute(
        """SELECT COUNT(*) AS parts,
                  COALESCE(SUM(quantity), 0) AS units,
                  COALESCE(SUM(quantity * unit_cost), 0) AS inventory_cost_value,
                  COALESCE(SUM(CASE WHEN quantity <= ? THEN 1 ELSE 0 END), 0) AS low_stock_parts
           FROM inventory""",
        (LOW_STOCK_THRESHOLD,),
    ).fetchone()
    runs = conn.execute(
        """SELECT COUNT(*) AS imports, COALESCE(SUM(rows_read), 0) AS rows_read,
                  COALESCE(SUM(rows_rejected), 0) AS rows_rejected
           FROM import_runs"""
    ).fetchone()
    customers = conn.execute("SELECT COUNT(*) AS n FROM customers").fetchone()["n"]
    return {
        "customers": customers,
        "parts": row["parts"],
        "units": row["units"],
        "inventory_cost_value": round(row["inventory_cost_value"], 2),
        "low_stock_parts": row["low_stock_parts"],
        "imports": runs["imports"],
        "rows_read": runs["rows_read"],
        "rows_rejected": runs["rows_rejected"],
    }


def reset_all(conn) -> None:
    """Delete all data (tables stay). Used by the dashboard's demo reset button."""
    with conn:
        conn.execute("DELETE FROM import_issues")
        conn.execute("DELETE FROM inventory")
        conn.execute("DELETE FROM import_runs")
        conn.execute("DELETE FROM customers")
