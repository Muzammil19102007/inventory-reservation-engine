"""
main.py — FastAPI Application Entry Point

Defines:
- Application instance with lifespan (startup/shutdown)
- Error handlers for domain-specific exceptions
- API routers for inventory, orders, and reservations
- Swagger UI documentation
"""
import logging
import sqlite3
from contextlib import asynccontextmanager
from typing import Optional, List

from fastapi import FastAPI, HTTPException, Query, Path
from fastapi.responses import JSONResponse

from app.config import APP_TITLE, APP_DESCRIPTION, APP_VERSION, DB_PATH
from app.database import init_db
from app.errors import (
    NotFoundError,
    ConflictError,
    DatabaseLockedError,
    AppError,
)
from app.schemas import (
    InventoryCreate,
    InventoryUpdate,
    InventoryResponse,
    OrderCreate,
    OrderResponse,
    ReservationCreate,
    ReservationResponse,
    AuditEventResponse,
    MessageResponse,
    ErrorResponse,
)
import app.inventory_service as inv_svc
import app.reservation_service as res_svc
from app.scheduler import start_scheduler, stop_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Application Lifespan (startup + shutdown)
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage startup and shutdown of background services."""
    logger.info("Starting Inventory Reservation Engine...")
    init_db()
    start_scheduler()
    logger.info("Application ready.")
    yield
    logger.info("Shutting down...")
    stop_scheduler()
    logger.info("Goodbye.")


# ---------------------------------------------------------------------------
# Application Instance
# ---------------------------------------------------------------------------


app = FastAPI(
    title=APP_TITLE,
    description=APP_DESCRIPTION,
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)


# ---------------------------------------------------------------------------
# Global Exception Handlers
# ---------------------------------------------------------------------------


@app.exception_handler(NotFoundError)
async def not_found_handler(request, exc: NotFoundError):
    return JSONResponse(
        status_code=404,
        content={"error": "Not Found", "detail": exc.message},
    )


@app.exception_handler(ConflictError)
async def conflict_handler(request, exc: ConflictError):
    return JSONResponse(
        status_code=409,
        content={"error": "Conflict", "detail": exc.message},
    )


@app.exception_handler(DatabaseLockedError)
async def db_locked_handler(request, exc: DatabaseLockedError):
    return JSONResponse(
        status_code=503,
        content={"error": "Service Unavailable", "detail": exc.message},
    )


@app.exception_handler(sqlite3.OperationalError)
async def sqlite_operational_handler(request, exc: sqlite3.OperationalError):
    error_message = str(exc).lower()
    error_code = getattr(exc, "sqlite_errorcode", 0) or 0

    if (
        (error_code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        or "database is locked" in error_message
        or "database table is locked" in error_message
    ):
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "1"},
            content={
                "error": "Service Unavailable",
                "detail": "The database is currently busy. Please retry.",
            },
        )

    logger.error("Unexpected database error", exc_info=exc)

    return JSONResponse(
        status_code=500,
        content={
            "error": "Internal Server Error",
            "detail": "An unexpected database error occurred.",
        },
    )



@app.exception_handler(sqlite3.IntegrityError)
async def sqlite_integrity_handler(request, exc: sqlite3.IntegrityError):
    msg = str(exc)
    if "UNIQUE constraint" in msg:
        return JSONResponse(
            status_code=409,
            content={"error": "Conflict", "detail": f"Duplicate record: {msg}"},
        )
    return JSONResponse(
        status_code=400,
        content={"error": "Bad Request", "detail": msg},
    )


# ---------------------------------------------------------------------------
# Root endpoint
# ---------------------------------------------------------------------------


@app.get("/", tags=["Health"])
def root():
    """Health check / welcome endpoint."""
    return {
        "service": APP_TITLE,
        "version": APP_VERSION,
        "docs": "/docs",
        "status": "running",
    }


# ===========================================================================
# Inventory Endpoints
# ===========================================================================


@app.post(
    "/inventory",
    response_model=InventoryResponse,
    status_code=201,
    tags=["Inventory"],
    summary="Add a new inventory item",
)
def add_inventory(payload: InventoryCreate):
    """
    Add a new educational supply item to inventory.

    Example items: Notebook, Pencil, Textbook, School Bag, Stationery Kit.
    """
    return inv_svc.create_inventory_item(
        name=payload.name,
        total_quantity=payload.total_quantity,
        description=payload.description,
        unit=payload.unit,
    )


@app.get(
    "/inventory",
    response_model=List[InventoryResponse],
    tags=["Inventory"],
    summary="List all inventory items",
)
def list_inventory(
    include_deleted: bool = Query(False, description="Include soft-deleted items"),
):
    """Return all inventory items with available and reserved quantities."""
    return inv_svc.get_all_inventory(include_deleted=include_deleted)


@app.get(
    "/inventory/{inventory_id}",
    response_model=InventoryResponse,
    tags=["Inventory"],
    summary="Get an inventory item by ID",
)
def get_inventory(
    inventory_id: int = Path(..., gt=0),
    include_deleted: bool = Query(False),
):
    """Get detailed information about a single inventory item, including stock levels."""
    return inv_svc.get_inventory_by_id(inventory_id, include_deleted=include_deleted)


@app.patch(
    "/inventory/{inventory_id}",
    response_model=InventoryResponse,
    tags=["Inventory"],
    summary="Update an inventory item",
)
def update_inventory(
    inventory_id: int = Path(..., gt=0),
    payload: InventoryUpdate = ...,
):
    """Update description, total quantity, or unit of an inventory item."""
    return inv_svc.update_inventory_item(
        inventory_id=inventory_id,
        description=payload.description,
        total_quantity=payload.total_quantity,
        unit=payload.unit,
    )


@app.delete(
    "/inventory/{inventory_id}",
    response_model=InventoryResponse,
    tags=["Inventory"],
    summary="Soft-delete an inventory item",
)
def delete_inventory(inventory_id: int = Path(..., gt=0)):
    """
    Soft-delete an inventory item (sets deleted_at timestamp).
    The record is preserved for 7-year data retention compliance.
    Cannot delete items with active reservations.
    """
    return inv_svc.soft_delete_inventory(inventory_id)


@app.post(
    "/inventory/{inventory_id}/restore",
    response_model=InventoryResponse,
    tags=["Inventory"],
    summary="Restore a soft-deleted inventory item",
)
def restore_inventory(inventory_id: int = Path(..., gt=0)):
    """Restore a soft-deleted inventory item, making it active again."""
    return inv_svc.restore_inventory(inventory_id)


@app.get(
    "/inventory/{inventory_id}/audit",
    response_model=List[AuditEventResponse],
    tags=["Inventory"],
    summary="View audit history for an inventory item",
)
def inventory_audit(inventory_id: int = Path(..., gt=0)):
    """Return the full audit trail for an inventory item."""
    return inv_svc.get_inventory_audit(inventory_id)


# ===========================================================================
# Order Endpoints
# ===========================================================================


@app.post(
    "/orders",
    response_model=OrderResponse,
    status_code=201,
    tags=["Orders"],
    summary="Create a new supply order",
)
def create_order(payload: OrderCreate):
    """
    Create a new supply order from a field coordinator.
    The order must exist before reservations can be made against it.
    """
    return res_svc.create_order(
        order_ref=payload.order_ref,
        requester_name=payload.requester_name,
        requester_email=payload.requester_email,
        notes=payload.notes,
    )


@app.get(
    "/orders",
    response_model=List[OrderResponse],
    tags=["Orders"],
    summary="List all orders",
)
def list_orders(
    include_deleted: bool = Query(False, description="Include soft-deleted orders"),
):
    """List all supply orders."""
    return res_svc.get_all_orders(include_deleted=include_deleted)


@app.get(
    "/orders/{order_id}",
    response_model=OrderResponse,
    tags=["Orders"],
    summary="Get an order by ID",
)
def get_order(order_id: int = Path(..., gt=0)):
    """Get a specific supply order by ID."""
    return res_svc.get_order_by_id(order_id)


@app.delete(
    "/orders/{order_id}",
    response_model=OrderResponse,
    tags=["Orders"],
    summary="Soft-delete an order",
)
def delete_order(order_id: int = Path(..., gt=0)):
    """Soft-delete an order. Cannot delete orders with active reservations."""
    return res_svc.soft_delete_order(order_id)


@app.post(
    "/orders/{order_id}/restore",
    response_model=OrderResponse,
    tags=["Orders"],
    summary="Restore a soft-deleted order",
)
def restore_order(order_id: int = Path(..., gt=0)):
    """Restore a soft-deleted order."""
    return res_svc.restore_order(order_id)


# ===========================================================================
# Reservation Endpoints
# ===========================================================================


@app.post(
    "/reservations",
    response_model=ReservationResponse,
    status_code=201,
    tags=["Reservations"],
    summary="Reserve inventory against an order",
)
def create_reservation(payload: ReservationCreate):
    """
    Reserve a quantity of an inventory item for an order.

    **Concurrency-safe:** Uses SQLite BEGIN IMMEDIATE to prevent overselling.
    The reservation expires automatically after 15 minutes if not confirmed.
    """
    return res_svc.create_reservation(
        order_id=payload.order_id,
        inventory_id=payload.inventory_id,
        quantity=payload.quantity,
    )


@app.get(
    "/reservations",
    response_model=List[ReservationResponse],
    tags=["Reservations"],
    summary="List reservations",
)
def list_reservations(
    status: Optional[str] = Query(None, description="Filter by status: ACTIVE, CONFIRMED, CANCELLED, EXPIRED"),
    order_id: Optional[int] = Query(None, description="Filter by order ID"),
    inventory_id: Optional[int] = Query(None, description="Filter by inventory item ID"),
    include_deleted: bool = Query(False, description="Include soft-deleted reservations"),
):
    """List reservations with optional filters."""
    return res_svc.get_all_reservations(
        status=status,
        order_id=order_id,
        inventory_id=inventory_id,
        include_deleted=include_deleted,
    )


@app.get(
    "/reservations/{reservation_id}",
    response_model=ReservationResponse,
    tags=["Reservations"],
    summary="Get a reservation by ID",
)
def get_reservation(reservation_id: int = Path(..., gt=0)):
    """Get a specific reservation by ID."""
    return res_svc.get_reservation_by_id(reservation_id)


@app.post(
    "/reservations/{reservation_id}/confirm",
    response_model=ReservationResponse,
    tags=["Reservations"],
    summary="Confirm a reservation",
)
def confirm_reservation(reservation_id: int = Path(..., gt=0)):
    """
    Confirm an ACTIVE reservation. Transitions status to CONFIRMED.
    Stock remains locked. Must be called within the 15-minute window.
    """
    return res_svc.confirm_reservation(reservation_id)


@app.post(
    "/reservations/{reservation_id}/cancel",
    response_model=ReservationResponse,
    tags=["Reservations"],
    summary="Cancel a reservation",
)
def cancel_reservation(reservation_id: int = Path(..., gt=0)):
    """
    Cancel an ACTIVE or CONFIRMED reservation. Transitions status to CANCELLED.
    Reserved stock is immediately released back to the available pool.
    """
    return res_svc.cancel_reservation(reservation_id)


@app.delete(
    "/reservations/{reservation_id}",
    response_model=ReservationResponse,
    tags=["Reservations"],
    summary="Soft-delete a reservation",
)
def delete_reservation(reservation_id: int = Path(..., gt=0)):
    """
    Soft-delete a terminal reservation (CANCELLED or EXPIRED only).
    Preserves the record for 7-year data retention compliance.
    """
    return res_svc.soft_delete_reservation(reservation_id)


@app.post(
    "/reservations/{reservation_id}/restore",
    response_model=ReservationResponse,
    tags=["Reservations"],
    summary="Restore a soft-deleted reservation",
)
def restore_reservation(reservation_id: int = Path(..., gt=0)):
    """
    Restore a soft-deleted reservation.
    The reservation remains in its terminal state — stock is NOT re-locked.
    """
    return res_svc.restore_reservation(reservation_id)


@app.get(
    "/reservations/{reservation_id}/history",
    response_model=List[AuditEventResponse],
    tags=["Reservations"],
    summary="View reservation audit history",
)
def reservation_history(reservation_id: int = Path(..., gt=0)):
    """Return the full status history for a reservation."""
    return res_svc.get_reservation_history(reservation_id)
