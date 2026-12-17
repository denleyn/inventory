# Customer Inventory Integration Platform

Auto parts shops export inventory in wildly different formats. This platform takes each customer's raw CSV, maps it to one standard schema, validates every row, loads it into a database, and exposes the result through a REST API and a dashboard. Every import is logged, so a rejected row is always traceable to a file, a line number and a reason.

It models the real onboarding problem a Solutions Engineer faces: *a new customer's data arrives in a shape the product does not expect, and someone has to make it work.*

## Architecture

```
 customer CSV ──► mapping (per-customer JSON) ──► clean + validate (pandas)
                                                        │
                              clean rows ◄──────────────┴──────────► issue log
                                  │                                      │
                                  ▼                                      ▼
                         SQLite: inventory                  SQLite: import_runs, import_issues
                                  │
                   ┌──────────────┴──────────────┐
                   ▼                             ▼
            FastAPI (app/api.py)        Streamlit (dashboard.py)
```

Onboarding a new customer means adding one JSON mapping file. No code changes.

## Run it

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python scripts/generate_data.py    # (optional) regenerate the sample customer files
pytest                             # 23 tests

streamlit run dashboard.py         # dashboard, auto-loads the 3 sample customers
uvicorn app.api:app --reload       # API, interactive docs at http://127.0.0.1:8000/docs
```

The database is a single file at `data/inventory.db`, created on first run. Set `INVENTORY_DB=/path/to.db` to put it elsewhere.

## Sample customers

| Customer | Columns | Dates | Problems planted in the file |
|---|---|---|---|
| Northside Auto Parts | `SKU`, `Qty On Hand`, `Unit Cost`... | `MM/DD/YYYY` | negative qty, blank SKU, impossible date, blank cost, duplicate SKU |
| Gulf Coast Collision Supply | `part_number`, `quantity`, `cost`... | `YYYY-MM-DD` | text quantity ("twelve"), blank price, padded/lower-case part numbers, cost above price |
| Lone Star Fleet Services | `Item #`, `Stock`, `Cost (USD)`... | `DD-Mon-YYYY` | `$` and thousands separators, negative price, blank SKU, blank date, duplicate with newer date |

## Standard schema

`part_number`, `description`, `quantity`, `unit_cost`, `retail_price`, `location`, `last_updated`

## Validation rules

Defined in one place, `app/ingest.py`.

| Situation | Result |
|---|---|
| Missing part number | row **rejected** |
| Quantity blank, non-numeric, fractional or negative | row **rejected** |
| Negative cost or price, or unparseable amount | row **rejected** |
| Date text that does not match the customer's format | row **rejected** |
| Blank cost, price or date | row **loaded**, warning logged |
| Cost higher than retail price | row **loaded**, warning logged |
| Duplicate part number in one file | newest date wins, older logged as warning |
| Part already in database with a newer date | incoming row skipped as *stale* |

Part numbers are trimmed and upper-cased. Currency symbols and thousands separators are stripped.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | liveness check |
| GET | `/customers` | supported customers and their expected columns |
| POST | `/customers/{slug}/import` | upload a CSV, returns load/reject counts |
| GET | `/inventory` | query parts (`customer`, `search`, `low_stock`, `limit`) |
| GET | `/inventory/summary` | totals for dashboards |
| GET | `/imports` | import history |
| GET | `/imports/{run_id}/issues` | every rejected or flagged row for one import |

Error handling: unknown customer is `404`, wrong file for that customer is `422` (the message lists the columns that were found), empty or unreadable file is `400`.

```bash
curl -F "file=@data/raw/northside_auto_parts.csv" http://127.0.0.1:8000/customers/northside/import
curl "http://127.0.0.1:8000/inventory?customer=northside&low_stock=true"
```

## Design decisions

- **Mappings are data, not code.** A new customer is a new JSON file, which keeps onboarding fast and reviewable.
- **Everything is read as text first.** Letting pandas guess types silently turns `007` into `7` and blanks into `NaN`. Parsing explicitly means every failure has a readable reason.
- **Reject vs warn.** Rows that would corrupt inventory counts are rejected. Rows that are merely incomplete are loaded and flagged.
- **Imports are transactional.** A file loads completely or not at all.
- **Re-importing is safe.** The `(customer, part_number)` key makes imports upserts, and the stale check stops an old export from overwriting newer data.
- **SQLite.** Zero setup and plain SQL. The schema and queries port directly to Postgres.

## Deploy the dashboard (free)

1. Push this repo to GitHub.
2. On [share.streamlit.io](https://share.streamlit.io), create an app from the repo with `dashboard.py` as the main file.

The demo data reloads on startup, and the sidebar has a reset button. Community Cloud storage is temporary, which is fine for a demo.

## Project layout

```
app/
  ingest.py      parsers, validation rules, cleaning pipeline
  db.py          schema, upsert loading, read queries
  pipeline.py    run_import(): the one function the API and dashboard both call
  api.py         FastAPI endpoints
  mappings/      one JSON file per customer
dashboard.py     Streamlit UI
scripts/generate_data.py
data/raw/        sample customer exports
tests/           pytest suite (parsers, rules, upsert logic, API)
```
