"""
test_inventory.py — Inventory CRUD and Soft Delete Tests
"""
import pytest
import sqlite3

import app.inventory_service as inv_svc
from app.errors import (
    InventoryNotFoundError,
    ActiveDependencyError,
    AlreadySoftDeletedError,
    NotSoftDeletedError,
)


class TestCreateInventory:
    def test_create_basic(self, tmp_db):
        item = inv_svc.create_inventory_item(
            name="Notebook",
            total_quantity=100,
            db_path=tmp_db,
        )
        assert item["id"] is not None
        assert item["name"] == "Notebook"
        assert item["total_quantity"] == 100
        assert item["reserved_quantity"] == 0
        assert item["available_quantity"] == 100
        assert item["deleted_at"] is None

    def test_create_with_all_fields(self, tmp_db):
        item = inv_svc.create_inventory_item(
            name="School Bag",
            total_quantity=50,
            description="Waterproof school bag",
            unit="bag",
            db_path=tmp_db,
        )
        assert item["description"] == "Waterproof school bag"
        assert item["unit"] == "bag"

    def test_create_duplicate_name_raises(self, tmp_db):
        inv_svc.create_inventory_item("Pencil", 200, db_path=tmp_db)
        with pytest.raises(sqlite3.IntegrityError):
            inv_svc.create_inventory_item("Pencil", 100, db_path=tmp_db)

    def test_create_zero_quantity_raises(self, tmp_db):
        """Zero total_quantity should violate CHECK constraint."""
        with pytest.raises(Exception):
            inv_svc.create_inventory_item("Eraser", 0, db_path=tmp_db)

    def test_audit_event_created(self, tmp_db):
        item = inv_svc.create_inventory_item("Textbook", 30, db_path=tmp_db)
        events = inv_svc.get_inventory_audit(item["id"], db_path=tmp_db)
        assert len(events) == 1
        assert events[0]["event_type"] == "CREATED"
        assert events[0]["quantity_delta"] == 30


class TestListInventory:
    def test_list_returns_all(self, tmp_db):
        inv_svc.create_inventory_item("Notebook", 100, db_path=tmp_db)
        inv_svc.create_inventory_item("Pencil", 200, db_path=tmp_db)
        items = inv_svc.get_all_inventory(db_path=tmp_db)
        assert len(items) == 2

    def test_list_excludes_deleted(self, tmp_db):
        item = inv_svc.create_inventory_item("Notebook", 100, db_path=tmp_db)
        inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)
        items = inv_svc.get_all_inventory(db_path=tmp_db)
        assert len(items) == 0

    def test_list_includes_deleted_when_flag_set(self, tmp_db):
        item = inv_svc.create_inventory_item("Notebook", 100, db_path=tmp_db)
        inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)
        items = inv_svc.get_all_inventory(db_path=tmp_db, include_deleted=True)
        assert len(items) == 1


class TestUpdateInventory:
    def test_update_total_quantity(self, tmp_db):
        item = inv_svc.create_inventory_item("Notebook", 100, db_path=tmp_db)
        updated = inv_svc.update_inventory_item(
            item["id"], total_quantity=150, db_path=tmp_db
        )
        assert updated["total_quantity"] == 150
        assert updated["available_quantity"] == 150

    def test_update_description(self, tmp_db):
        item = inv_svc.create_inventory_item("Pencil", 50, db_path=tmp_db)
        updated = inv_svc.update_inventory_item(
            item["id"], description="Updated desc", db_path=tmp_db
        )
        assert updated["description"] == "Updated desc"

    def test_cannot_reduce_below_reserved(self, tmp_db, notebook, order_a):
        """Should not allow reducing total_quantity below reserved_quantity."""
        import app.reservation_service as res_svc
        res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=80,
            db_path=tmp_db,
        )
        with pytest.raises(ValueError, match="reserved"):
            inv_svc.update_inventory_item(
                notebook["id"], total_quantity=50, db_path=tmp_db
            )


class TestSoftDeleteInventory:
    def test_soft_delete_basic(self, tmp_db):
        item = inv_svc.create_inventory_item("Stationery Kit", 25, db_path=tmp_db)
        deleted = inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)
        assert deleted["deleted_at"] is not None

    def test_soft_deleted_not_visible_in_list(self, tmp_db):
        item = inv_svc.create_inventory_item("Stationery Kit", 25, db_path=tmp_db)
        inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)
        with pytest.raises(InventoryNotFoundError):
            inv_svc.get_inventory_by_id(item["id"], db_path=tmp_db)

    def test_cannot_delete_with_active_reservations(self, tmp_db, notebook, order_a):
        import app.reservation_service as res_svc
        res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=10,
            db_path=tmp_db,
        )
        with pytest.raises(ActiveDependencyError):
            inv_svc.soft_delete_inventory(notebook["id"], db_path=tmp_db)

    def test_cannot_delete_already_deleted(self, tmp_db):
        item = inv_svc.create_inventory_item("Eraser", 10, db_path=tmp_db)
        inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)
        with pytest.raises(AlreadySoftDeletedError):
            inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)

    def test_audit_event_on_soft_delete(self, tmp_db):
        item = inv_svc.create_inventory_item("Ruler", 15, db_path=tmp_db)
        inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)
        events = inv_svc.get_inventory_audit(item["id"], db_path=tmp_db)
        event_types = [e["event_type"] for e in events]
        assert "SOFT_DELETED" in event_types


class TestRestoreInventory:
    def test_restore_basic(self, tmp_db):
        item = inv_svc.create_inventory_item("Compass", 20, db_path=tmp_db)
        inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)
        restored = inv_svc.restore_inventory(item["id"], db_path=tmp_db)
        assert restored["deleted_at"] is None

    def test_restore_makes_visible_again(self, tmp_db):
        item = inv_svc.create_inventory_item("Compass", 20, db_path=tmp_db)
        inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)
        inv_svc.restore_inventory(item["id"], db_path=tmp_db)
        fetched = inv_svc.get_inventory_by_id(item["id"], db_path=tmp_db)
        assert fetched["name"] == "Compass"

    def test_cannot_restore_non_deleted(self, tmp_db):
        item = inv_svc.create_inventory_item("Compass", 20, db_path=tmp_db)
        with pytest.raises(NotSoftDeletedError):
            inv_svc.restore_inventory(item["id"], db_path=tmp_db)

    def test_audit_event_on_restore(self, tmp_db):
        item = inv_svc.create_inventory_item("Compass", 20, db_path=tmp_db)
        inv_svc.soft_delete_inventory(item["id"], db_path=tmp_db)
        inv_svc.restore_inventory(item["id"], db_path=tmp_db)
        events = inv_svc.get_inventory_audit(item["id"], db_path=tmp_db)
        event_types = [e["event_type"] for e in events]
        assert "RESTORED" in event_types
