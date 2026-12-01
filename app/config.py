"""
config.py — Application Configuration

All tuneable constants for the Inventory Reservation Engine.
Values can be overridden via environment variables.
"""
import os

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

# Path to the SQLite database file. Override via DB_PATH env var.
DB_PATH: str = os.environ.get(
    "DB_PATH",
    os.path.join(os.path.dirname(__file__), "..", "inventory.db"),
)

# How long (ms) SQLite waits for a write lock before raising OperationalError.
# 5000 ms = 5 seconds is a reasonable default for concurrent API requests.
DB_BUSY_TIMEOUT_MS: int = int(os.environ.get("DB_BUSY_TIMEOUT_MS", "5000"))

# ---------------------------------------------------------------------------
# Reservations
# ---------------------------------------------------------------------------

# How many minutes an ACTIVE reservation stays valid before auto-expiry.
RESERVATION_TTL_MINUTES: int = int(os.environ.get("RESERVATION_TTL_MINUTES", "15"))

# How often (seconds) the background scheduler checks for expired reservations.
EXPIRY_CHECK_INTERVAL_SECONDS: int = int(
    os.environ.get("EXPIRY_CHECK_INTERVAL_SECONDS", "30")
)

# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

APP_TITLE: str = "Inventory Reservation Engine"
APP_DESCRIPTION: str = (
    "Reserve educational supplies against orders, prevent overselling "
    "under concurrent requests, and automatically release expired reservations. "
    "Built for Mamo Technolabs LLP — NGO Rural Education Drive."
)
APP_VERSION: str = "1.0.0"
