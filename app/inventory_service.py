"""
inventory_service.py — Inventory CRUD and Soft Delete/Restore

Provides all business logic for managing inventory items:
- Adding, listing, and updating inventory
- Viewing available vs reserved quantities
- Soft deletion (with dependency checks)
- Restoration of soft-deleted records
- Audit event recording
"""
import sqlite3
from datetime import datetime, timezone
from typing import List, Optional, Dict, Any

from app.database import get_connection
from app.config import DB_PATH
from app.errors import (
    InventoryNotFoundError,
    ActiveDependencyError,
    AlreadySoftDeletedError,
    NotSoftDeletedError,
)


def _now_utc() -> str:
    """Return current UTC time as ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    """Convert a sqlite3.Row to a plain dict."""
    return dict(row)


def _add_available_quantity(row_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Add computed available_quantity field."""
    row_dict["available_quantity"] = (
        row_dict["total_quantity"] - row_dict["reserved_quantity"]
    )
    return row_dict


# ---------------------------------------------------------------------------
# Read operations
# ---------------------------------------------------------------------------


def get_all_inventory(
    db_path: str = None,
    include_deleted: bool = False,
) -> List[Dict[str, Any]]:
    """Return all inventory items (excluding soft-deleted by default)."""
    conn = get_connection(db_path)
    try:
        if include_deleted:
            rows = conn.execute(
                "SELECT * FROM inventory ORDER BY name"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM inventory WHERE deleted_at IS NULL ORDER BY name"
            ).fetchall()
        return [_add_available_quantity(_row_to_dict(r)) for r in rows]
    finally:
        conn.close()


def get_inventory_by_id(
    inventory_id: int,
    db_path: str = None,
    include_deleted: bool = False,
) -> Dict[str, Any]:
    """
    Return a single inventory item by ID.
    Raises InventoryNotFoundError if not found (or soft-deleted when include_deleted=False).
    """
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM inventory WHERE id = ?", (inventory_id,)
        ).fetchone()

        if row is None:
            raise InventoryNotFoundError(
                f"Inventory item {inventory_id} not found."
            )

        d = _row_to_dict(row)
        if not include_deleted and d["deleted_at"] is not None:
            raise InventoryNotFoundError(
                f"Inventory item {inventory_id} not found (soft-deleted)."
            )

        return _add_available_quantity(d)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Write operations
# ---------------------------------------------------------------------------


def create_inventory_item(
    name: str,
    total_quantity: int,
    description: Optional[str] = None,
    unit: str = "piece",
    db_path: str = None,
) -> Dict[str, Any]:
    """
    Insert a new inventory item and record an audit event.
    Raises sqlite3.IntegrityError if name already exists.
    """
    if total_quantity <= 0:
        raise ValueError("Total quantity must be a greater than zero.")
    
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        conn.execute(
            """
            INSERT INTO inventory (name, description, total_quantity, reserved_quantity, unit, created_at, updated_at)
            VALUES (?, ?, ?, 0, ?, ?, ?)
            """,
            (name, description, total_quantity, unit, now, now),
        )
        inventory_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        conn.execute(
            """
            INSERT INTO audit_events (entity_type, entity_id, event_type, new_status, quantity_delta, actor, created_at)
            VALUES ('inventory', ?, 'CREATED', 'ACTIVE', ?, 'api', ?)
            """,
            (inventory_id, total_quantity, now),
        )

        conn.execute("COMMIT")

        return get_inventory_by_id(inventory_id, db_path)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def update_inventory_item(
    inventory_id: int,
    description: Optional[str] = None,
    total_quantity: Optional[int] = None,
    unit: Optional[str] = None,
    db_path: str = None,
) -> Dict[str, Any]:
    """
    Update mutable fields of an inventory item.
    Cannot reduce total_quantity below reserved_quantity.
    """
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute(
            "SELECT * FROM inventory WHERE id = ? AND deleted_at IS NULL", (inventory_id,)
        ).fetchone()
        if row is None:
            raise InventoryNotFoundError(f"Inventory item {inventory_id} not found.")

        d = _row_to_dict(row)

        new_description = description if description is not None else d["description"]
        new_unit = unit if unit is not None else d["unit"]
        new_total = total_quantity if total_quantity is not None else d["total_quantity"]

        if new_total < d["reserved_quantity"]:
            raise ValueError(
                f"Cannot reduce total_quantity to {new_total} "
                f"because {d['reserved_quantity']} units are currently reserved."
            )

        conn.execute(
            """
            UPDATE inventory
            SET description = ?, total_quantity = ?, unit = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_description, new_total, new_unit, now, inventory_id),
        )

        conn.execute(
            """
            INSERT INTO audit_events (entity_type, entity_id, event_type, quantity_delta, actor, notes, created_at)
            VALUES ('inventory', ?, 'UPDATED', ?, 'api', ?, ?)
            """,
            (inventory_id, new_total - d["total_quantity"], f"total_quantity: {d['total_quantity']} → {new_total}", now),
        )

        conn.execute("COMMIT")
        return get_inventory_by_id(inventory_id, db_path)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Soft Delete and Restore
# ---------------------------------------------------------------------------


def soft_delete_inventory(
    inventory_id: int,
    db_path: str = None,
) -> Dict[str, Any]:
    """
    Soft-delete an inventory item by setting deleted_at.

    Rules:
    - Item must exist and not already be soft-deleted.
    - Item must have reserved_quantity == 0 (no active holds).
    """
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute(
            "SELECT * FROM inventory WHERE id = ?", (inventory_id,)
        ).fetchone()
        if row is None:
            raise InventoryNotFoundError(f"Inventory item {inventory_id} not found.")

        d = _row_to_dict(row)

        if d["deleted_at"] is not None:
            raise AlreadySoftDeletedError("Inventory", inventory_id)

        if d["reserved_quantity"] > 0:
            raise ActiveDependencyError(
                "Inventory",
                inventory_id,
                f"{d['reserved_quantity']} units are currently reserved.",
            )

        conn.execute(
            "UPDATE inventory SET deleted_at = ?, updated_at = ? WHERE id = ?",
            (now, now, inventory_id),
        )

        conn.execute(
            """
            INSERT INTO audit_events (entity_type, entity_id, event_type, old_status, actor, created_at)
            VALUES ('inventory', ?, 'SOFT_DELETED', 'ACTIVE', 'api', ?)
            """,
            (inventory_id, now),
        )

        conn.execute("COMMIT")

        # Return full record (including deleted_at) so caller can confirm
        row2 = conn.execute("SELECT * FROM inventory WHERE id = ?", (inventory_id,)).fetchone()
        return _add_available_quantity(_row_to_dict(row2))
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def restore_inventory(
    inventory_id: int,
    db_path: str = None,
) -> Dict[str, Any]:
    """
    Restore a soft-deleted inventory item by clearing deleted_at.
    """
    now = _now_utc()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute(
            "SELECT * FROM inventory WHERE id = ?", (inventory_id,)
        ).fetchone()
        if row is None:
            raise InventoryNotFoundError(f"Inventory item {inventory_id} not found.")

        d = _row_to_dict(row)

        if d["deleted_at"] is None:
            raise NotSoftDeletedError("Inventory", inventory_id)

        conn.execute(
            "UPDATE inventory SET deleted_at = NULL, updated_at = ? WHERE id = ?",
            (now, inventory_id),
        )

        conn.execute(
            """
            INSERT INTO audit_events (entity_type, entity_id, event_type, new_status, actor, created_at)
            VALUES ('inventory', ?, 'RESTORED', 'ACTIVE', 'api', ?)
            """,
            (inventory_id, now),
        )

        conn.execute("COMMIT")
        return get_inventory_by_id(inventory_id, db_path)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Audit History
# ---------------------------------------------------------------------------


def get_inventory_audit(
    inventory_id: int,
    db_path: str = None,
) -> List[Dict[str, Any]]:
    """Return all audit events for an inventory item."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT * FROM audit_events
            WHERE entity_type = 'inventory' AND entity_id = ?
            ORDER BY created_at
            """,
            (inventory_id,),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()
