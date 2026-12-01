"""
test_reservations.py — Reservation Lifecycle Tests

Covers:
- Successful reservation
- Insufficient stock
- Negative / zero quantities
- Duplicate reservation requests
- Successful confirmation
- Successful cancellation
- Repeated cancellation / expiration
- Reservation history preservation
- Transaction rollback
"""
import pytest
import sqlite3

import app.reservation_service as res_svc
import app.inventory_service as inv_svc
from app.errors import (
    InsufficientStockError,
    DuplicateReservationError,
    InvalidStateTransitionError,
    OrderNotFoundError,
    ReservationNotFoundError,
    ActiveDependencyError,
    AlreadySoftDeletedError,
    NotSoftDeletedError,
)


# ---------------------------------------------------------------------------
# Test: Successful Reservation
# ---------------------------------------------------------------------------


class TestSuccessfulReservation:
    def test_reserve_reduces_available(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=30,
            db_path=tmp_db,
        )
        assert res["status"] == "ACTIVE"
        assert res["quantity"] == 30

        inv = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv["reserved_quantity"] == 30
        assert inv["available_quantity"] == 70

    def test_reserve_exact_available(self, tmp_db, notebook, order_a):
        """Should succeed when reserving exactly the available quantity."""
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=100,
            db_path=tmp_db,
        )
        assert res["status"] == "ACTIVE"
        inv = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv["available_quantity"] == 0

    def test_reserve_creates_audit_event(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        history = res_svc.get_reservation_history(res["id"], db_path=tmp_db)
        assert len(history) == 1
        assert history[0]["event_type"] == "RESERVED"
        assert history[0]["quantity_delta"] == 10

    def test_reserve_expires_at_is_set(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        assert res["expires_at"] is not None


# ---------------------------------------------------------------------------
# Test: Insufficient Stock
# ---------------------------------------------------------------------------


class TestInsufficientStock:
    def test_over_reserve_raises(self, tmp_db, notebook, order_a):
        """Cannot reserve more than available."""
        with pytest.raises(InsufficientStockError) as exc_info:
            res_svc.create_reservation(
                order_id=order_a["id"],
                inventory_id=notebook["id"],
                quantity=101,
                db_path=tmp_db,
            )
        err = exc_info.value
        assert err.requested == 101
        assert err.available == 100

    def test_stock_unchanged_after_failed_reserve(self, tmp_db, notebook, order_a):
        """After a failed reservation, inventory must be unchanged (rollback)."""
        with pytest.raises(InsufficientStockError):
            res_svc.create_reservation(
                order_id=order_a["id"],
                inventory_id=notebook["id"],
                quantity=999,
                db_path=tmp_db,
            )
        inv = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv["reserved_quantity"] == 0
        assert inv["available_quantity"] == 100

    def test_no_reservation_created_after_failure(self, tmp_db, notebook, order_a):
        with pytest.raises(InsufficientStockError):
            res_svc.create_reservation(
                order_id=order_a["id"],
                inventory_id=notebook["id"],
                quantity=999,
                db_path=tmp_db,
            )
        reservations = res_svc.get_all_reservations(db_path=tmp_db)
        assert len(reservations) == 0


# ---------------------------------------------------------------------------
# Test: Invalid Quantities (Pydantic level + DB level)
# ---------------------------------------------------------------------------


class TestInvalidQuantities:
    def test_zero_quantity_in_db_raises(self, tmp_db, notebook, order_a):
        """The DB CHECK constraint prevents quantity = 0."""
        from app.database import get_connection
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc).isoformat()
        expires = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
        conn = get_connection(tmp_db)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "INSERT INTO reservations (order_id, inventory_id, quantity, expires_at, created_at, updated_at) "
                    "VALUES (?, ?, 0, ?, ?, ?)",
                    (order_a["id"], notebook["id"], expires, now, now),
                )
                conn.execute("COMMIT")
        finally:
            conn.execute("ROLLBACK")
            conn.close()

    def test_negative_quantity_in_db_raises(self, tmp_db, notebook, order_a):
        """DB CHECK constraint prevents negative quantity."""
        from app.database import get_connection
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc).isoformat()
        expires = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
        conn = get_connection(tmp_db)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "INSERT INTO reservations (order_id, inventory_id, quantity, expires_at, created_at, updated_at) "
                    "VALUES (?, ?, -5, ?, ?, ?)",
                    (order_a["id"], notebook["id"], expires, now, now),
                )
                conn.execute("COMMIT")
        finally:
            conn.execute("ROLLBACK")
            conn.close()


# ---------------------------------------------------------------------------
# Test: Duplicate Reservations
# ---------------------------------------------------------------------------


class TestDuplicateReservations:
    def test_duplicate_active_reservation_raises(self, tmp_db, notebook, order_a):
        res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        with pytest.raises(DuplicateReservationError):
            res_svc.create_reservation(
                order_id=order_a["id"],
                inventory_id=notebook["id"],
                quantity=5,
                db_path=tmp_db,
            )

    def test_different_items_same_order_allowed(self, tmp_db, notebook, pencil, order_a):
        r1 = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        r2 = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=pencil["id"],
            quantity=20,
            db_path=tmp_db,
        )
        assert r1["status"] == "ACTIVE"
        assert r2["status"] == "ACTIVE"

    def test_same_item_different_orders_allowed(self, tmp_db, notebook, order_a, order_b):
        r1 = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        r2 = res_svc.create_reservation(
            order_id=order_b["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        assert r1["status"] == "ACTIVE"
        assert r2["status"] == "ACTIVE"

    def test_can_reserve_again_after_cancel(self, tmp_db, notebook, order_a):
        """After cancelling, the same (order, item) pair should be reservable again."""
        r1 = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(r1["id"], db_path=tmp_db)
        r2 = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        assert r2["status"] == "ACTIVE"


# ---------------------------------------------------------------------------
# Test: Confirm Reservation
# ---------------------------------------------------------------------------


class TestConfirmReservation:
    def test_confirm_active_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=20,
            db_path=tmp_db,
        )
        confirmed = res_svc.confirm_reservation(res["id"], db_path=tmp_db)
        assert confirmed["status"] == "CONFIRMED"
        assert confirmed["confirmed_at"] is not None

    def test_stock_still_locked_after_confirm(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=20,
            db_path=tmp_db,
        )
        res_svc.confirm_reservation(res["id"], db_path=tmp_db)
        inv = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        # Stock remains committed (reserved_quantity unchanged)
        assert inv["reserved_quantity"] == 20
        assert inv["available_quantity"] == 80

    def test_cannot_confirm_already_confirmed(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.confirm_reservation(res["id"], db_path=tmp_db)
        with pytest.raises(InvalidStateTransitionError):
            res_svc.confirm_reservation(res["id"], db_path=tmp_db)

    def test_cannot_confirm_cancelled(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        with pytest.raises(InvalidStateTransitionError):
            res_svc.confirm_reservation(res["id"], db_path=tmp_db)

    def test_audit_event_on_confirm(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.confirm_reservation(res["id"], db_path=tmp_db)
        history = res_svc.get_reservation_history(res["id"], db_path=tmp_db)
        event_types = [e["event_type"] for e in history]
        assert "CONFIRMED" in event_types


# ---------------------------------------------------------------------------
# Test: Cancel Reservation
# ---------------------------------------------------------------------------


class TestCancelReservation:
    def test_cancel_active_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=15,
            db_path=tmp_db,
        )
        cancelled = res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        assert cancelled["status"] == "CANCELLED"
        assert cancelled["cancelled_at"] is not None

    def test_cancel_releases_stock(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=40,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        inv = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv["reserved_quantity"] == 0
        assert inv["available_quantity"] == 100

    def test_cancel_confirmed_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        res_svc.confirm_reservation(res["id"], db_path=tmp_db)
        cancelled = res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        assert cancelled["status"] == "CANCELLED"
        inv = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv["reserved_quantity"] == 0

    def test_cannot_cancel_already_cancelled(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        with pytest.raises(InvalidStateTransitionError):
            res_svc.cancel_reservation(res["id"], db_path=tmp_db)

    def test_cannot_cancel_expired(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
            ttl_minutes=0,  # Expire immediately
        )
        res_svc.expire_stale_reservations(db_path=tmp_db)
        with pytest.raises(InvalidStateTransitionError):
            res_svc.cancel_reservation(res["id"], db_path=tmp_db)

    def test_audit_event_on_cancel(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        history = res_svc.get_reservation_history(res["id"], db_path=tmp_db)
        event_types = [e["event_type"] for e in history]
        assert "CANCELLED" in event_types


# ---------------------------------------------------------------------------
# Test: Transaction Rollback
# ---------------------------------------------------------------------------


class TestTransactionRollback:
    def test_rollback_on_insufficient_stock(self, tmp_db, notebook, order_a):
        """Verify inventory is unchanged after a failed reservation transaction."""
        inv_before = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        with pytest.raises(InsufficientStockError):
            res_svc.create_reservation(
                order_id=order_a["id"],
                inventory_id=notebook["id"],
                quantity=101,
                db_path=tmp_db,
            )
        inv_after = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv_after["reserved_quantity"] == inv_before["reserved_quantity"]
        assert inv_after["available_quantity"] == inv_before["available_quantity"]

    def test_reserved_quantity_never_negative(self, tmp_db, notebook, order_a):
        """Demonstrate the DB CHECK constraint prevents reserved_quantity < 0."""
        from app.database import get_connection
        conn = get_connection(tmp_db)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE inventory SET reserved_quantity = -1 WHERE id = ?",
                    (notebook["id"],),
                )
                conn.execute("COMMIT")
        finally:
            conn.execute("ROLLBACK")
            conn.close()
