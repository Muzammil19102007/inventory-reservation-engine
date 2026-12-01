"""
database.py — SQLite Connection Factory and Schema Initialization

Responsibilities:
- Provide a configured SQLite connection for each operation.
- Enable WAL journal mode, foreign keys, and busy timeout on every connection.
- Initialize the database schema (tables + indexes) on first run.
- Never close connections inside this module — callers own the lifecycle.
"""
import sqlite3
from app.config import DB_PATH, DB_BUSY_TIMEOUT_MS

# SQL statements are grouped by table for readability.

_CREATE_INVENTORY = """
CREATE TABLE IF NOT EXISTS inventory (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT    NOT NULL UNIQUE,
    description      TEXT,
    total_quantity   INTEGER NOT NULL CHECK (total_quantity >= 0),
    reserved_quantity INTEGER NOT NULL DEFAULT 0
                        CHECK (reserved_quantity >= 0)
                        CHECK (reserved_quantity <= total_quantity),
    unit             TEXT    NOT NULL DEFAULT 'piece',
    created_at       TEXT    NOT NULL,
    updated_at       TEXT    NOT NULL,
    deleted_at       TEXT
);
"""

_CREATE_ORDERS = """
CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_ref       TEXT    NOT NULL UNIQUE,
    requester_name  TEXT    NOT NULL,
    requester_email TEXT,
    notes           TEXT,
    status          TEXT    NOT NULL DEFAULT 'OPEN'
                        CHECK (status IN ('OPEN', 'FULFILLED', 'CANCELLED')),
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL,
    deleted_at      TEXT
);
"""

_CREATE_RESERVATIONS = """
CREATE TABLE IF NOT EXISTS reservations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id      INTEGER NOT NULL REFERENCES orders(id),
    inventory_id  INTEGER NOT NULL REFERENCES inventory(id),
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    status        TEXT    NOT NULL DEFAULT 'ACTIVE'
                      CHECK (status IN ('ACTIVE', 'CONFIRMED', 'CANCELLED', 'EXPIRED')),
    expires_at    TEXT    NOT NULL,
    confirmed_at  TEXT,
    cancelled_at  TEXT,
    expired_at    TEXT,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    deleted_at    TEXT
);
"""

_CREATE_AUDIT_EVENTS = """
CREATE TABLE IF NOT EXISTS audit_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type    TEXT    NOT NULL CHECK (entity_type IN ('inventory', 'order', 'reservation')),
    entity_id      INTEGER NOT NULL,
    event_type     TEXT    NOT NULL,
    old_status     TEXT,
    new_status     TEXT,
    quantity_delta INTEGER,
    actor          TEXT,
    notes          TEXT,
    created_at     TEXT    NOT NULL
);
"""

# Indexes for fast query patterns
_CREATE_INDEXES = [
    # Speed up expiry job: find ACTIVE reservations by status + expiry time
    "CREATE INDEX IF NOT EXISTS idx_reservations_status_expires ON reservations (status, expires_at);",
    # Speed up per-order reservation lookup
    "CREATE INDEX IF NOT EXISTS idx_reservations_order ON reservations (order_id);",
    # Speed up per-inventory reservation lookup
    "CREATE INDEX IF NOT EXISTS idx_reservations_inventory ON reservations (inventory_id);",
    # Partial uniqueness: only one ACTIVE/CONFIRMED reservation per (order, item)
    # SQLite supports partial unique indexes
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_reservations_active_unique "
    "ON reservations (order_id, inventory_id) "
    "WHERE status IN ('ACTIVE', 'CONFIRMED') AND deleted_at IS NULL;",
    # Audit event lookup by entity
    "CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_events (entity_type, entity_id);",
]


def get_connection(db_path: str = None) -> sqlite3.Connection:
    """
    Open and return a configured SQLite connection.

    Every connection has:
    - Row factory set so rows behave like dicts (column access by name).
    - Foreign key enforcement enabled.
    - Busy timeout set so concurrent writers wait instead of immediately failing.
    - WAL journal mode for concurrent reader support.
    - Isolation level set to None (manual transaction management).

    The caller is responsible for closing the connection.
    """
    if db_path is None:
     db_path = DB_PATH

    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row

    # Isolation level = None means autocommit is OFF and we control transactions.
    conn.isolation_level = None

    conn.execute(f"PRAGMA busy_timeout = {DB_BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA recursive_triggers = ON")
    conn.execute("PRAGMA journal_mode = WAL")

    return conn


def init_db(db_path: str = None) -> None:
    """
    Initialize the database schema.

    Safe to call multiple times — uses CREATE TABLE IF NOT EXISTS.
    Should be called once at application startup.
    """
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN")
        conn.execute(_CREATE_INVENTORY)
        conn.execute(_CREATE_ORDERS)
        conn.execute(_CREATE_RESERVATIONS)
        conn.execute(_CREATE_AUDIT_EVENTS)
        for idx in _CREATE_INDEXES:
            conn.execute(idx)

        # Prevent permanent deletion of business records
        for table in ("inventory", "orders", "reservations", "audit_events"):
            conn.execute(f"""
                CREATE TRIGGER IF NOT EXISTS prevent_delete_{table}
                BEFORE DELETE ON {table}
                BEGIN
                    SELECT RAISE(ABORT, 'Hard deletion is prohibited');
                END;
            """)

        # Protect audit history from modification
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_audit_update
            BEFORE UPDATE ON audit_events
            BEGIN
                SELECT RAISE(ABORT, 'Audit history cannot be modified');
            END;
        """)
        # Prevent replacement of existing audit records
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_audit_replace
            BEFORE INSERT ON audit_events
            WHEN EXISTS (
                SELECT 1 FROM audit_events
                WHERE id = NEW.id
            )
            BEGIN
                SELECT RAISE(ABORT, 'Audit history cannot be modified');
            END;
        """)
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
