"""
test_soft_delete.py — Soft Deletion and Restoration Tests

Covers:
- Soft deletion of inventory, orders, and reservations
- Restoration of soft-deleted records
- Preservation of historical records
- Dependency checks preventing premature deletion
- Restoration does not re-lock stock (for reservations)
"""
import pytest

import app.inventory_service as inv_svc
import app.reservation_service as res_svc
from app.errors import (
    ActiveDependencyError,
    AlreadySoftDeletedError,
    NotSoftDeletedError,
    InvalidStateTransitionError,
)


# ---------------------------------------------------------------------------
# Soft Delete: Reservations
# ---------------------------------------------------------------------------


class TestSoftDeleteReservations:
    def test_soft_delete_expired_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
            ttl_minutes=0,
        )
        res_svc.expire_stale_reservations(db_path=tmp_db)

        deleted = res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)
        assert deleted["deleted_at"] is not None
        assert deleted["status"] == "EXPIRED"

    def test_soft_delete_cancelled_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        deleted = res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)
        assert deleted["deleted_at"] is not None

    def test_cannot_soft_delete_active_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        with pytest.raises(ActiveDependencyError):
            res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)

    def test_cannot_soft_delete_confirmed_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.confirm_reservation(res["id"], db_path=tmp_db)
        with pytest.raises(ActiveDependencyError):
            res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)

    def test_cannot_soft_delete_already_deleted(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)
        with pytest.raises(AlreadySoftDeletedError):
            res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)

    def test_soft_deleted_reservation_not_in_default_list(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)

        reservations = res_svc.get_all_reservations(db_path=tmp_db)
        ids = [r["id"] for r in reservations]
        assert res["id"] not in ids

    def test_soft_deleted_reservation_visible_with_flag(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)

        reservations = res_svc.get_all_reservations(db_path=tmp_db, include_deleted=True)
        ids = [r["id"] for r in reservations]
        assert res["id"] in ids


# ---------------------------------------------------------------------------
# Restoration: Reservations
# ---------------------------------------------------------------------------


class TestRestoreReservations:
    def test_restore_soft_deleted_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)

        restored = res_svc.restore_reservation(res["id"], db_path=tmp_db)
        assert restored["deleted_at"] is None
        assert restored["status"] == "CANCELLED"  # Remains in terminal state

    def test_restore_does_not_re_lock_stock(self, tmp_db, notebook, order_a):
        """
        Restoring a CANCELLED reservation must NOT reserve stock again.
        This is a critical 7-year retention requirement.
        """
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=20,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)

        inv_before = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv_before["reserved_quantity"] == 0

        res_svc.restore_reservation(res["id"], db_path=tmp_db)

        inv_after = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        # Stock must NOT be locked again
        assert inv_after["reserved_quantity"] == 0
        assert inv_after["available_quantity"] == 100

    def test_restore_audit_event_has_note(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)
        res_svc.restore_reservation(res["id"], db_path=tmp_db)

        history = res_svc.get_reservation_history(res["id"], db_path=tmp_db)
        restore_events = [e for e in history if e["event_type"] == "RESTORED"]
        assert len(restore_events) == 1
        assert restore_events[0]["notes"] is not None
        assert "not re-locked" in restore_events[0]["notes"].lower() or "not" in restore_events[0]["notes"].lower()

    def test_cannot_restore_non_deleted(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        with pytest.raises(NotSoftDeletedError):
            res_svc.restore_reservation(res["id"], db_path=tmp_db)


# ---------------------------------------------------------------------------
# Soft Delete: Orders
# ---------------------------------------------------------------------------


class TestSoftDeleteOrders:
    def test_soft_delete_order_with_no_active_reservations(self, tmp_db, order_a):
        deleted = res_svc.soft_delete_order(order_a["id"], db_path=tmp_db)
        assert deleted["deleted_at"] is not None

    def test_cannot_soft_delete_order_with_active_reservation(self, tmp_db, notebook, order_a):
        res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        with pytest.raises(ActiveDependencyError):
            res_svc.soft_delete_order(order_a["id"], db_path=tmp_db)

    def test_can_soft_delete_order_after_cancel(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        deleted = res_svc.soft_delete_order(order_a["id"], db_path=tmp_db)
        assert deleted["deleted_at"] is not None

    def test_restore_order(self, tmp_db, order_a):
        res_svc.soft_delete_order(order_a["id"], db_path=tmp_db)
        restored = res_svc.restore_order(order_a["id"], db_path=tmp_db)
        assert restored["deleted_at"] is None


# ---------------------------------------------------------------------------
# Preservation of Historical Records
# ---------------------------------------------------------------------------


class TestHistoricalPreservation:
    def test_full_lifecycle_audit_trail(self, tmp_db, notebook, order_a):
        """
        Walk through a complete reservation lifecycle and verify every event
        is recorded in the audit table.
        """
        # Reserve
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        # Confirm
        res_svc.confirm_reservation(res["id"], db_path=tmp_db)
        # Cancel
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)
        # Soft delete
        res_svc.soft_delete_reservation(res["id"], db_path=tmp_db)
        # Restore
        res_svc.restore_reservation(res["id"], db_path=tmp_db)

        history = res_svc.get_reservation_history(res["id"], db_path=tmp_db)
        event_types = [e["event_type"] for e in history]

        expected_events = ["RESERVED", "CONFIRMED", "CANCELLED", "SOFT_DELETED", "RESTORED"]
        for expected in expected_events:
            assert expected in event_types, (
                f"Expected event '{expected}' in audit trail. Got: {event_types}"
            )

    def test_created_at_never_changes(self, tmp_db, notebook, order_a):
        """The created_at timestamp must be preserved through all operations."""
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
        )
        original_created_at = res["created_at"]

        res_svc.confirm_reservation(res["id"], db_path=tmp_db)
        res_svc.cancel_reservation(res["id"], db_path=tmp_db)

        final = res_svc.get_reservation_by_id(res["id"], db_path=tmp_db)
        assert final["created_at"] == original_created_at, (
            "created_at was modified. It must remain immutable."
        )
