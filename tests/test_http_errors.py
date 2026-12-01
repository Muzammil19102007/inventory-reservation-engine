import sqlite3
from fastapi.testclient import TestClient

from app.main import app
import app.reservation_service as res_svc

client = TestClient(app)


def test_database_locked_returns_503(monkeypatch):
    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(res_svc, "create_reservation", locked)

    response = client.post("/reservations", json={
        "order_id": 1,
        "inventory_id": 1,
        "quantity": 10
    })

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"


def test_unexpected_database_error_returns_500(monkeypatch):
    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("no such table: inventory")

    monkeypatch.setattr(res_svc, "create_reservation", broken)

    response = client.post("/reservations", json={
        "order_id": 1,
        "inventory_id": 1,
        "quantity": 10
    })

    assert response.status_code == 500
    assert "no such table" not in response.text
    assert response.json()["detail"] == (
        "An unexpected database error occurred."
    )