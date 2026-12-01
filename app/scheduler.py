"""
scheduler.py — Background Expiry Scheduler

Uses APScheduler to periodically expire stale reservations.
Managed via FastAPI lifespan (startup/shutdown).
"""
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import EXPIRY_CHECK_INTERVAL_SECONDS, DB_PATH
from app.reservation_service import expire_stale_reservations

logger = logging.getLogger(__name__)

# Module-level scheduler instance (created once per application process)
_scheduler: BackgroundScheduler | None = None


def _run_expiry_job(db_path: str = DB_PATH) -> None:
    """
    Job function executed by APScheduler.
    Wraps expire_stale_reservations() with logging and error handling.
    """
    try:
        count = expire_stale_reservations(db_path)
        if count > 0:
            logger.info(f"[Scheduler] Expired {count} stale reservation(s).")
    except Exception as exc:
        logger.error(f"[Scheduler] Error during expiry job: {exc}", exc_info=True)


def start_scheduler(db_path: str = DB_PATH) -> None:
    """
    Start the background scheduler.
    Safe to call multiple times — will not start a second scheduler.
    """
    global _scheduler

    if _scheduler is not None and _scheduler.running:
        logger.warning("[Scheduler] Already running. Skipping start.")
        return

    _scheduler = BackgroundScheduler(daemon=True)
    _scheduler.add_job(
        func=_run_expiry_job,
        trigger=IntervalTrigger(seconds=EXPIRY_CHECK_INTERVAL_SECONDS),
        id="expire_reservations",
        name="Expire Stale Reservations",
        replace_existing=True,
        kwargs={"db_path": db_path},
    )
    _scheduler.start()
    logger.info(
        f"[Scheduler] Started. Expiry job runs every {EXPIRY_CHECK_INTERVAL_SECONDS}s."
    )

    # Run once immediately to catch any reservations that expired while the
    # application was offline (e.g., after a restart).
    _run_expiry_job(db_path)


def stop_scheduler() -> None:
    """
    Gracefully stop the background scheduler.
    Called during FastAPI application shutdown.
    """
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("[Scheduler] Stopped.")
    _scheduler = None


def get_scheduler() -> BackgroundScheduler | None:
    """Return the current scheduler instance (for testing or introspection)."""
    return _scheduler
