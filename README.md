# Inventory Reservation Engine

**Organization:** Mamo Technolabs LLP  
**Domain:** Non-profit NGO — Rural Education Drives  
**Stage:** Stage 1 – Core Engineering  
**Student:** B.Tech CSE, 3rd Semester  
**Deadline:** 3 December 2026  

---

## Project Introduction

A backend engine that lets NGO field coordinators reserve educational supplies (notebooks, pencils, textbooks, school bags, stationery kits) against supply orders — safely, even when multiple coordinators submit requests at the same time.

---

## Problem Statement

An NGO runs rural education drives and must distribute supplies to students in remote areas. Coordinators submit supply orders through a central system. Without reservation control:

- Two coordinators can both see "50 notebooks available"
- Both proceed to allocate 50 notebooks each
- Result: 100 notebooks promised, only 50 exist → supply shortfall → students go without

This engine solves that problem using **atomic database transactions** that lock the stock level while checking and reserving, eliminating the race condition entirely.

---

## Features

| Feature | Description |
|---------|-------------|
| **Inventory management** | Add, view, update educational supply items |
| **Stock tracking** | View available vs. reserved quantities in real time |
| **Concurrent-safe reservations** | SQLite `BEGIN IMMEDIATE` prevents overselling |
| **Reservation lifecycle** | ACTIVE → CONFIRMED / CANCELLED / EXPIRED |
| **Auto-expiry** | Background scheduler releases stale reservations every 30s |
| **Soft deletion** | Records preserved through soft deletion; supports a seven-year retention policy |
| **Restoration** | Soft-deleted records can be restored safely |
| **Audit trail** | Append-only event log for every state change |
| **REST API** | REST endpoints with Swagger UI documentation |
| **Automated tests** | 118 passing tests in the latest reported local run, covering concurrency, edge cases, and lifecycle |

---

## Technology Stack

| Technology | Version | Purpose |
|------------|---------|---------|
| Python | 3.11+ | Core language |
| FastAPI | 0.115 | REST API framework |
| SQLite (sqlite3) | Built-in | Persistent database |
| APScheduler | 3.10 | Background expiry scheduler |
| Pydantic | 2.10 | Request/response validation |
| Pytest | 8.3 | Automated testing |
| Uvicorn | 0.32 | ASGI server |
| Swagger UI | Built-in | Interactive API docs |

---

## Architecture

```
Client (Swagger UI / curl / Postman)
        │
        ▼
FastAPI Application (main.py)
  ├── Routers: /inventory, /orders, /reservations
  ├── Pydantic Schemas (schemas.py)
  └── Error Handlers (errors.py)
        │
        ▼
Service Layer
  ├── inventory_service.py  — CRUD, soft delete, restore
  └── reservation_service.py — Reserve, confirm, cancel, expire
        │
        ▼
database.py — Connection factory (WAL + FK + busy_timeout)
        │
        ▼
SQLite Database (WAL mode)
  inventory | orders | reservations | audit_events
        
APScheduler (Background Thread)
  └── Every 30s: expire_stale_reservations()
```

---

## Project Structure

```
inventory-reservation-engine/
├── app/
│   ├── __init__.py          # Package marker
│   ├── main.py              # FastAPI app, routers, lifespan
│   ├── config.py            # Configurable constants
│   ├── database.py          # Connection factory, schema init
│   ├── schemas.py           # Pydantic models
│   ├── inventory_service.py # Inventory CRUD and soft delete
│   ├── reservation_service.py # Reservation engine (core)
│   ├── scheduler.py         # APScheduler background job
│   └── errors.py            # Domain exceptions
├── tests/
│   ├── conftest.py          # Shared fixtures
│   ├── test_inventory.py    # Inventory CRUD tests
│   ├── test_reservations.py # Reservation lifecycle tests
│   ├── test_concurrency.py  # Concurrency and locking tests
│   ├── test_expiry.py       # Auto-expiry and scheduler tests
│   ├── test_soft_delete.py  # Soft delete and restore tests
│   └── test_api.py          # REST API endpoint tests
├── scripts/                  # Backup and recovery utilities
│   ├── backup.py
│   └── restore.py
├── RETENTION.md             # Retention and recovery policy
├── screenshots/             # API screenshots (manual)
├── .github/
│   └── workflows/
│       └── tests.yml        # GitHub Actions CI
├── DESIGN.md                # Architecture and design document
├── README.md                # This file
├── requirements.txt         # Python dependencies
└── .gitignore
```

---

## Windows Setup Instructions

### Prerequisites

- Python 3.11 or higher: https://python.org/downloads
- Git: https://git-scm.com

Verify your Python version:
```
python --version
```

### 1. Create a Virtual Environment

Open PowerShell in the project folder:

```powershell
python -m venv venv
```

### 2. Activate the Virtual Environment

```powershell
.\venv\Scripts\Activate.ps1
```

You should see `(venv)` at the start of your prompt.

### 3. Install Dependencies

```powershell
pip install -r requirements.txt
```

### 4. Run the Application

```powershell
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

The server starts at `http://127.0.0.1:8000`

### 5. Open Swagger UI

Navigate to: **http://127.0.0.1:8000/docs**

The interactive Swagger UI lets you try all endpoints directly in the browser.

---

## API Endpoint Reference

### Inventory

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/inventory` | Add a new inventory item |
| `GET` | `/inventory` | List all inventory items |
| `GET` | `/inventory/{id}` | Get item by ID with stock levels |
| `PATCH` | `/inventory/{id}` | Update description / quantity / unit |
| `DELETE` | `/inventory/{id}` | Soft-delete an item |
| `POST` | `/inventory/{id}/restore` | Restore a soft-deleted item |
| `GET` | `/inventory/{id}/audit` | View full audit history |

### Orders

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/orders` | Create a new supply order |
| `GET` | `/orders` | List all orders |
| `GET` | `/orders/{id}` | Get order by ID |
| `DELETE` | `/orders/{id}` | Soft-delete an order |
| `POST` | `/orders/{id}/restore` | Restore a soft-deleted order |

### Reservations

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/reservations` | Reserve inventory against an order |
| `GET` | `/reservations` | List reservations (filterable by status, order, item) |
| `GET` | `/reservations/{id}` | Get reservation by ID |
| `POST` | `/reservations/{id}/confirm` | Confirm an ACTIVE reservation |
| `POST` | `/reservations/{id}/cancel` | Cancel ACTIVE or CONFIRMED reservation |
| `DELETE` | `/reservations/{id}` | Soft-delete a terminal reservation |
| `POST` | `/reservations/{id}/restore` | Restore a soft-deleted reservation |
| `GET` | `/reservations/{id}/history` | View full audit history |

---

## Example API Requests

The curl examples below use Bash syntax (e.g., Git Bash). On Windows PowerShell, Swagger UI is an alternative. Replace example IDs with actual IDs returned by creation endpoints.

### Add Inventory

```bash
curl -X POST http://127.0.0.1:8000/inventory \
  -H "Content-Type: application/json" \
  -d '{"name": "Notebook", "total_quantity": 500, "description": "80-page ruled", "unit": "piece"}'
```

### Create an Order

```bash
curl -X POST http://127.0.0.1:8000/orders \
  -H "Content-Type: application/json" \
  -d '{"order_ref": "ORD-2024-001", "requester_name": "Priya Sharma", "requester_email": "priya@ngo.org"}'
```

### Reserve Inventory

```bash
curl -X POST http://127.0.0.1:8000/reservations \
  -H "Content-Type: application/json" \
  -d '{"order_id": 1, "inventory_id": 1, "quantity": 50}'
```

### Confirm a Reservation

```bash
curl -X POST http://127.0.0.1:8000/reservations/1/confirm
```

### Cancel a Reservation

```bash
curl -X POST http://127.0.0.1:8000/reservations/1/cancel
```

---

## Running Automated Tests

```powershell
python -m pytest -v
```

Run a specific test file:

```powershell
python -m pytest tests/test_concurrency.py -v
```

Run with verbose output and short tracebacks:

```powershell
python -m pytest -v --tb=short
```

---

### Latest verification — 1 December 2026

- Local test result: **118 passed, 1 warning, 0 failures** (reported run using Python 3.14.6).
- The warning concerns Starlette/httpx deprecation.
- Manual Swagger checks covered inventory and order creation, reservation creation, duplicate rejection, insufficient stock rejection, cancellation, stock recovery and confirmation.
- Remaining manual checks (expiry, soft deletion, restoration and audit history) were skipped; automated testing is the verification route for these features.
- Backup and recovery utilities were exercised locally without overwriting the original database.

## Backup and Recovery

From the project root:

```powershell
python scripts/backup.py
python scripts/restore.py backups/BACKUP_FILENAME.db
```

Replace `BACKUP_FILENAME.db` with the actual backup filename. Backups are written to `backups/` and recovered copies to `restored/`. Do not commit database files or backup directories. See [RETENTION.md](RETENTION.md) for operational requirements.

---

## Concurrency Mechanism Explained

### The Problem

Without protection, two simultaneous requests can both read "10 notebooks available", both decide to reserve 10 each, and together oversell 10 notebooks that don't exist.

### The Solution: `BEGIN IMMEDIATE`

Every reservation goes through this sequence:

```
1. BEGIN IMMEDIATE       ← Acquires write lock BEFORE reading
2. Read available stock  ← Safe: no other writer can interfere
3. Check availability    ← Reject if insufficient
4. INSERT reservation    ← Record the hold
5. UPDATE inventory      ← Lock the stock
6. COMMIT                ← Release lock
```

SQLite's file-level locking ensures this works even across multiple application processes — unlike Python `threading.Lock`, which only protects threads within the same process.

### WAL Mode

Write-Ahead Logging (WAL) is enabled so read requests (GET endpoints) can generally continue using a committed snapshot during a reservation write. Only writers block other writers.

### Busy Timeout

Configured to 5 seconds. If a lock cannot be acquired within 5 seconds, the request returns HTTP 503 (Service Unavailable) with a retry message.

---

## Data Retention Policy

### Application Safeguards (Implemented in this Codebase)

- **No hard deletes**: No `DELETE` SQL is ever executed against business tables.
- **Soft deletion**: Records are hidden by setting `deleted_at`, not removed.
- **Audit trail**: State changes are recorded in the append-only `audit_events` table. Database triggers protect historical records against deletion and audit modification or replacement.
- **Immutable timestamps**: `created_at` is set once and never changed.
- **Restoration**: Soft-deleted records can be restored subject to business rules.

### Production Backup Requirements (Operational Deployment)

> Local backup and restore utilities are included. Scheduling, secure storage and long-term retention must be configured by the operations team.

| Requirement | Recommendation |
|-------------|----------------|
| Daily backups | SQLite backup API (use the provided backup utility) |
| Retention period | Minimum 7 years |
| Storage | Offsite / cloud (e.g., Google Cloud Storage, S3) |
| Format | Compressed SQLite + SHA-256 checksum |
| Verification | Monthly test restore |
| Archival | Optional archival copies; preserve protected source audit records |

---

## Known Limitations

1. **Single node only**: SQLite is a single-file database. For multi-server deployments, switch to PostgreSQL with `SELECT ... FOR UPDATE`.

2. **No authentication**: API endpoints are open. Add OAuth2 or API key middleware for production.

3. **No pagination**: Large inventory or reservation lists are returned in full. Add `LIMIT`/`OFFSET` for production datasets.

4. **Scheduler in-process**: APScheduler runs in the same process as the API. For production, use Celery Beat or a separate worker process.

5. **No email notifications**: Expiry events are logged but no emails are sent to coordinators.

---

## Future Improvements

- PostgreSQL support for horizontal scaling
- Authentication and role-based access control (admin vs. field coordinator)
- Email/SMS alerts when reservations are about to expire
- Pagination and filtering on list endpoints
- Dashboard UI for NGO coordinators
- Bulk reservation creation from CSV/Excel
- Webhook support for integration with order management systems
- Docker containerisation

---

## Educational Items Supported

The system ships with support for all educational supply types relevant to the NGO's rural education drives:

- **Notebook** — 80-page ruled notebooks
- **Pencil** — HB pencils
- **Textbook** — Subject-specific textbooks
- **School Bag** — Waterproof school bags
- **Stationery Kit** — Complete stationery set (eraser, sharpener, ruler, etc.)

Any other item can be added through the `POST /inventory` endpoint.

---

*Built by an intern at Mamo Technolabs LLP for the NGO Rural Education Drive project.*  
*Designed to be clean, modular, and educational for second-year engineering students.*
