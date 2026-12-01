# DESIGN.md — Inventory Reservation Engine

**Project:** Inventory Reservation Engine  
**Organization:** Mamo Technolabs LLP  
**Student:** B.Tech CSE, 3rd Semester  
**Stage:** Stage 1 – Core Engineering  
**Domain:** Non-profit NGO – Rural Education Drives  
**Deadline:** 3 December 2026  

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Data Model](#2-data-model)
3. [Entity Relationships](#3-entity-relationships)
4. [System Architecture](#4-system-architecture)
5. [Reservation Algorithm](#5-reservation-algorithm)
6. [Concurrency Control Mechanism](#6-concurrency-control-mechanism)
7. [Reservation Lifecycle](#7-reservation-lifecycle)
8. [Automatic Expiry Mechanism](#8-automatic-expiry-mechanism)
9. [Seven-Year Data Retention Strategy](#9-seven-year-data-retention-strategy)
10. [Soft Deletion and Restoration Logic](#10-soft-deletion-and-restoration-logic)
11. [Edge Cases and Error Handling](#11-edge-cases-and-error-handling)

---

## 1. Project Overview

### Background

A non-profit NGO runs rural education drives, distributing educational supplies (notebooks, pencils, textbooks, school bags, stationery kits) to students in remote areas. Volunteers and coordinators submit supply orders through a central system. When multiple coordinators request the same item simultaneously, there is a risk of overselling — promising more supplies than actually exist.

### Problem Statement

Without a reservation engine, two concurrent requests can both read "50 notebooks available", both proceed, and together consume 100 notebooks that do not exist. This leads to:

- Broken promises to students
- Supply shortfalls in the field
- Loss of trust in the NGO's logistics system

### Solution

This engine introduces a **reservation step** between order placement and fulfilment:

1. When an order is placed, supplies are **reserved** (locked) immediately.
2. The order coordinator then has 15 minutes to **confirm** the reservation.
3. If not confirmed in time, the reservation **expires** and stock is released back to the pool.
4. All operations are **atomic** — concurrent requests cannot interleave their stock checks and updates.

### Scope

- Backend-only REST API (no frontend in Stage 1)
- Single-node SQLite database
- Background expiry scheduler
- Comprehensive automated test suite

---

## 2. Data Model

### 2.1 Table: `inventory`

Stores available educational supplies.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique item ID |
| `name` | TEXT | NOT NULL, UNIQUE | Item name (e.g., "Notebook") |
| `description` | TEXT | | Optional description |
| `total_quantity` | INTEGER | NOT NULL, CHECK ≥ 0 | Total units in stock |
| `reserved_quantity` | INTEGER | NOT NULL, DEFAULT 0, CHECK ≥ 0 | Units currently reserved |
| `unit` | TEXT | NOT NULL, DEFAULT 'piece' | Unit of measurement |
| `created_at` | TEXT | NOT NULL | ISO-8601 UTC timestamp |
| `updated_at` | TEXT | NOT NULL | ISO-8601 UTC timestamp |
| `deleted_at` | TEXT | NULL | Soft-delete timestamp |

**Computed value:** `available_quantity = total_quantity - reserved_quantity`

**Database constraint:**  
```sql
CHECK (reserved_quantity <= total_quantity)
CHECK (total_quantity >= 0)
CHECK (reserved_quantity >= 0)
```

### 2.2 Table: `orders`

Represents a supply request from a field coordinator.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique order ID |
| `order_ref` | TEXT | NOT NULL, UNIQUE | Human-readable reference (e.g., "ORD-2024-001") |
| `requester_name` | TEXT | NOT NULL | Name of the coordinator |
| `requester_email` | TEXT | | Contact email |
| `notes` | TEXT | | Optional notes about the order |
| `status` | TEXT | NOT NULL, DEFAULT 'OPEN' | OPEN, FULFILLED, CANCELLED |
| `created_at` | TEXT | NOT NULL | ISO-8601 UTC timestamp |
| `updated_at` | TEXT | NOT NULL | ISO-8601 UTC timestamp |
| `deleted_at` | TEXT | NULL | Soft-delete timestamp |

### 2.3 Table: `reservations`

Links an order to a specific inventory item with a quantity hold.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique reservation ID |
| `order_id` | INTEGER | NOT NULL, FK → orders.id | The order this reservation belongs to |
| `inventory_id` | INTEGER | NOT NULL, FK → inventory.id | The item being reserved |
| `quantity` | INTEGER | NOT NULL, CHECK > 0 | Number of units reserved |
| `status` | TEXT | NOT NULL, DEFAULT 'ACTIVE' | ACTIVE, CONFIRMED, CANCELLED, EXPIRED |
| `expires_at` | TEXT | NOT NULL | UTC expiry timestamp |
| `confirmed_at` | TEXT | NULL | UTC timestamp when confirmed |
| `cancelled_at` | TEXT | NULL | UTC timestamp when cancelled |
| `expired_at` | TEXT | NULL | UTC timestamp when expired by scheduler |
| `created_at` | TEXT | NOT NULL | ISO-8601 UTC timestamp |
| `updated_at` | TEXT | NOT NULL | ISO-8601 UTC timestamp |
| `deleted_at` | TEXT | NULL | Soft-delete timestamp |

**Partial unique index:** `(order_id, inventory_id)` for ACTIVE and CONFIRMED reservations — prevents duplicate live reservations while preserving historical records.

### 2.4 Table: `audit_events`

Append-only log of all significant state changes. Never updated or deleted.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique event ID |
| `entity_type` | TEXT | NOT NULL | 'inventory', 'order', 'reservation' |
| `entity_id` | INTEGER | NOT NULL | ID of the affected record |
| `event_type` | TEXT | NOT NULL | CREATED, RESERVED, CONFIRMED, CANCELLED, EXPIRED, SOFT_DELETED, RESTORED, etc. |
| `old_status` | TEXT | NULL | Previous status (if applicable) |
| `new_status` | TEXT | NULL | New status (if applicable) |
| `quantity_delta` | INTEGER | NULL | Change in quantity (positive = added, negative = released) |
| `actor` | TEXT | NULL | Who/what triggered the event |
| `notes` | TEXT | NULL | Additional context |
| `created_at` | TEXT | NOT NULL | ISO-8601 UTC timestamp |

---

## 3. Entity Relationships

```
inventory (1) ──────────────────── (N) reservations
                                          │
orders    (1) ──────────────────── (N) reservations
                                          │
                                    audit_events (N)
                                    [also logs inventory & order events]
```

### Relationship Details

- One **inventory** item can have many **reservations** (across different orders and time periods).
- One **order** can have many **reservations** (for different inventory items).
- Each **reservation** links exactly one order to exactly one inventory item.
- The **(order_id, inventory_id)** pair is unique among **ACTIVE** and **CONFIRMED** reservations — a coordinator cannot reserve the same item twice for the same order while a previous reservation is live.
- **Audit events** are written for every state transition across all three entities. They are never modified.

---

## 4. System Architecture

```
┌────────────────────────────────────────────────────────────────────┐
│                        Client (HTTP)                               │
│                  curl / Postman / Swagger UI                       │
└──────────────────────────┬─────────────────────────────────────────┘
                           │ HTTP Requests
                           ▼
┌────────────────────────────────────────────────────────────────────┐
│                     FastAPI Application                            │
│                                                                    │
│  ┌──────────────┐  ┌────────────────┐  ┌────────────────────────┐ │
│  │   Routers    │  │  Pydantic      │  │  Error Handlers        │ │
│  │  /inventory  │  │  Schemas       │  │  (errors.py)           │ │
│  │  /orders     │  │  (schemas.py)  │  │                        │ │
│  │  /reserv.    │  │                │  │                        │ │
│  └──────┬───────┘  └────────────────┘  └────────────────────────┘ │
│         │                                                          │
│  ┌──────▼────────────────────────────────────────────────────────┐ │
│  │                    Service Layer                               │ │
│  │   inventory_service.py      reservation_service.py            │ │
│  │   - CRUD operations         - Reserve / Confirm / Cancel      │ │
│  │   - Soft delete/restore     - Expire / History                │ │
│  └──────────────────────────────┬─────────────────────────────── ┘ │
│                                 │                                  │
│  ┌──────────────────────────────▼─────────────────────────────── ┐ │
│  │                   database.py                                  │ │
│  │   - Connection factory (per-request or per-operation)         │ │
│  │   - WAL mode, foreign keys, busy timeout                      │ │
│  │   - Schema initialization                                     │ │
│  └──────────────────────────────┬─────────────────────────────── ┘ │
│                                 │                                  │
│  ┌──────────────────────────────▼─────────────────────────────── ┐ │
│  │                 SQLite Database (WAL mode)                     │ │
│  │   inventory | orders | reservations | audit_events            │ │
│  └────────────────────────────────────────────────────────────── ┘ │
│                                                                    │
│  ┌─────────────────────────────────────────────────────────────── ┐ │
│  │            APScheduler (Background Thread)                     │ │
│  │   - Runs every 30 seconds                                      │ │
│  │   - Calls reservation_service.expire_stale_reservations()     │ │
│  │   - Managed via FastAPI lifespan                               │ │
│  └────────────────────────────────────────────────────────────── ┘ │
└────────────────────────────────────────────────────────────────────┘
```

### Component Responsibilities

| Component | File | Responsibility |
|-----------|------|----------------|
| Application entry point | `main.py` | FastAPI app, routers, lifespan management |
| Configuration | `config.py` | All tuneable constants (DB path, timeouts, TTL) |
| Database layer | `database.py` | Connection factory, schema init, WAL/FK setup |
| Pydantic schemas | `schemas.py` | Request/response models, validation |
| Inventory service | `inventory_service.py` | Inventory CRUD, soft delete, restore |
| Reservation service | `reservation_service.py` | Reserve, confirm, cancel, expire, history |
| Scheduler | `scheduler.py` | APScheduler setup, expiry job |
| Custom errors | `errors.py` | Domain-specific exception classes |

---

## 5. Reservation Algorithm

### Step-by-Step Flow

```
Client sends POST /reservations
        │
        ▼
Validate request shape (Pydantic)
  - quantity > 0
        │
        ▼
Open NEW SQLite connection
        │
        ▼
BEGIN IMMEDIATE TRANSACTION
  ← Acquires write lock on the database
  ← All other writers must wait (up to busy_timeout)
        │
        ▼
Validate order exists, is OPEN and not soft-deleted
Validate inventory exists and is not soft-deleted
SELECT inventory WHERE id = ? (within IMMEDIATE transaction)
  Read: total_quantity, reserved_quantity
  Compute: available = total - reserved
        │
        ▼
Check: available >= requested_quantity?
  NO  → ROLLBACK → raise InsufficientStockError (HTTP 409)
        │
       YES
        ▼
Check: duplicate active reservation for (order_id, inventory_id)?
  YES → ROLLBACK → raise DuplicateReservationError (HTTP 409)
        │
       NO
        ▼
INSERT INTO reservations (order_id, inventory_id, quantity, status='ACTIVE', expires_at)
        │
        ▼
UPDATE inventory SET reserved_quantity = reserved_quantity + quantity
        │
        ▼
INSERT INTO audit_events (RESERVED, quantity_delta = +quantity)
        │
        ▼
COMMIT
  ← Write lock released
        │
        ▼
Return 201 Created with reservation details
```

### Why This Works

The `BEGIN IMMEDIATE` transaction acquires a write lock **before** reading stock. No competing write transaction can modify stock between our check and update. Readers may still access committed snapshots. This eliminates the classic Time-Of-Check to Time-Of-Use (TOCTOU) race condition.

---

## 6. Concurrency Control Mechanism

### The Problem: TOCTOU Race Condition

```
Thread A: reads available = 10, needs 10 → OK
Thread B: reads available = 10, needs 10 → OK   ← happens before A commits
Thread A: reserves 10, available = 0
Thread B: reserves 10, available = -10 ← OVERSELL!
```

### The Solution: SQLite BEGIN IMMEDIATE

SQLite offers three transaction modes:

| Mode | Behaviour |
|------|-----------|
| `BEGIN` (DEFERRED) | Acquires locks lazily; reads can proceed before first write |
| `BEGIN IMMEDIATE` | Acquires a write lock immediately; blocks all other writers |
| `BEGIN EXCLUSIVE` | In WAL mode behaves like IMMEDIATE; in other journal modes also prevents concurrent reads |

We use `BEGIN IMMEDIATE` so that the moment a reservation request arrives, it owns the write lock. Any concurrent reservation request must wait until the first one commits or rolls back.

### Configuration

```python
# In database.py
conn.execute("PRAGMA journal_mode=WAL")     # WAL allows concurrent readers
conn.execute("PRAGMA foreign_keys=ON")       # Enforce FK constraints
conn.execute("PRAGMA busy_timeout=5000")     # Wait up to 5s for lock before error
```

### WAL Mode

Write-Ahead Logging (WAL) allows readers to continue reading the last committed snapshot while a writer holds the lock. This means GET requests (inventory listings) can generally continue using committed snapshots during an ongoing reservation transaction.

### Python Threading Locks — Why Not Sufficient

A Python `threading.Lock` only protects against threads within the **same process**. If two application instances run simultaneously (e.g., during deployment, testing, or horizontal scaling), Python locks offer no protection. SQLite's file-level locking works across processes.

### Duplicate Request Prevention

A unique index on `(order_id, inventory_id)` with a partial filter prevents the same coordinator from submitting the same reservation twice for an active/confirmed state. The check happens inside the IMMEDIATE transaction, so a concurrent duplicate cannot slip through.

---

## 7. Reservation Lifecycle

```
                        ┌───────────┐
                        │  Created  │
                        │  (Order)  │
                        └─────┬─────┘
                              │ POST /reservations
                              ▼
                        ┌───────────┐
                        │  ACTIVE   │◄──── Stock locked
                        └─────┬─────┘
               ┌──────────────┼──────────────┐
               │              │              │
     confirm   │    cancel    │    15 min    │
               │              │    passes    │
               ▼              ▼              ▼
        ┌──────────┐  ┌────────────┐  ┌──────────┐
        │CONFIRMED │  │ CANCELLED  │  │ EXPIRED  │
        └──────────┘  └────────────┘  └──────────┘
         Stock stays    Stock freed     Stock freed
         committed      immediately     by scheduler
```

### Status Transitions

| From | To | Trigger | Stock Effect |
|------|----|---------|--------------|
| — | ACTIVE | POST /reservations | reserved_quantity += quantity |
| ACTIVE | CONFIRMED | POST /reservations/{id}/confirm | No change (stock stays committed) |
| ACTIVE | CANCELLED | POST /reservations/{id}/cancel | reserved_quantity -= quantity |
| ACTIVE | EXPIRED | Scheduler job | reserved_quantity -= quantity |
| CONFIRMED | CANCELLED | POST /reservations/{id}/cancel | reserved_quantity -= quantity |

**Terminal states:** CANCELLED and EXPIRED. CONFIRMED reservations retain their allocation and may be cancelled.

---

## 8. Automatic Expiry Mechanism

### Scheduler Configuration

```python
# Default values (configurable via config.py / environment variables)
RESERVATION_TTL_MINUTES = 15        # How long an ACTIVE reservation stays valid
EXPIRY_CHECK_INTERVAL_SECONDS = 30  # How often the scheduler runs
```

### Expiry Job Algorithm

```
Every 30 seconds:
    BEGIN IMMEDIATE TRANSACTION
    
    SELECT id, inventory_id, quantity
    FROM reservations
    WHERE status = 'ACTIVE'
      AND expires_at <= NOW()          ← Only expired ones
      AND deleted_at IS NULL
    
    FOR EACH expired reservation:
        UPDATE reservations SET status = 'EXPIRED', expired_at = NOW()
        UPDATE inventory SET reserved_quantity = reserved_quantity - quantity
        INSERT INTO audit_events (EXPIRED, quantity_delta = -quantity)
    
    COMMIT
```

### Race Condition: Confirm vs Expire

Consider this scenario:
- Scheduler reads reservation R as ACTIVE and expired
- User confirms reservation R at the same time

**Protection mechanism:** Both operations use `BEGIN IMMEDIATE` and update `status` with a `WHERE status = 'ACTIVE'` clause. The operations are serialized by the write lock. Confirmation must also reject elapsed reservations; the scheduler skips reservations that are no longer ACTIVE. The SQL below illustrates the intended guards (NOW() denotes the current UTC time, not a literal SQLite function).

```sql
-- Confirm:
UPDATE reservations SET status = 'CONFIRMED', confirmed_at = NOW()
WHERE id = ? AND status = 'ACTIVE' AND expires_at > NOW()
-- If 0 rows updated → reservation already expired or cancelled → error

-- Expire:
UPDATE reservations SET status = 'EXPIRED', expired_at = NOW()
WHERE id = ? AND status = 'ACTIVE' AND expires_at <= NOW()
-- If 0 rows updated → reservation already confirmed or cancelled → skip
```

### Restart Recovery

On application startup, the scheduler immediately runs the expiry job. Any reservations that expired while the application was offline are caught and released on the first scheduler tick.

---

## 9. Seven-Year Data Retention Strategy

### Regulatory Context

The NGO operates under charitable trust obligations. Supply records may be audited by government bodies, funding agencies, or independent auditors. This project adopts a minimum **seven-year** retention requirement. Applicable statutory obligations must be verified separately by the organization.

### Application-Level Safeguards

This engine enforces the following at the application and database level:

1. **No hard deletes:** No `DELETE` SQL is executed against business tables (`inventory`, `orders`, `reservations`). Protected database operations also use triggers to prevent permanent deletion and audit modification or replacement. Archival copies do not authorize deletion of source audit records.

2. **Soft deletion:** Records are marked with a `deleted_at` timestamp. All normal queries filter `WHERE deleted_at IS NULL`.

3. **Restoration path:** Soft-deleted records can be restored, subject to business logic checks.

4. **Audit trail:** Every state change is recorded in `audit_events`, which is an append-only table with no update or delete operations.

5. **Timestamps preserved:** `created_at` is set once and never updated. `updated_at` reflects the latest modification.

### Backup and Operational Retention (Production Requirements)

> **Note:** The following are production infrastructure requirements beyond this application's scope but documented here for completeness.

| Requirement | Recommendation |
|-------------|----------------|
| Daily database backups | Provided SQLite backup utility |
| Backup storage duration | Minimum 7 years, preferably on offsite/cloud storage |
| Backup format | Compressed SQLite file + SHA-256 checksum |
| Backup verification | Monthly test restore to verify integrity |
| Retention policy enforcement | Cron job or cloud lifecycle policy deletes backups older than 7 years |
| Audit log archival | Optional archival copies without deleting source audit records |

The application includes backup and recovery utilities (`python scripts/backup.py` and `python scripts/restore.py backups/BACKUP_FILENAME.db`). Recovery writes a separate copy without overwriting the original. Automated scheduling, secure storage and seven-year retention enforcement remain operational responsibilities. See [RETENTION.md](RETENTION.md).

---

## 10. Soft Deletion and Restoration Logic

### Soft Delete Rules

#### Inventory
- An inventory item can be soft-deleted only if `reserved_quantity == 0` (no active holds).
- Soft deleting an inventory item does not cancel its historical reservations (they are already in terminal states).
- Soft-deleted items are excluded from stock checks and new reservations.

#### Orders
- An order can be soft-deleted only if it has no ACTIVE reservations.
- Soft-deleted orders are excluded from new reservations.

#### Reservations
- Only CANCELLED or EXPIRED reservations can be soft-deleted (they are terminal and have already released stock).
- ACTIVE and CONFIRMED reservations cannot be soft-deleted (stock is still tied up).

### Restoration Rules

#### Inventory
- A soft-deleted inventory item can always be restored (no dependency conflicts).
- After restoration, `reserved_quantity` is recalculated from stock-holding reservations (ACTIVE and CONFIRMED).

#### Orders
- A soft-deleted order can always be restored.
- Restoring an order does **not** reactivate cancelled or expired reservations.

#### Reservations
- A soft-deleted reservation (which must be CANCELLED or EXPIRED) can be restored.
- Restoration only restores the historical record — it does **not** re-lock stock.
- The reservation remains in its terminal state (CANCELLED or EXPIRED) after restoration.

### Soft Delete Flow

```
DELETE request arrives
        │
        ▼
Check entity exists and is not already soft-deleted
        │
        ▼
Check dependency rules (no active reservations, etc.)
        │
        ▼
SET deleted_at = NOW()
SET updated_at = NOW()
        │
        ▼
INSERT audit_event (SOFT_DELETED)
        │
        ▼
Return 200 OK (record is preserved, just hidden)
```

### Restoration Flow

```
RESTORE request arrives
        │
        ▼
Check entity exists and IS soft-deleted
        │
        ▼
SET deleted_at = NULL
SET updated_at = NOW()
        │
        ▼
INSERT audit_event (RESTORED)
        │
        ▼
Return 200 OK with restored record
```

---

## 11. Edge Cases and Error Handling

### Input Validation Errors (HTTP 422)

| Scenario | Handling |
|----------|----------|
| quantity ≤ 0 | Pydantic validator rejects with descriptive message |
| Missing required fields | Pydantic rejects with field-level errors |
| Invalid data types | FastAPI/Pydantic rejects automatically |

### Business Logic Errors (HTTP 409 Conflict)

| Scenario | Handling |
|----------|----------|
| Insufficient stock | `InsufficientStockError` → 409 with available quantity |
| Duplicate active reservation | `DuplicateReservationError` → 409 |
| Invalid status transition | `InvalidStateTransitionError` → 409 |
| Delete with active dependencies | `ActiveDependencyError` → 409 |

### Not Found Errors (HTTP 404)

| Scenario | Handling |
|----------|----------|
| Inventory item not found or soft-deleted | 404 |
| Order not found or soft-deleted | 404 |
| Reservation not found or soft-deleted | 404 |

### Database Errors

| Scenario | Handling |
|----------|----------|
| SQLite locked (busy_timeout exceeded) | Catch `OperationalError`, return 503 Service Unavailable |
| Unique constraint violation | Catch `IntegrityError`, return 409 |
| Foreign key violation | Catch `IntegrityError`, return 400 |
| CHECK constraint violation | Catch `IntegrityError`, return 400 |

### Concurrency Edge Cases

| Scenario | Handling |
|----------|----------|
| Two requests for last item | Only first gets the lock; second gets 409 |
| Confirm + Expire race | `WHERE status = 'ACTIVE'` clause; loser sees 0 rows and handles gracefully |
| Cancel already-cancelled | 409 Invalid state transition |
| Expire already-confirmed | Scheduler skips (0 rows updated) |
| Stock going negative | CHECK constraint prevents it; transaction rolls back |

### Data Integrity Safeguards

| Safeguard | Mechanism |
|-----------|-----------|
| Stock never negative | `CHECK (total_quantity >= 0)` and `CHECK (reserved_quantity >= 0)` |
| Reserved never exceeds total | `CHECK (reserved_quantity <= total_quantity)` |
| No duplicate active reservations | Partial UNIQUE index on `(order_id, inventory_id)` for live reservations, with application logic |
| FK integrity | `PRAGMA foreign_keys = ON` on every connection |
| Atomic transitions | All reads + writes in a single `BEGIN IMMEDIATE` transaction |

---

*Document Version: 1.1*  
*Last Updated: 2026-12-01*  
*Author: Mamo Technolabs LLP — Internship Project*
