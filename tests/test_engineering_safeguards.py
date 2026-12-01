import sqlite3
import pytest

from app.database import get_connection
from app.errors import InvalidStateTransitionError
import app.inventory_service as inv_svc
import app.reservation_service as res_svc


@pytest.mark.parametrize("table", [
    "inventory",
    "orders",
    "reservations",
    "audit_events"
])
def test_hard_delete_blocked(table, tmp_db, notebook, order_a):
    res_svc.create_reservation(
        order_id=order_a["id"],
        inventory_id=notebook["id"],
        quantity=10,
        db_path=tmp_db
    )

    conn = get_connection(tmp_db)

    try:
        before = conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

        assert before > 0

        with pytest.raises(
            sqlite3.IntegrityError,
            match="Hard deletion is prohibited"
        ):
            conn.execute(f"DELETE FROM {table}")

        after = conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

        assert before == after

    finally:
        conn.close()


def test_audit_history_cannot_be_modified(tmp_db, notebook):
    conn = get_connection(tmp_db)

    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM audit_events"
        ).fetchone()[0] > 0

        with pytest.raises(
            sqlite3.IntegrityError,
            match="Audit history cannot be modified"
        ):
            conn.execute(
                "UPDATE audit_events SET notes = 'Modified'"
            )

    finally:
        conn.close()


def test_expired_reservation_cannot_be_confirmed(
    tmp_db, notebook, order_a
):
    reservation = res_svc.create_reservation(
        order_id=order_a["id"],
        inventory_id=notebook["id"],
        quantity=20,
        ttl_minutes=0,
        db_path=tmp_db
    )

    with pytest.raises(InvalidStateTransitionError):
        res_svc.confirm_reservation(
            reservation["id"],
            db_path=tmp_db
        )

    count = res_svc.expire_stale_reservations(
        db_path=tmp_db
    )

    assert count == 1

    item = inv_svc.get_inventory_by_id(
        notebook["id"],
        db_path=tmp_db
    )

    assert item["reserved_quantity"] == 0
    assert item["available_quantity"] == 100

    expired = res_svc.get_reservation_by_id(
        reservation["id"],
        db_path=tmp_db
    )

    assert expired["status"] == "EXPIRED"


def test_recursive_triggers_enabled(tmp_db):
    conn = get_connection(tmp_db)

    try:
        result = conn.execute(
            "PRAGMA recursive_triggers"
        ).fetchone()[0]

        assert result == 1

    finally:
        conn.close()


def test_audit_replace_blocked(tmp_db, notebook):
    conn = get_connection(tmp_db)

    try:
        before = conn.execute(
            "SELECT * FROM audit_events ORDER BY id"
        ).fetchall()

        assert len(before) > 0

        with pytest.raises(
            sqlite3.IntegrityError,
            match="Audit history cannot be modified"
        ):
            conn.execute("""
                INSERT OR REPLACE INTO audit_events
                SELECT * FROM audit_events
                WHERE id = (
                    SELECT MIN(id) FROM audit_events
                )
            """)

        after = conn.execute(
            "SELECT * FROM audit_events ORDER BY id"
        ).fetchall()

        assert before == after

    finally:
        conn.close()


def test_database_lock_timeout(
    tmp_db, notebook, order_a, monkeypatch
):
    original_connection = res_svc.get_connection

    def short_timeout_connection(*args, **kwargs):
        conn = original_connection(*args, **kwargs)
        conn.execute("PRAGMA busy_timeout = 200")
        return conn

    monkeypatch.setattr(
        res_svc,
        "get_connection",
        short_timeout_connection
    )

    lock_conn = get_connection(tmp_db)

    try:
        lock_conn.execute("BEGIN IMMEDIATE")

        with pytest.raises(
            sqlite3.OperationalError,
            match="database is locked"
        ):
            res_svc.create_reservation(
                order_id=order_a["id"],
                inventory_id=notebook["id"],
                quantity=10,
                db_path=tmp_db
            )

    finally:
        if lock_conn.in_transaction:
            lock_conn.execute("ROLLBACK")

        lock_conn.close()

    item = inv_svc.get_inventory_by_id(
        notebook["id"],
        db_path=tmp_db
    )

    assert item["reserved_quantity"] == 0
    assert item["available_quantity"] == 100
