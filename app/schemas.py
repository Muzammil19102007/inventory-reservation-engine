"""
schemas.py — Pydantic Request and Response Models

All API request/response shapes are defined here.
Pydantic validates inputs automatically; FastAPI uses these for Swagger docs.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Inventory Schemas
# ---------------------------------------------------------------------------


class InventoryCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, description="Item name, e.g. 'Notebook'")
    description: Optional[str] = Field(None, max_length=500, description="Optional description")
    total_quantity: int = Field(..., gt=0, description="Total units to stock (must be > 0)")
    unit: str = Field("piece", max_length=50, description="Unit of measurement, e.g. 'piece', 'box'")

    model_config = {"json_schema_extra": {
        "example": {
            "name": "Notebook",
            "description": "80-page ruled notebook for students",
            "total_quantity": 500,
            "unit": "piece"
        }
    }}


class InventoryUpdate(BaseModel):
    description: Optional[str] = Field(None, max_length=500)
    total_quantity: Optional[int] = Field(None, gt=0, description="New total quantity (must be > 0)")
    unit: Optional[str] = Field(None, max_length=50)


class InventoryResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    total_quantity: int
    reserved_quantity: int
    available_quantity: int
    unit: str
    created_at: str
    updated_at: str
    deleted_at: Optional[str]

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Order Schemas
# ---------------------------------------------------------------------------


class OrderCreate(BaseModel):
    order_ref: str = Field(..., min_length=1, max_length=100, description="Unique order reference, e.g. 'ORD-2024-001'")
    requester_name: str = Field(..., min_length=1, max_length=100, description="Name of the field coordinator")
    requester_email: Optional[str] = Field(None, max_length=200, description="Contact email")
    notes: Optional[str] = Field(None, max_length=1000, description="Optional notes about the order")

    model_config = {"json_schema_extra": {
        "example": {
            "order_ref": "ORD-2024-001",
            "requester_name": "Priya Sharma",
            "requester_email": "priya@ngo.org",
            "notes": "For Rajasthan village drive — 50 students"
        }
    }}


class OrderResponse(BaseModel):
    id: int
    order_ref: str
    requester_name: str
    requester_email: Optional[str]
    notes: Optional[str]
    status: str
    created_at: str
    updated_at: str
    deleted_at: Optional[str]

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Reservation Schemas
# ---------------------------------------------------------------------------


class ReservationCreate(BaseModel):
    order_id: int = Field(..., gt=0, description="ID of the order to reserve for")
    inventory_id: int = Field(..., gt=0, description="ID of the inventory item to reserve")
    quantity: int = Field(..., gt=0, description="Number of units to reserve (must be > 0)")

    @field_validator("quantity")
    @classmethod
    def quantity_must_be_positive(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("Quantity must be greater than zero.")
        return v

    model_config = {"json_schema_extra": {
        "example": {
            "order_id": 1,
            "inventory_id": 1,
            "quantity": 50
        }
    }}


class ReservationResponse(BaseModel):
    id: int
    order_id: int
    inventory_id: int
    quantity: int
    status: str
    expires_at: str
    confirmed_at: Optional[str]
    cancelled_at: Optional[str]
    expired_at: Optional[str]
    created_at: str
    updated_at: str
    deleted_at: Optional[str]

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Audit Event Schemas
# ---------------------------------------------------------------------------


class AuditEventResponse(BaseModel):
    id: int
    entity_type: str
    entity_id: int
    event_type: str
    old_status: Optional[str]
    new_status: Optional[str]
    quantity_delta: Optional[int]
    actor: Optional[str]
    notes: Optional[str]
    created_at: str

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Generic Response Schemas
# ---------------------------------------------------------------------------


class MessageResponse(BaseModel):
    message: str


class ErrorResponse(BaseModel):
    error: str
    detail: Optional[str] = None
