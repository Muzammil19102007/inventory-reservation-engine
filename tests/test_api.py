"""
test_api.py — REST API Endpoint Tests

Tests FastAPI endpoints via TestClient.
Covers HTTP status codes, request validation, and response shapes.
"""
import pytest


# ---------------------------------------------------------------------------
# Inventory API Tests
# ---------------------------------------------------------------------------


class TestInventoryAPI:
    def test_add_inventory(self, api_client):
        response = api_client.post("/inventory", json={
            "name": "Notebook",
            "total_quantity": 100,
            "description": "80-page ruled notebook",
            "unit": "piece"
        })
        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "Notebook"
        assert data["total_quantity"] == 100
        assert data["available_quantity"] == 100
        assert data["reserved_quantity"] == 0

    def test_add_inventory_missing_fields(self, api_client):
        response = api_client.post("/inventory", json={"name": "Notebook"})
        assert response.status_code == 422

    def test_add_inventory_zero_quantity(self, api_client):
        """total_quantity must be > 0 (Pydantic validation)."""
        response = api_client.post("/inventory", json={
            "name": "Bad Item",
            "total_quantity": 0
        })
        assert response.status_code == 422

    def test_add_inventory_negative_quantity(self, api_client):
        response = api_client.post("/inventory", json={
            "name": "Bad Item",
            "total_quantity": -10
        })
        assert response.status_code == 422

    def test_list_inventory(self, api_client):
        api_client.post("/inventory", json={"name": "Pencil", "total_quantity": 50})
        api_client.post("/inventory", json={"name": "Textbook", "total_quantity": 30})
        response = api_client.get("/inventory")
        assert response.status_code == 200
        assert len(response.json()) == 2

    def test_get_inventory_by_id(self, api_client):
        post_resp = api_client.post("/inventory", json={"name": "School Bag", "total_quantity": 10})
        inv_id = post_resp.json()["id"]
        response = api_client.get(f"/inventory/{inv_id}")
        assert response.status_code == 200
        assert response.json()["id"] == inv_id

    def test_get_inventory_not_found(self, api_client):
        response = api_client.get("/inventory/9999")
        assert response.status_code == 404

    def test_update_inventory(self, api_client):
        post_resp = api_client.post("/inventory", json={"name": "Eraser", "total_quantity": 20})
        inv_id = post_resp.json()["id"]
        response = api_client.patch(f"/inventory/{inv_id}", json={"total_quantity": 30})
        assert response.status_code == 200
        assert response.json()["total_quantity"] == 30

    def test_soft_delete_inventory(self, api_client):
        post_resp = api_client.post("/inventory", json={"name": "Compass", "total_quantity": 5})
        inv_id = post_resp.json()["id"]
        delete_resp = api_client.delete(f"/inventory/{inv_id}")
        assert delete_resp.status_code == 200
        assert delete_resp.json()["deleted_at"] is not None

        # Should be gone from normal listing
        get_resp = api_client.get(f"/inventory/{inv_id}")
        assert get_resp.status_code == 404

    def test_restore_inventory(self, api_client):
        post_resp = api_client.post("/inventory", json={"name": "Ruler", "total_quantity": 15})
        inv_id = post_resp.json()["id"]
        api_client.delete(f"/inventory/{inv_id}")
        restore_resp = api_client.post(f"/inventory/{inv_id}/restore")
        assert restore_resp.status_code == 200
        assert restore_resp.json()["deleted_at"] is None

    def test_duplicate_inventory_name(self, api_client):
        api_client.post("/inventory", json={"name": "Notebook", "total_quantity": 100})
        response = api_client.post("/inventory", json={"name": "Notebook", "total_quantity": 50})
        assert response.status_code == 409


# ---------------------------------------------------------------------------
# Order API Tests
# ---------------------------------------------------------------------------


class TestOrderAPI:
    def test_create_order(self, api_client):
        response = api_client.post("/orders", json={
            "order_ref": "ORD-API-001",
            "requester_name": "Priya Sharma",
            "requester_email": "priya@ngo.org",
            "notes": "Test order"
        })
        assert response.status_code == 201
        data = response.json()
        assert data["order_ref"] == "ORD-API-001"
        assert data["status"] == "OPEN"

    def test_create_order_missing_name(self, api_client):
        response = api_client.post("/orders", json={"order_ref": "ORD-API-002"})
        assert response.status_code == 422

    def test_list_orders(self, api_client):
        api_client.post("/orders", json={"order_ref": "ORD-LIST-001", "requester_name": "A"})
        api_client.post("/orders", json={"order_ref": "ORD-LIST-002", "requester_name": "B"})
        response = api_client.get("/orders")
        assert response.status_code == 200
        assert len(response.json()) == 2

    def test_get_order_not_found(self, api_client):
        response = api_client.get("/orders/9999")
        assert response.status_code == 404

    def test_duplicate_order_ref(self, api_client):
        api_client.post("/orders", json={"order_ref": "ORD-DUP", "requester_name": "X"})
        response = api_client.post("/orders", json={"order_ref": "ORD-DUP", "requester_name": "Y"})
        assert response.status_code == 409


# ---------------------------------------------------------------------------
# Reservation API Tests
# ---------------------------------------------------------------------------


class TestReservationAPI:
    def _setup(self, api_client):
        """Create inventory and order for reservation tests."""
        inv = api_client.post("/inventory", json={
            "name": "Notebook",
            "total_quantity": 100
        }).json()
        order = api_client.post("/orders", json={
            "order_ref": "ORD-RES-001",
            "requester_name": "API Tester"
        }).json()
        return inv, order

    def test_create_reservation(self, api_client):
        inv, order = self._setup(api_client)
        response = api_client.post("/reservations", json={
            "order_id": order["id"],
            "inventory_id": inv["id"],
            "quantity": 20
        })
        assert response.status_code == 201
        data = response.json()
        assert data["status"] == "ACTIVE"
        assert data["quantity"] == 20

    def test_create_reservation_insufficient_stock(self, api_client):
        inv, order = self._setup(api_client)
        response = api_client.post("/reservations", json={
            "order_id": order["id"],
            "inventory_id": inv["id"],
            "quantity": 999
        })
        assert response.status_code == 409

    def test_create_reservation_zero_quantity(self, api_client):
        inv, order = self._setup(api_client)
        response = api_client.post("/reservations", json={
            "order_id": order["id"],
            "inventory_id": inv["id"],
            "quantity": 0
        })
        assert response.status_code == 422

    def test_create_reservation_invalid_order(self, api_client):
        inv = api_client.post("/inventory", json={"name": "Pencil", "total_quantity": 50}).json()
        response = api_client.post("/reservations", json={
            "order_id": 9999,
            "inventory_id": inv["id"],
            "quantity": 10
        })
        assert response.status_code == 404

    def test_create_reservation_invalid_inventory(self, api_client):
        order = api_client.post("/orders", json={
            "order_ref": "ORD-INV-X",
            "requester_name": "Tester"
        }).json()
        response = api_client.post("/reservations", json={
            "order_id": order["id"],
            "inventory_id": 9999,
            "quantity": 10
        })
        assert response.status_code == 404

    def test_confirm_reservation(self, api_client):
        inv, order = self._setup(api_client)
        res = api_client.post("/reservations", json={
            "order_id": order["id"],
            "inventory_id": inv["id"],
            "quantity": 10
        }).json()
        response = api_client.post(f"/reservations/{res['id']}/confirm")
        assert response.status_code == 200
        assert response.json()["status"] == "CONFIRMED"

    def test_cancel_reservation(self, api_client):
        inv, order = self._setup(api_client)
        res = api_client.post("/reservations", json={
            "order_id": order["id"],
            "inventory_id": inv["id"],
            "quantity": 10
        }).json()
        response = api_client.post(f"/reservations/{res['id']}/cancel")
        assert response.status_code == 200
        assert response.json()["status"] == "CANCELLED"

    def test_reservation_history(self, api_client):
        inv, order = self._setup(api_client)
        res = api_client.post("/reservations", json={
            "order_id": order["id"],
            "inventory_id": inv["id"],
            "quantity": 10
        }).json()
        api_client.post(f"/reservations/{res['id']}/confirm")
        api_client.post(f"/reservations/{res['id']}/cancel")

        history_resp = api_client.get(f"/reservations/{res['id']}/history")
        assert history_resp.status_code == 200
        event_types = [e["event_type"] for e in history_resp.json()]
        assert "RESERVED" in event_types
        assert "CONFIRMED" in event_types
        assert "CANCELLED" in event_types

    def test_soft_delete_and_restore_reservation(self, api_client):
        inv, order = self._setup(api_client)
        res = api_client.post("/reservations", json={
            "order_id": order["id"],
            "inventory_id": inv["id"],
            "quantity": 5
        }).json()
        api_client.post(f"/reservations/{res['id']}/cancel")

        # Soft delete
        del_resp = api_client.delete(f"/reservations/{res['id']}")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted_at"] is not None

        # Restore
        restore_resp = api_client.post(f"/reservations/{res['id']}/restore")
        assert restore_resp.status_code == 200
        assert restore_resp.json()["deleted_at"] is None

    def test_list_reservations_filter_by_status(self, api_client):
        inv, order = self._setup(api_client)
        res = api_client.post("/reservations", json={
            "order_id": order["id"],
            "inventory_id": inv["id"],
            "quantity": 5
        }).json()
        api_client.post(f"/reservations/{res['id']}/cancel")

        active = api_client.get("/reservations?status=ACTIVE").json()
        cancelled = api_client.get("/reservations?status=CANCELLED").json()
        assert len(active) == 0
        assert len(cancelled) == 1

    def test_root_endpoint(self, api_client):
        response = api_client.get("/")
        assert response.status_code == 200
        assert response.json()["status"] == "running"
