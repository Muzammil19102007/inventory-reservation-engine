"""
errors.py — Domain-Specific Exception Classes

Custom exceptions for the Inventory Reservation Engine.
Each maps to a specific HTTP status code in main.py error handlers.
"""


class AppError(Exception):
    """Base class for all application errors."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


# ---------------------------------------------------------------------------
# 404 Not Found
# ---------------------------------------------------------------------------


class NotFoundError(AppError):
    """Raised when a requested record does not exist or is soft-deleted."""


class InventoryNotFoundError(NotFoundError):
    pass


class OrderNotFoundError(NotFoundError):
    pass


class ReservationNotFoundError(NotFoundError):
    pass


# ---------------------------------------------------------------------------
# 409 Conflict
# ---------------------------------------------------------------------------


class ConflictError(AppError):
    """Base for business rule conflicts."""


class InsufficientStockError(ConflictError):
    """Raised when available stock is less than the requested quantity."""

    def __init__(self, item_name: str, requested: int, available: int):
        super().__init__(
            f"Insufficient stock for '{item_name}': "
            f"requested {requested}, available {available}."
        )
        self.item_name = item_name
        self.requested = requested
        self.available = available


class DuplicateReservationError(ConflictError):
    """Raised when an active/confirmed reservation already exists for (order, inventory)."""

    def __init__(self, order_id: int, inventory_id: int):
        super().__init__(
            f"An active or confirmed reservation already exists "
            f"for order {order_id} and inventory item {inventory_id}."
        )


class InvalidStateTransitionError(ConflictError):
    """Raised when a reservation cannot transition to the requested status."""

    def __init__(self, reservation_id: int, current: str, attempted: str):
        super().__init__(
            f"Reservation {reservation_id} is in status '{current}' "
            f"and cannot be transitioned to '{attempted}'."
        )
        self.current = current
        self.attempted = attempted


class ActiveDependencyError(ConflictError):
    """Raised when soft-deleting a record that has active dependencies."""

    def __init__(self, entity: str, entity_id: int, reason: str):
        super().__init__(
            f"Cannot soft-delete {entity} {entity_id}: {reason}"
        )


class AlreadySoftDeletedError(ConflictError):
    """Raised when trying to soft-delete an already soft-deleted record."""

    def __init__(self, entity: str, entity_id: int):
        super().__init__(
            f"{entity} {entity_id} is already soft-deleted."
        )


class NotSoftDeletedError(ConflictError):
    """Raised when trying to restore a record that is not soft-deleted."""

    def __init__(self, entity: str, entity_id: int):
        super().__init__(
            f"{entity} {entity_id} is not soft-deleted and cannot be restored."
        )


# ---------------------------------------------------------------------------
# 503 Service Unavailable
# ---------------------------------------------------------------------------


class DatabaseLockedError(AppError):
    """Raised when SQLite busy_timeout is exceeded (database is locked)."""

    def __init__(self):
        super().__init__(
            "The database is currently busy. "
            "Please retry your request in a moment."
        )
