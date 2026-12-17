from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import app

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("INVENTORY_DB", str(tmp_path / "test.db"))
    return TestClient(app)


def upload(client, slug, filename):
    with (RAW / filename).open("rb") as f:
        return client.post(f"/customers/{slug}/import", files={"file": (filename, f, "text/csv")})


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_customers_lists_three(client):
    assert len(client.get("/customers").json()) == 3


def test_import_then_query(client):
    r = upload(client, "northside", "northside_auto_parts.csv")
    assert r.status_code == 200
    body = r.json()
    assert body["rows_rejected"] == 3 and body["rows_inserted"] == 21

    inv = client.get("/inventory", params={"customer": "northside", "limit": 5}).json()
    assert len(inv) == 5
    assert {"part_number", "quantity", "unit_cost"} <= set(inv[0])

    assert client.get("/inventory/summary").json()["parts"] == 21


def test_search_and_low_stock_filters(client):
    upload(client, "lonestar", "lone_star_fleet.csv")
    found = client.get("/inventory", params={"search": "brake"}).json()
    assert found and all("brake" in r["description"].lower() for r in found)
    low = client.get("/inventory", params={"low_stock": True}).json()
    assert all(r["quantity"] <= 5 for r in low)


def test_import_history_and_issues(client):
    run_id = upload(client, "gulfcoast", "gulf_coast_collision.csv").json()["run_id"]
    assert client.get("/imports").json()[0]["run_id"] == run_id
    issues = client.get(f"/imports/{run_id}/issues").json()
    assert any(i["severity"] == "error" for i in issues)
    assert client.get("/imports/9999/issues").status_code == 404


def test_wrong_file_for_customer_returns_422(client):
    r = upload(client, "northside", "gulf_coast_collision.csv")
    assert r.status_code == 422
    assert "Columns found" in r.json()["detail"]


def test_unknown_customer_returns_404(client):
    assert upload(client, "nobody", "lone_star_fleet.csv").status_code == 404


def test_empty_file_returns_400(client):
    r = client.post("/customers/northside/import", files={"file": ("e.csv", b"", "text/csv")})
    assert r.status_code == 400
