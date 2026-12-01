"""
reservation_service.py — Core Reservation Engine

This is the heart of the project. It handles:
- Creating reservations (with BEGIN IMMEDIATE to prevent overselling)
- Confirming reservations
- Cancelling reservations
- Expiring stale reservations (called by the scheduler)
- Order management (create, list, get)
- Soft delete and restore for orders and reservations
- Audit event recording for every state transition
"""
import sqlite3
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Dict, Any

from app.database import get_connection
from app.config import DB_PATH, RESERVATION_TTL_MINUTES
from app.errors import (
    InventoryNotFoundError,
    OrderNotFoundError,
    ReservationNotFoundError,
    InsufficientStockError,
    DuplicateReservationError,
    InvalidStateTransitionError,
    ActiveDependencyError,
    AlreadySoftDeletedError,
    NotSoftDeletedError,
)


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _expiry_utc(minutes: int = RESERVATION_TTL_MINUTES) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return dict(row)


# ===========================================================================
# Order Management
# ===========================================================================


def create_order(
    order_ref: str,
    requester_name: str,
    requester_email: Optional[str] = None,
    notes: Optional[str] = None,
    db_path: str = None,
) -> Dict[str, Any]:
    """Create a new supply order."""
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        conn.execute(
            """
            INSERT INTO orders (order_ref, requester_name, requester_email, notes, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'OPEN', ?, ?)
            """,
            (order_ref, requester_name, requester_email, notes, now, now),
        )
        order_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        conn.execute(
            """
            INSERT INTO audit_events (entity_type, entity_id, event_type, new_status, actor, created_at)
            VALUES ('order', ?, 'CREATED', 'OPEN', 'api', ?)
            """,
            (order_id, now),
        )
        conn.execute("COMMIT")
        return get_order_by_id(order_id, db_path)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def get_order_by_id(
    order_id: int,
    db_path: str = None,
    include_deleted: bool = False,
) -> Dict[str, Any]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            raise OrderNotFoundError(f"Order {order_id} not found.")
        d = _row_to_dict(row)
        if not include_deleted and d["deleted_at"] is not None:
            raise OrderNotFoundError(f"Order {order_id} not found (soft-deleted).")
        return d
    finally:
        conn.close()


def get_all_orders(
    db_path: str = None,
    include_deleted: bool = False,
) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        if include_deleted:
            rows = conn.execute("SELECT * FROM orders ORDER BY created_at DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM orders WHERE deleted_at IS NULL ORDER BY created_at DESC"
            ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def soft_delete_order(order_id: int, db_path: str = None) -> Dict[str, Any]:
    """
    Soft-delete an order.
    Rules: order must exist, not already deleted, and have no ACTIVE reservations.
    """
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            raise OrderNotFoundError(f"Order {order_id} not found.")
        d = _row_to_dict(row)
        if d["deleted_at"] is not None:
            raise AlreadySoftDeletedError("Order", order_id)

        active_count = conn.execute(
            "SELECT COUNT(*) FROM reservations WHERE order_id = ? AND status = 'ACTIVE' AND deleted_at IS NULL",
            (order_id,),
        ).fetchone()[0]
        if active_count > 0:
            raise ActiveDependencyError(
                "Order", order_id,
                f"Order has {active_count} active reservation(s). Cancel them first."
            )

        conn.execute(
            "UPDATE orders SET deleted_at = ?, updated_at = ? WHERE id = ?",
            (now, now, order_id),
        )
        conn.execute(
            """
            INSERT INTO audit_events (entity_type, entity_id, event_type, old_status, actor, created_at)
            VALUES ('order', ?, 'SOFT_DELETED', ?, 'api', ?)
            """,
            (order_id, d["status"], now),
        )
        conn.execute("COMMIT")

        row2 = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return _row_to_dict(row2)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def restore_order(order_id: int, db_path: str = None) -> Dict[str, Any]:
    """Restore a soft-deleted order."""
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            raise OrderNotFoundError(f"Order {order_id} not found.")
        d = _row_to_dict(row)
        if d["deleted_at"] is None:
            raise NotSoftDeletedError("Order", order_id)

        conn.execute(
            "UPDATE orders SET deleted_at = NULL, updated_at = ? WHERE id = ?",
            (now, order_id),
        )
        conn.execute(
            """
            INSERT INTO audit_events (entity_type, entity_id, event_type, new_status, actor, created_at)
            VALUES ('order', ?, 'RESTORED', ?, 'api', ?)
            """,
            (order_id, d["status"], now),
        )
        conn.execute("COMMIT")
        return get_order_by_id(order_id, db_path)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


# ===========================================================================
# Reservation — Core Engine
# ===========================================================================


def create_reservation(
    order_id: int,
    inventory_id: int,
    quantity: int,
    db_path: str = None,
    ttl_minutes: int = RESERVATION_TTL_MINUTES,
) -> Dict[str, Any]:
    """
    Reserve inventory against an order.

    CONCURRENCY SAFETY:
    Uses BEGIN IMMEDIATE to acquire a write lock BEFORE checking stock.
    This prevents the classic TOCTOU race condition where two concurrent
    requests both see sufficient stock and both proceed to reserve.

    Steps (all within one atomic transaction):
    1. BEGIN IMMEDIATE  ← write lock acquired
    2. Verify order exists and is OPEN
    3. Verify inventory exists and is not deleted
    4. Check for duplicate active/confirmed reservation
    5. Read available stock
    6. Verify available >= requested
    7. INSERT reservation
    8. UPDATE inventory.reserved_quantity
    9. INSERT audit event
    10. COMMIT  ← write lock released
    """
    now = _now_utc()
    expires_at = _expiry_utc(ttl_minutes)

    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        # --- Step 2: Verify order ---
        order_row = conn.execute(
            "SELECT * FROM orders WHERE id = ? AND deleted_at IS NULL", (order_id,)
        ).fetchone()
        if order_row is None:
            raise OrderNotFoundError(f"Order {order_id} not found or is deleted.")
        if _row_to_dict(order_row)["status"] != "OPEN":
            raise InvalidStateTransitionError(
                order_id,
                _row_to_dict(order_row)["status"],
                "RESERVE",
            )

        # --- Step 3: Verify inventory ---
        inv_row = conn.execute(
            "SELECT * FROM inventory WHERE id = ? AND deleted_at IS NULL", (inventory_id,)
        ).fetchone()
        if inv_row is None:
            raise InventoryNotFoundError(f"Inventory item {inventory_id} not found or is deleted.")
        inv = _row_to_dict(inv_row)

        # --- Step 4: Check for duplicate active reservation ---
        existing = conn.execute(
            """
            SELECT id FROM reservations
            WHERE order_id = ? AND inventory_id = ?
              AND status IN ('ACTIVE', 'CONFIRMED')
              AND deleted_at IS NULL
            """,
            (order_id, inventory_id),
        ).fetchone()
        if existing is not None:
            raise DuplicateReservationError(order_id, inventory_id)

        # --- Step 5 & 6: Check available stock ---
        available = inv["total_quantity"] - inv["reserved_quantity"]
        if available < quantity:
            raise InsufficientStockError(inv["name"], quantity, available)

        # --- Step 7: Insert reservation ---
        conn.execute(
            """
            INSERT INTO reservations
                (order_id, inventory_id, quantity, status, expires_at, created_at, updated_at)
            VALUES (?, ?, ?, 'ACTIVE', ?, ?, ?)
            """,
            (order_id, inventory_id, quantity, expires_at, now, now),
        )
        reservation_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        # --- Step 8: Update reserved_quantity ---
        conn.execute(
            """
            UPDATE inventory
            SET reserved_quantity = reserved_quantity + ?, updated_at = ?
            WHERE id = ?
            """,
            (quantity, now, inventory_id),
        )

        # --- Step 9: Audit event ---
        conn.execute(
            """
            INSERT INTO audit_events
                (entity_type, entity_id, event_type, old_status, new_status, quantity_delta, actor, notes, created_at)
            VALUES ('reservation', ?, 'RESERVED', NULL, 'ACTIVE', ?, 'api',
                    ?, ?)
            """,
            (reservation_id, quantity,
             f"order={order_id}, item={inventory_id}, qty={quantity}", now),
        )

        conn.execute("COMMIT")

        return get_reservation_by_id(reservation_id, db_path)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def confirm_reservation(
    reservation_id: int,
    db_path: str = None,
) -> Dict[str, Any]:
    """
    Confirm a reservation. Transition: ACTIVE → CONFIRMED.
    Stock remains locked. The order is considered fulfilled.
    """
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        now = _now_utc()

        row = conn.execute(
            "SELECT * FROM reservations WHERE id = ? AND deleted_at IS NULL",
            (reservation_id,),
        ).fetchone()
        if row is None:
            raise ReservationNotFoundError(f"Reservation {reservation_id} not found.")

        d = _row_to_dict(row)
        if d["status"] != "ACTIVE":
            raise InvalidStateTransitionError(
                reservation_id, d["status"], "CONFIRMED"
            )

        # Reject confirmation after reservation expiry
        if datetime.fromisoformat(d["expires_at"]) <= datetime.fromisoformat(now):
            raise InvalidStateTransitionError(
                reservation_id, "EXPIRED", "CONFIRMED"
            )

        affected = conn.execute(
            """
            UPDATE reservations
            SET status = 'CONFIRMED', confirmed_at = ?, updated_at = ?
            WHERE id = ? AND status = 'ACTIVE'
            """,
            (now, now, reservation_id),
        ).rowcount

        if affected == 0:
            # Race: expired or cancelled between our read and write
            raise InvalidStateTransitionError(reservation_id, d["status"], "CONFIRMED")

        conn.execute(
            """
            INSERT INTO audit_events
                (entity_type, entity_id, event_type, old_status, new_status, actor, created_at)
            VALUES ('reservation', ?, 'CONFIRMED', 'ACTIVE', 'CONFIRMED', 'api', ?)
            """,
            (reservation_id, now),
        )
        conn.execute("COMMIT")
        return get_reservation_by_id(reservation_id, db_path)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def cancel_reservation(
    reservation_id: int,
    db_path: str = None,
) -> Dict[str, Any]:
    """
    Cancel a reservation. Transitions: ACTIVE/CONFIRMED → CANCELLED.
    Releases reserved stock back to the pool.
    """
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute(
            "SELECT * FROM reservations WHERE id = ? AND deleted_at IS NULL",
            (reservation_id,),
        ).fetchone()
        if row is None:
            raise ReservationNotFoundError(f"Reservation {reservation_id} not found.")

        d = _row_to_dict(row)
        if d["status"] not in ("ACTIVE", "CONFIRMED"):
            raise InvalidStateTransitionError(reservation_id, d["status"], "CANCELLED")

        affected = conn.execute(
            """
            UPDATE reservations
            SET status = 'CANCELLED', cancelled_at = ?, updated_at = ?
            WHERE id = ? AND status IN ('ACTIVE', 'CONFIRMED')
            """,
            (now, now, reservation_id),
        ).rowcount

        if affected == 0:
            raise InvalidStateTransitionError(reservation_id, d["status"], "CANCELLED")

        # Release stock
        conn.execute(
            """
            UPDATE inventory
            SET reserved_quantity = reserved_quantity - ?, updated_at = ?
            WHERE id = ?
            """,
            (d["quantity"], now, d["inventory_id"]),
        )

        conn.execute(
            """
            INSERT INTO audit_events
                (entity_type, entity_id, event_type, old_status, new_status,
                 quantity_delta, actor, created_at)
            VALUES ('reservation', ?, 'CANCELLED', ?, 'CANCELLED', ?, 'api', ?)
            """,
            (reservation_id, d["status"], -d["quantity"], now),
        )
        conn.execute("COMMIT")
        return get_reservation_by_id(reservation_id, db_path)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


# ===========================================================================
# Automatic Expiry (called by scheduler)
# ===========================================================================


def expire_stale_reservations(db_path: str = None) -> int:
    """
    Find all ACTIVE reservations past their expires_at timestamp and expire them.
    Released stock is returned to the available pool.

    Returns the number of reservations expired.

    SAFETY:
    - Uses BEGIN IMMEDIATE so no other writer can interfere.
    - Uses WHERE status = 'ACTIVE' so confirmed/cancelled reservations are skipped.
    - If a concurrent confirm just beat us, our UPDATE finds 0 rows and skips.
    """
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        expired_rows = conn.execute(
            """
            SELECT id, inventory_id, quantity FROM reservations
            WHERE status = 'ACTIVE'
              AND expires_at <= ?
              AND deleted_at IS NULL
            """,
            (now,),
        ).fetchall()

        count = 0
        for row in expired_rows:
            rid, inv_id, qty = row["id"], row["inventory_id"], row["quantity"]

            affected = conn.execute(
                """
                UPDATE reservations
                SET status = 'EXPIRED', expired_at = ?, updated_at = ?
                WHERE id = ? AND status = 'ACTIVE'
                """,
                (now, now, rid),
            ).rowcount

            if affected == 0:
                # Already confirmed or cancelled by another transaction
                continue

            conn.execute(
                """
                UPDATE inventory
                SET reserved_quantity = reserved_quantity - ?, updated_at = ?
                WHERE id = ?
                """,
                (qty, now, inv_id),
            )

            conn.execute(
                """
                INSERT INTO audit_events
                    (entity_type, entity_id, event_type, old_status, new_status,
                     quantity_delta, actor, created_at)
                VALUES ('reservation', ?, 'EXPIRED', 'ACTIVE', 'EXPIRED', ?, 'scheduler', ?)
                """,
                (rid, -qty, now),
            )
            count += 1

        conn.execute("COMMIT")
        return count
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


# ===========================================================================
# Reservation Queries
# ===========================================================================


def get_reservation_by_id(
    reservation_id: int,
    db_path: str = None,
    include_deleted: bool = False,
) -> Dict[str, Any]:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM reservations WHERE id = ?", (reservation_id,)
        ).fetchone()
        if row is None:
            raise ReservationNotFoundError(f"Reservation {reservation_id} not found.")
        d = _row_to_dict(row)
        if not include_deleted and d["deleted_at"] is not None:
            raise ReservationNotFoundError(
                f"Reservation {reservation_id} not found (soft-deleted)."
            )
        return d
    finally:
        conn.close()


def get_all_reservations(
    db_path: str = None,
    status: Optional[str] = None,
    order_id: Optional[int] = None,
    inventory_id: Optional[int] = None,
    include_deleted: bool = False,
) -> List[Dict[str, Any]]:
    """List reservations with optional filters."""
    conn = get_connection(db_path)
    try:
        conditions = []
        params = []

        if not include_deleted:
            conditions.append("deleted_at IS NULL")
        if status:
            conditions.append("status = ?")
            params.append(status)
        if order_id:
            conditions.append("order_id = ?")
            params.append(order_id)
        if inventory_id:
            conditions.append("inventory_id = ?")
            params.append(inventory_id)

        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        rows = conn.execute(
            f"SELECT * FROM reservations {where} ORDER BY created_at DESC",
            params,
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def get_reservation_history(
    reservation_id: int,
    db_path: str = None,
) -> List[Dict[str, Any]]:
    """Return audit events for a reservation."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT * FROM audit_events
            WHERE entity_type = 'reservation' AND entity_id = ?
            ORDER BY created_at
            """,
            (reservation_id,),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


# ===========================================================================
# Soft Delete and Restore for Reservations
# ===========================================================================


def soft_delete_reservation(
    reservation_id: int,
    db_path: str = None,
) -> Dict[str, Any]:
    """
    Soft-delete a reservation.
    Only terminal reservations (CANCELLED, EXPIRED) can be soft-deleted.
    """
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute(
            "SELECT * FROM reservations WHERE id = ?", (reservation_id,)
        ).fetchone()
        if row is None:
            raise ReservationNotFoundError(f"Reservation {reservation_id} not found.")

        d = _row_to_dict(row)
        if d["deleted_at"] is not None:
            raise AlreadySoftDeletedError("Reservation", reservation_id)
        if d["status"] not in ("CANCELLED", "EXPIRED"):
            raise ActiveDependencyError(
                "Reservation", reservation_id,
                f"Only CANCELLED or EXPIRED reservations can be soft-deleted. "
                f"Current status: {d['status']}."
            )

        conn.execute(
            "UPDATE reservations SET deleted_at = ?, updated_at = ? WHERE id = ?",
            (now, now, reservation_id),
        )
        conn.execute(
            """
            INSERT INTO audit_events
                (entity_type, entity_id, event_type, old_status, actor, created_at)
            VALUES ('reservation', ?, 'SOFT_DELETED', ?, 'api', ?)
            """,
            (reservation_id, d["status"], now),
        )
        conn.execute("COMMIT")

        row2 = conn.execute(
            "SELECT * FROM reservations WHERE id = ?", (reservation_id,)
        ).fetchone()
        return _row_to_dict(row2)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def restore_reservation(
    reservation_id: int,
    db_path: str = None,
) -> Dict[str, Any]:
    """
    Restore a soft-deleted reservation.
    Does NOT re-lock stock — the reservation remains in its terminal state.
    """
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute(
            "SELECT * FROM reservations WHERE id = ?", (reservation_id,)
        ).fetchone()
        if row is None:
            raise ReservationNotFoundError(f"Reservation {reservation_id} not found.")

        d = _row_to_dict(row)
        if d["deleted_at"] is None:
            raise NotSoftDeletedError("Reservation", reservation_id)

        conn.execute(
            "UPDATE reservations SET deleted_at = NULL, updated_at = ? WHERE id = ?",
            (now, reservation_id),
        )
        conn.execute(
            """
            INSERT INTO audit_events
                (entity_type, entity_id, event_type, new_status, actor, notes, created_at)
            VALUES ('reservation', ?, 'RESTORED', ?, 'api',
                    'Historical record restored. Stock NOT re-locked.', ?)
            """,
            (reservation_id, d["status"], now),
        )
        conn.execute("COMMIT")
        return get_reservation_by_id(reservation_id, db_path, include_deleted=False)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
