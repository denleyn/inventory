"""Ingestion: turn a customer's messy export into the standard inventory format.

Flow:  raw CSV -> rename columns using the customer's mapping -> validate each
row -> collapse duplicates -> (clean rows, issue log).

Business rules (change them here, in one place):
  * part_number is required (trimmed, upper-cased).
  * quantity is required, must be a whole number >= 0.
  * unit_cost / retail_price are optional. Currency symbols and commas are
    stripped. A negative value rejects the row. A blank value loads the row
    with an empty price and logs a warning.
  * last_updated is optional. Text that does not match the customer's date
    format rejects the row. A blank date loads the row and logs a warning.
  * If the same part_number appears twice in one file, the record with the
    newest date wins (later row wins ties). The older one is logged.
  * Cost greater than retail price loads the row but logs a warning.
"""
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

MAPPINGS_DIR = Path(__file__).resolve().parent / "mappings"

STANDARD_COLUMNS = [
    "part_number",
    "description",
    "quantity",
    "unit_cost",
    "retail_price",
    "location",
    "last_updated",
]
REQUIRED_FIELDS = ["part_number", "quantity"]
ISSUE_COLUMNS = ["source_row", "part_number", "severity", "reason"]


class MappingError(Exception):
    """The file does not look like what this customer's mapping expects."""


# ---------- mappings ----------

def list_mappings() -> list[dict]:
    """All customer mappings, sorted by name."""
    out = []
    for path in sorted(MAPPINGS_DIR.glob("*.json")):
        out.append(json.loads(path.read_text()))
    return sorted(out, key=lambda m: m["name"])


def load_mapping(slug: str) -> dict:
    path = MAPPINGS_DIR / f"{slug}.json"
    if not path.exists():
        known = ", ".join(m["slug"] for m in list_mappings())
        raise MappingError(f"No mapping for customer '{slug}'. Known customers: {known}")
    return json.loads(path.read_text())


# ---------- value parsers ----------
# Each raises ValueError with a readable message when the value is bad.

def parse_int(value: str) -> int:
    text = str(value).strip().replace(",", "")
    if text == "":
        raise ValueError("quantity is blank")
    try:
        number = float(text)
    except ValueError:
        raise ValueError(f"quantity '{value}' is not a number")
    if number != int(number):
        raise ValueError(f"quantity '{value}' is not a whole number")
    return int(number)


def parse_money(value: str) -> float | None:
    """Return a float, or None for a blank value."""
    text = str(value).strip().replace("$", "").replace(",", "")
    if text == "":
        return None
    try:
        return round(float(text), 2)
    except ValueError:
        raise ValueError(f"'{value}' is not a valid amount")


def parse_date(value: str, fmt: str):
    """Return a date, or None for a blank value."""
    text = str(value).strip()
    if text == "":
        return None
    try:
        return datetime.strptime(text, fmt).date()
    except ValueError:
        raise ValueError(f"date '{value}' does not match format {fmt}")


# ---------- main cleaning step ----------

@dataclass
class CleanResult:
    clean: pd.DataFrame      # rows that will be loaded
    issues: pd.DataFrame     # errors (row rejected) and warnings (row loaded)
    rows_read: int

    @property
    def rows_rejected(self) -> int:
        return int((self.issues["severity"] == "error").sum())

    @property
    def rows_warned(self) -> int:
        return int((self.issues["severity"] == "warning").sum())


def read_raw(source) -> pd.DataFrame:
    """Read a CSV as plain text so nothing gets silently converted.

    dtype=str keeps "007" as "007"; keep_default_na=False keeps blanks as ""
    instead of NaN, which makes validation messages predictable.
    """
    return pd.read_csv(source, dtype=str, keep_default_na=False)


def clean_inventory(raw: pd.DataFrame, mapping: dict) -> CleanResult:
    df = raw.copy()
    df.columns = [str(c).strip() for c in df.columns]
    colmap = mapping["columns"]

    # The columns that map to required fields must exist in the file.
    needed = [src for src, std in colmap.items() if std in REQUIRED_FIELDS]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise MappingError(
            f"File is missing expected column(s) {missing} for {mapping['name']}. "
            f"Columns found: {list(df.columns)}"
        )

    df = df.rename(columns=colmap)
    for col in STANDARD_COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df = df[STANDARD_COLUMNS].copy()
    for col in STANDARD_COLUMNS:
        df[col] = df[col].astype(str).str.strip()
    # Line number in the original file: header is line 1, first data row is line 2.
    df["source_row"] = df.index + 2

    good: list[dict] = []
    issues: list[dict] = []

    def log(row_no, part, severity, reason):
        issues.append(
            {"source_row": row_no, "part_number": part, "severity": severity, "reason": reason}
        )

    for rec in df.to_dict("records"):
        row_no = rec["source_row"]
        part = rec["part_number"].upper()

        if not part:
            log(row_no, "", "error", "missing part number")
            continue

        try:
            qty = parse_int(rec["quantity"])
        except ValueError as exc:
            log(row_no, part, "error", str(exc))
            continue
        if qty < 0:
            log(row_no, part, "error", f"negative quantity ({qty})")
            continue

        try:
            cost = parse_money(rec["unit_cost"])
            price = parse_money(rec["retail_price"])
        except ValueError as exc:
            log(row_no, part, "error", f"bad price field: {exc}")
            continue
        if (cost is not None and cost < 0) or (price is not None and price < 0):
            log(row_no, part, "error", "negative cost or price")
            continue

        try:
            updated = parse_date(rec["last_updated"], mapping["date_format"])
        except ValueError as exc:
            log(row_no, part, "error", str(exc))
            continue

        if cost is None:
            log(row_no, part, "warning", "unit cost is blank, loaded without it")
        if price is None:
            log(row_no, part, "warning", "retail price is blank, loaded without it")
        if updated is None:
            log(row_no, part, "warning", "last updated date is blank")
        if cost is not None and price is not None and cost > price:
            log(row_no, part, "warning", f"cost ({cost}) is higher than retail price ({price})")

        good.append(
            {
                "part_number": part,
                "description": rec["description"],
                "quantity": qty,
                "unit_cost": cost,
                "retail_price": price,
                "location": rec["location"],
                "last_updated": updated,
                "source_row": row_no,
            }
        )

    clean = pd.DataFrame(good, columns=STANDARD_COLUMNS + ["source_row"])
    clean["last_updated"] = pd.to_datetime(clean["last_updated"])

    # Duplicates inside one file: newest date wins, later row wins ties.
    clean = clean.sort_values(["last_updated", "source_row"], na_position="first", kind="stable")
    dup_mask = clean.duplicated("part_number", keep="last")
    kept_rows = clean[~dup_mask].set_index("part_number")["source_row"]
    for rec in clean[dup_mask].to_dict("records"):
        kept = int(kept_rows[rec["part_number"]])
        log(
            rec["source_row"],
            rec["part_number"],
            "warning",
            f"duplicate part number, older record skipped (kept row {kept})",
        )
    clean = clean[~dup_mask].sort_values("source_row").reset_index(drop=True)

    issue_df = pd.DataFrame(issues, columns=ISSUE_COLUMNS)
    issue_df = issue_df.sort_values(["source_row", "severity"]).reset_index(drop=True)
    return CleanResult(clean=clean, issues=issue_df, rows_read=len(df))
