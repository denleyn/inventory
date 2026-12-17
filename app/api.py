"""FastAPI service.

Run:  uvicorn app.api:app --reload
Docs: http://127.0.0.1:8000/docs  (interactive, generated automatically)
"""
import io

import pandas as pd
from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile

from app import db
from app.ingest import MappingError, list_mappings
from app.pipeline import run_import

app = FastAPI(
    title="Customer Inventory Integration API",
    description="Import messy customer inventory files into one standard schema and query the result.",
    version="1.0.0",
)


def get_conn():
    """One database connection per request, always closed afterwards."""
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def to_records(df: pd.DataFrame) -> list[dict]:
    """DataFrame -> list of dicts, with NaN turned into null so it is valid JSON."""
    return df.astype(object).where(pd.notna(df), None).to_dict("records")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/customers")
def customers():
    """Customers the platform knows how to ingest (one mapping file each)."""
    return [{"slug": m["slug"], "name": m["name"], "expected_columns": list(m["columns"])} for m in list_mappings()]


@app.post("/customers/{slug}/import")
async def import_file(slug: str, file: UploadFile = File(...), conn=Depends(get_conn)):
    """Upload a customer's CSV export. Returns what was loaded, rejected and flagged."""
    if slug not in {m["slug"] for m in list_mappings()}:
        raise HTTPException(404, f"Unknown customer '{slug}'")
    content = await file.read()
    if not content.strip():
        raise HTTPException(400, "Uploaded file is empty")
    try:
        return run_import(conn, slug, io.BytesIO(content), file.filename or "upload.csv")
    except MappingError as exc:
        raise HTTPException(422, str(exc))
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as exc:
        raise HTTPException(400, f"Could not read file as CSV: {exc}")


@app.get("/inventory")
def inventory(
    customer: str | None = Query(None, description="customer slug, e.g. northside"),
    search: str | None = Query(None, description="matches part number or description"),
    low_stock: bool = Query(False, description=f"only parts with quantity <= {db.LOW_STOCK_THRESHOLD}"),
    limit: int = Query(100, ge=1, le=1000),
    conn=Depends(get_conn),
):
    return to_records(db.inventory_df(conn, customer, search, low_stock, limit))


@app.get("/inventory/summary")
def inventory_summary(conn=Depends(get_conn)):
    return db.summary(conn)


@app.get("/imports")
def imports(conn=Depends(get_conn)):
    return to_records(db.imports_df(conn))


@app.get("/imports/{run_id}/issues")
def import_issues(run_id: int, conn=Depends(get_conn)):
    exists = conn.execute("SELECT 1 FROM import_runs WHERE id = ?", (run_id,)).fetchone()
    if not exists:
        raise HTTPException(404, f"No import run {run_id}")
    return to_records(db.issues_df(conn, run_id))
