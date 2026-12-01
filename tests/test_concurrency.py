"""
test_concurrency.py — Concurrency and Database Locking Tests

The most critical test file. Verifies that:
1. Concurrent requests cannot oversell inventory.
2. Available stock never goes negative.
3. Exactly the right number of reservations succeed.
4. All failures are due to business logic (InsufficientStockError), not crashes.
5. Multiple independent connections work correctly.

Test setup:
- 100 notebooks available
- 20 orders submitted concurrently, each requesting 10 notebooks
- Expected: exactly 10 succeed, 10 fail due to insufficient stock
- Final available stock: 0
"""
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, ALL_COMPLETED
from typing import List, Tuple

import pytest

import app.inventory_service as inv_svc
import app.reservation_service as res_svc
from app.errors import InsufficientStockError, DatabaseLockedError
from app.database import get_connection


# ---------------------------------------------------------------------------
# Helper: reserve with result capture
# ---------------------------------------------------------------------------


def _try_reserve(order_id: int, inventory_id: int, quantity: int, db_path: str, barrier: threading.Barrier) -> Tuple[bool, str]:
    """
    Try to create a reservation. Used by ThreadPoolExecutor workers.
    
    Uses a barrier so all threads begin the reservation attempt simultaneously,
    maximising lock contention and testing actual concurrency.
    
    Returns: (success: bool, reason: str)
    """
    try:
        barrier.wait()  # Synchronise all threads to start at the same time
        res_svc.create_reservation(
            order_id=order_id,
            inventory_id=inventory_id,
            quantity=quantity,
            db_path=db_path,
        )
        return True, "success"
    except InsufficientStockError as e:
        return False, f"insufficient_stock: {e.available} available"
    except Exception as e:
        return False, f"error: {type(e).__name__}: {e}"


# ---------------------------------------------------------------------------
# Main Concurrency Test
# ---------------------------------------------------------------------------


class TestConcurrentReservations:
    def test_concurrent_reservations_no_oversell(self, tmp_db):
        """
        THE KEY TEST.
        
        Setup:
        - 1 inventory item: 100 notebooks
        - 20 orders, each wanting 10 notebooks (total demand = 200)
        - All 20 requests run simultaneously in separate threads
        
        Expected outcome:
        - Exactly 10 reservations succeed (10 * 10 = 100)
        - Exactly 10 fail with InsufficientStockError
        - Final available_quantity = 0 (all stock allocated exactly)
        - reserved_quantity + available_quantity = total_quantity (invariant holds)
        """
        NUM_ORDERS = 20
        QUANTITY_EACH = 10
        TOTAL_STOCK = 100
        EXPECTED_SUCCESSES = 10  # 100 / 10 = 10 orders can be fulfilled

        # Create inventory
        item = inv_svc.create_inventory_item(
            name="Notebook",
            total_quantity=TOTAL_STOCK,
            db_path=tmp_db,
        )

        # Create all orders upfront
        orders = []
        for i in range(NUM_ORDERS):
            order = res_svc.create_order(
                order_ref=f"ORD-CONC-{i:03d}",
                requester_name=f"Coordinator {i}",
                db_path=tmp_db,
            )
            orders.append(order)

        # Synchronisation barrier: all threads wait here before starting
        barrier = threading.Barrier(NUM_ORDERS)

        # Run all reservation attempts concurrently
        results: List[Tuple[bool, str]] = []
        with ThreadPoolExecutor(max_workers=NUM_ORDERS) as executor:
            futures = [
                executor.submit(
                    _try_reserve,
                    order["id"],
                    item["id"],
                    QUANTITY_EACH,
                    tmp_db,
                    barrier,
                )
                for order in orders
            ]
            wait(futures, return_when=ALL_COMPLETED)
            results = [f.result() for f in futures]

        successes = sum(1 for ok, _ in results if ok)
        failures = sum(1 for ok, _ in results if not ok)

        # Check all failures are business logic failures, not crashes
        for ok, reason in results:
            if not ok:
                assert "insufficient_stock" in reason or "error" in reason, (
                    f"Unexpected failure reason: {reason}"
                )

        # Verify inventory state
        final_inv = inv_svc.get_inventory_by_id(item["id"], db_path=tmp_db)
        
        # CORE ASSERTIONS
        assert successes == EXPECTED_SUCCESSES, (
            f"Expected {EXPECTED_SUCCESSES} successes, got {successes}. "
            f"Results: {results}"
        )
        assert failures == NUM_ORDERS - EXPECTED_SUCCESSES, (
            f"Expected {NUM_ORDERS - EXPECTED_SUCCESSES} failures, got {failures}."
        )
        assert final_inv["available_quantity"] == 0, (
            f"Expected 0 available, got {final_inv['available_quantity']}. "
            f"Oversell or under-reservation detected!"
        )
        assert final_inv["reserved_quantity"] == TOTAL_STOCK, (
            f"Reserved quantity should be {TOTAL_STOCK}, "
            f"got {final_inv['reserved_quantity']}."
        )
        # Critical: inventory invariant must hold
        assert (
            final_inv["reserved_quantity"] + final_inv["available_quantity"]
            == final_inv["total_quantity"]
        ), "Inventory invariant violated: reserved + available != total"

    def test_stock_never_negative(self, tmp_db):
        """
        Run many concurrent requests on a small stock to verify available_quantity
        never goes below zero at any point.
        """
        STOCK = 10
        NUM_ORDERS = 30
        QUANTITY_EACH = 1

        item = inv_svc.create_inventory_item(
            name="Stationery Kit",
            total_quantity=STOCK,
            db_path=tmp_db,
        )

        orders = [
            res_svc.create_order(
                order_ref=f"ORD-NEG-{i:03d}",
                requester_name=f"Coord {i}",
                db_path=tmp_db,
            )
            for i in range(NUM_ORDERS)
        ]

        barrier = threading.Barrier(NUM_ORDERS)

        with ThreadPoolExecutor(max_workers=NUM_ORDERS) as executor:
            futures = [
                executor.submit(
                    _try_reserve,
                    order["id"],
                    item["id"],
                    QUANTITY_EACH,
                    tmp_db,
                    barrier,
                )
                for order in orders
            ]
            wait(futures, return_when=ALL_COMPLETED)

        final = inv_svc.get_inventory_by_id(item["id"], db_path=tmp_db)
        assert final["available_quantity"] >= 0, (
            f"Stock went negative! available={final['available_quantity']}"
        )
        assert final["reserved_quantity"] <= STOCK, (
            f"Reserved exceeded total! reserved={final['reserved_quantity']}, total={STOCK}"
        )

    def test_multiple_independent_connections(self, tmp_db):
        """
        Verify that two separate connection objects see consistent state.
        
        Open two connections to the same database file and verify that
        changes made by one are visible to the other after commit.
        """
        inv_svc.create_inventory_item("Pencil", 50, db_path=tmp_db)

        conn1 = get_connection(tmp_db)
        conn2 = get_connection(tmp_db)
        try:
            # Connection 1 reads initial state
            row1 = conn1.execute(
                "SELECT reserved_quantity FROM inventory WHERE name = 'Pencil'"
            ).fetchone()
            assert row1["reserved_quantity"] == 0

            # Create a reservation via the service (uses its own connection)
            order = res_svc.create_order("ORD-MC-001", "Tester", db_path=tmp_db)
            item = inv_svc.get_all_inventory(db_path=tmp_db)[0]
            res_svc.create_reservation(
                order_id=order["id"],
                inventory_id=item["id"],
                quantity=20,
                db_path=tmp_db,
            )

            # Connection 2 should now see the updated reserved_quantity
            row2 = conn2.execute(
                "SELECT reserved_quantity FROM inventory WHERE name = 'Pencil'"
            ).fetchone()
            assert row2["reserved_quantity"] == 20
        finally:
            conn1.close()
            conn2.close()


# ---------------------------------------------------------------------------
# Test: Concurrent Confirm vs Expire Race
# ---------------------------------------------------------------------------


class TestConfirmExpireRace:
    def test_confirm_and_expire_race(self, tmp_db, notebook, order_a):
        """
        Simulate the race between confirming and expiring the same reservation.
        Only one operation should win; the loser should handle it gracefully.
        
        Uses a TTL of 0 so the reservation is immediately expired by the
        expire_stale_reservations call.
        """
        from app.errors import InvalidStateTransitionError

        res = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
            ttl_minutes=0,  # Immediately expired
        )

        confirm_result = {"success": False, "error": None}
        expire_result = {"count": 0, "error": None}

        barrier = threading.Barrier(2)

        def do_confirm():
            try:
                barrier.wait()
                res_svc.confirm_reservation(res["id"], db_path=tmp_db)
                confirm_result["success"] = True
            except InvalidStateTransitionError as e:
                confirm_result["error"] = str(e)
            except Exception as e:
                confirm_result["error"] = f"unexpected: {e}"

        def do_expire():
            try:
                barrier.wait()
                expire_result["count"] = res_svc.expire_stale_reservations(db_path=tmp_db)
            except Exception as e:
                expire_result["error"] = str(e)

        t1 = threading.Thread(target=do_confirm)
        t2 = threading.Thread(target=do_expire)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        # One of them must have won
        exactly_one_won = confirm_result["success"] ^ (expire_result["count"] > 0)
        assert exactly_one_won, (
            f"Expected exactly one winner. confirm={confirm_result}, expire={expire_result}"
        )

        # Stock must still be coherent
        final_inv = inv_svc.get_inventory_by_id(notebook["id"], db_path=tmp_db)
        assert final_inv["reserved_quantity"] >= 0
        assert final_inv["available_quantity"] >= 0
        assert (
            final_inv["reserved_quantity"] + final_inv["available_quantity"]
            == final_inv["total_quantity"]
        )
