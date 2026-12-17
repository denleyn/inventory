import io

import pandas as pd
import pytest

from app import db
from app.ingest import (
    MappingError,
    clean_inventory,
    load_mapping,
    parse_date,
    parse_int,
    parse_money,
    read_raw,
)
from app.pipeline import run_import

NORTHSIDE = load_mapping("northside")


def csv_of(text: str) -> pd.DataFrame:
    return read_raw(io.StringIO(text.strip() + "\n"))


HEADER = "SKU,Description,Qty On Hand,Unit Cost,Retail Price,Last Updated,Bin\n"


# ---------- parsers ----------

def test_parse_int_handles_commas_and_floats():
    assert parse_int("1,250") == 1250
    assert parse_int("12.0") == 12


@pytest.mark.parametrize("bad", ["", "twelve", "3.5"])
def test_parse_int_rejects_bad_values(bad):
    with pytest.raises(ValueError):
        parse_int(bad)


def test_parse_money_strips_currency_and_handles_blank():
    assert parse_money("$1,234.50") == 1234.50
    assert parse_money("") is None
    with pytest.raises(ValueError):
        parse_money("abc")


def test_parse_date_uses_customer_format():
    assert parse_date("03/14/2026", "%m/%d/%Y").isoformat() == "2026-03-14"
    assert parse_date("", "%m/%d/%Y") is None
    with pytest.raises(ValueError):
        parse_date("2026-03-14", "%m/%d/%Y")


# ---------- cleaning rules ----------

def test_valid_row_is_normalized():
    raw = csv_of(HEADER + "  bp-1001 ,Brake Pad,10,38.50,79.99,03/14/2026,A1")
    result = clean_inventory(raw, NORTHSIDE)
    assert len(result.clean) == 1
    row = result.clean.iloc[0]
    assert row["part_number"] == "BP-1001"
    assert row["quantity"] == 10
    assert result.issues.empty


def test_missing_part_number_and_negative_quantity_are_rejected():
    raw = csv_of(HEADER + ",No SKU,5,1,2,03/14/2026,A1\nXX-1,Neg,-3,1,2,03/14/2026,A1")
    result = clean_inventory(raw, NORTHSIDE)
    assert result.clean.empty
    assert result.rows_rejected == 2
    reasons = " | ".join(result.issues["reason"])
    assert "missing part number" in reasons and "negative quantity" in reasons


def test_bad_date_rejects_row_but_blank_date_only_warns():
    raw = csv_of(HEADER + "A-1,x,1,1,2,13/45/2026,B\nA-2,y,1,1,2,,B")
    result = clean_inventory(raw, NORTHSIDE)
    assert list(result.clean["part_number"]) == ["A-2"]
    assert result.rows_rejected == 1 and result.rows_warned == 1


def test_cost_above_price_is_a_warning_not_an_error():
    raw = csv_of(HEADER + "A-1,x,1,50,20,03/14/2026,B")
    result = clean_inventory(raw, NORTHSIDE)
    assert len(result.clean) == 1
    assert result.issues.iloc[0]["severity"] == "warning"


def test_duplicate_keeps_newest_record():
    raw = csv_of(
        HEADER
        + "A-1,old,99,1,2,01/01/2026,B\n"
        + "A-1,new,5,1,2,06/01/2026,B"
    )
    result = clean_inventory(raw, NORTHSIDE)
    assert len(result.clean) == 1
    assert result.clean.iloc[0]["quantity"] == 5
    assert "duplicate" in result.issues.iloc[0]["reason"]


def test_wrong_file_for_customer_raises_mapping_error():
    raw = csv_of("part_number,quantity\nA-1,2")  # Gulf Coast style file sent as Northside
    with pytest.raises(MappingError) as exc:
        clean_inventory(raw, NORTHSIDE)
    assert "Columns found" in str(exc.value)


def test_unknown_customer_raises():
    with pytest.raises(MappingError):
        load_mapping("nope")


# ---------- database loading ----------

def test_upsert_updates_existing_and_skips_stale():
    conn = db.connect(":memory:")
    first = io.StringIO(HEADER + "A-1,x,10,1,2,06/01/2026,B")
    run_import(conn, "northside", first, "first.csv")

    newer = io.StringIO(HEADER + "A-1,x,20,1,2,07/01/2026,B")
    s2 = run_import(conn, "northside", newer, "newer.csv")
    assert s2["rows_updated"] == 1 and s2["rows_inserted"] == 0

    older = io.StringIO(HEADER + "A-1,x,999,1,2,01/01/2026,B")
    s3 = run_import(conn, "northside", older, "older.csv")
    assert s3["rows_stale"] == 1

    qty = conn.execute("SELECT quantity FROM inventory WHERE part_number = 'A-1'").fetchone()[0]
    assert qty == 20  # the stale file did not overwrite the newer data


def test_same_part_for_two_customers_is_kept_separately():
    conn = db.connect(":memory:")
    run_import(conn, "northside", io.StringIO(HEADER + "A-1,x,1,1,2,06/01/2026,B"), "n.csv")
    run_import(
        conn,
        "gulfcoast",
        io.StringIO("part_number,part_name,quantity,cost,price,updated,supplier\nA-1,x,9,1,2,2026-06-01,S"),
        "g.csv",
    )
    assert conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0] == 2
