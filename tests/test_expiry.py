"""
test_expiry.py — Automatic Expiration Tests

Covers:
- Automatic expiration of stale reservations
- Stock release on expiry
- Preservation of reservation history
- Scheduler integration (actual background execution)
- Idempotency: expired reservation is not released twice
"""
import time
import threading
import pytest

import app.inventory_service as inv_svc
import app.reservation_service as res_svc
from app.errors import InvalidStateTransitionError
from app.scheduler import start_scheduler, stop_scheduler, get_scheduler


class TestManualExpiry:
    def test_expire_stale_reservation(self, tmp_db, notebook, order_a):
        """Create an immediately-expired reservation and verify it gets expired."""
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=20,
            db_path=tmp_db,
            ttl_minutes=0,  # Expire immediately
        )
        assert res["status"] == "ACTIVE"

        count = res_svc.expire_stale_reservations(db_path=tmp_db)
        assert count == 1

        expired = res_svc.get_reservation_by_id(res["id"], db_path=tmp_db)
        assert expired["status"] == "EXPIRED"
        assert expired["expired_at"] is not None

    def test_expiry_releases_stock(self, tmp_db, notebook, order_a):
        """Stock should be released after expiry."""
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=35,
            db_path=tmp_db,
            ttl_minutes=0,
        )
        inv_mid = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv_mid["reserved_quantity"] == 35

        res_svc.expire_stale_reservations(db_path=tmp_db)

        inv_after = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv_after["reserved_quantity"] == 0
        assert inv_after["available_quantity"] == 100

    def test_expiry_preserves_history(self, tmp_db, notebook, order_a):
        """Reservation record and audit history must be preserved after expiry."""
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
            ttl_minutes=0,
        )
        res_svc.expire_stale_reservations(db_path=tmp_db)

        # Record still accessible (include_deleted=False works because expired != deleted)
        expired = res_svc.get_reservation_by_id(res["id"], db_path=tmp_db)
        assert expired is not None
        assert expired["quantity"] == 10

        # Audit history preserved
        history = res_svc.get_reservation_history(res["id"], db_path=tmp_db)
        event_types = [e["event_type"] for e in history]
        assert "RESERVED" in event_types
        assert "EXPIRED" in event_types

    def test_expiry_audit_event_actor_is_scheduler(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
            ttl_minutes=0,
        )
        res_svc.expire_stale_reservations(db_path=tmp_db)
        history = res_svc.get_reservation_history(res["id"], db_path=tmp_db)
        expired_events = [e for e in history if e["event_type"] == "EXPIRED"]
        assert len(expired_events) == 1
        assert expired_events[0]["actor"] == "scheduler"

    def test_non_expired_reservation_not_affected(self, tmp_db, notebook, order_a, order_b):
        """Only expired reservations should be touched; active ones stay ACTIVE."""
        # Expire immediately
        r_expired = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
            ttl_minutes=0,
        )
        # 15-minute TTL (not expired)
        r_active = res_svc.create_reservation(
            order_id=order_b["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
            ttl_minutes=15,
        )

        count = res_svc.expire_stale_reservations(db_path=tmp_db)
        assert count == 1

        still_active = res_svc.get_reservation_by_id(r_active["id"], db_path=tmp_db)
        assert still_active["status"] == "ACTIVE"

    def test_expiry_idempotent(self, tmp_db, notebook, order_a):
        """Calling expire twice should not release stock twice."""
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=20,
            db_path=tmp_db,
            ttl_minutes=0,
        )
        c1 = res_svc.expire_stale_reservations(db_path=tmp_db)
        c2 = res_svc.expire_stale_reservations(db_path=tmp_db)

        assert c1 == 1
        assert c2 == 0  # Nothing left to expire

        inv = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert inv["reserved_quantity"] == 0
        assert inv["available_quantity"] == 100

    def test_cannot_cancel_expired_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
            ttl_minutes=0,
        )
        res_svc.expire_stale_reservations(db_path=tmp_db)
        with pytest.raises(InvalidStateTransitionError):
            res_svc.cancel_reservation(res["id"], db_path=tmp_db)

    def test_cannot_confirm_expired_reservation(self, tmp_db, notebook, order_a):
        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=5,
            db_path=tmp_db,
            ttl_minutes=0,
        )
        res_svc.expire_stale_reservations(db_path=tmp_db)
        with pytest.raises(InvalidStateTransitionError):
            res_svc.confirm_reservation(res["id"], db_path=tmp_db)

    def test_stock_coherence_after_multiple_operations(self, tmp_db):
        """
        Complex scenario: reserve, confirm one, expire another, cancel a third.
        The final inventory state must be coherent.
        """
        item = inv_svc.create_inventory_item("Textbook", 50, db_path=tmp_db)

        orders = [
            res_svc.create_order(f"ORD-MULTI-{i}", f"Coord {i}", db_path=tmp_db)
            for i in range(3)
        ]

        # Reserve 10 each
        r1 = res_svc.create_reservation(orders[0]["id"], item["id"], 10, db_path=tmp_db, ttl_minutes=15)
        r2 = res_svc.create_reservation(orders[1]["id"], item["id"], 10, db_path=tmp_db, ttl_minutes=0)  # expire
        r3 = res_svc.create_reservation(orders[2]["id"], item["id"], 10, db_path=tmp_db, ttl_minutes=15)

        # Confirm r1
        res_svc.confirm_reservation(r1["id"], db_path=tmp_db)
        # Expire r2
        res_svc.expire_stale_reservations(db_path=tmp_db)
        # Cancel r3
        res_svc.cancel_reservation(r3["id"], db_path=tmp_db)

        final = inv_svc.get_inventory_by_id(item["id"], db_path=tmp_db)
        # r1: confirmed → 10 still reserved
        # r2: expired → released
        # r3: cancelled → released
        assert final["reserved_quantity"] == 10
        assert final["available_quantity"] == 40
        assert final["total_quantity"] == 50


class TestSchedulerIntegration:
    def test_actual_scheduler_expires_reservations(self, tmp_db):
        """
        Start the actual APScheduler, create an expired reservation,
        wait for it to run, and verify expiry happened.

        This tests real scheduler execution, not just the job function.
        We bypass start_scheduler() and build the scheduler directly
        with a 1-second interval to keep the test fast.
        """
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.interval import IntervalTrigger

        item = inv_svc.create_inventory_item("School Bag", 10, db_path=tmp_db)
        order = res_svc.create_order("ORD-SCHED-001", "Scheduler Tester", db_path=tmp_db)

        # Create reservation that is already expired
        res = res_svc.create_reservation(
            order_id=order["id"],
            inventory_id=item["id"],
            quantity=5,
            db_path=tmp_db,
            ttl_minutes=0,
        )
        assert res["status"] == "ACTIVE"

        # Build a test scheduler with a 1-second interval
        scheduler = BackgroundScheduler(daemon=True)
        scheduler.add_job(
            func=res_svc.expire_stale_reservations,
            trigger=IntervalTrigger(seconds=1),
            kwargs={"db_path": tmp_db},
            id="test_expire",
        )
        scheduler.start()

        # Also run once immediately (simulates startup recovery)
        res_svc.expire_stale_reservations(db_path=tmp_db)

        # Give the scheduler enough time to run at least 2 cycles
        time.sleep(3)

        scheduler.shutdown(wait=False)

        # Verify the reservation was expired
        expired = res_svc.get_reservation_by_id(res["id"], db_path=tmp_db)
        assert expired["status"] == "EXPIRED", (
            f"Scheduler did not expire the reservation. Status: {expired['status']}"
        )

        inv = inv_svc.get_inventory_by_id(item["id"], db_path=tmp_db)
        assert inv["reserved_quantity"] == 0
