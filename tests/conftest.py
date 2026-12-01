"""
conftest.py — Shared Pytest Fixtures

Provides:
- Temporary file-based SQLite databases (not in-memory) for test isolation.
  File-based DBs are essential for concurrency tests that require separate connections.
- Pre-seeded inventory and order fixtures for reuse across test modules.
- FastAPI TestClient fixture for API endpoint tests.
"""
import os
import tempfile
import pytest
from fastapi.testclient import TestClient

from app.database import init_db
from app.config import DB_PATH
import app.inventory_service as inv_svc
import app.reservation_service as res_svc


# ---------------------------------------------------------------------------
# Temporary database fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_db(tmp_path):
    """
    Create a temporary file-based SQLite database for each test.

    Why file-based (not in-memory)?
    SQLite in-memory databases (':memory:') are connection-local.
    Two different connection objects each see their own empty database.
    Our concurrency tests open multiple connections, so we need a shared
    file on disk that all connections point to.
    """
    db_file = str(tmp_path / "test.db")
    init_db(db_file)
    return db_file


# ---------------------------------------------------------------------------
# Seeded data fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def notebook(tmp_db):
    """Create a Notebook inventory item with 100 units."""
    return inv_svc.create_inventory_item(
        name="Notebook",
        total_quantity=100,
        description="80-page ruled notebook",
        unit="piece",
        db_path=tmp_db,
    )


@pytest.fixture
def pencil(tmp_db):
    """Create a Pencil inventory item with 200 units."""
    return inv_svc.create_inventory_item(
        name="Pencil",
        total_quantity=200,
        description="HB pencil",
        unit="piece",
        db_path=tmp_db,
    )


@pytest.fixture
def order_a(tmp_db):
    """Create Order A."""
    return res_svc.create_order(
        order_ref="ORD-TEST-A",
        requester_name="Alice",
        requester_email="alice@ngo.org",
        db_path=tmp_db,
    )


@pytest.fixture
def order_b(tmp_db):
    """Create Order B."""
    return res_svc.create_order(
        order_ref="ORD-TEST-B",
        requester_name="Bob",
        requester_email="bob@ngo.org",
        db_path=tmp_db,
    )


# ---------------------------------------------------------------------------
# FastAPI TestClient fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def api_client(tmp_db, monkeypatch):
    """
    FastAPI TestClient with database patched to use the temporary file.

    Monkeypatches the DB_PATH used by all service modules so the API
    endpoints hit the same test database.
    """
    # Patch DB_PATH in all relevant modules
    monkeypatch.setattr("app.inventory_service.DB_PATH", tmp_db)
    monkeypatch.setattr("app.reservation_service.DB_PATH", tmp_db)
    monkeypatch.setattr("app.database.DB_PATH", tmp_db)
    monkeypatch.setattr("app.config.DB_PATH", tmp_db)

    from app.main import app
    from app.scheduler import stop_scheduler

    # Disable the scheduler during API tests to avoid cross-test interference
    # (scheduler tests use their own db path and test separately)
    monkeypatch.setattr("app.main.start_scheduler", lambda db_path=None: None)
    monkeypatch.setattr("app.main.stop_scheduler", lambda: None)

    with TestClient(app, raise_server_exceptions=True) as client:
        yield client

    stop_scheduler()
