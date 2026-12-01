import time

import app.scheduler as scheduler
import app.reservation_service as res_svc
import app.inventory_service as inv_svc


def test_automatic_background_expiry(
    tmp_db, notebook, order_a, monkeypatch
):
    monkeypatch.setattr(
        scheduler,
        "EXPIRY_CHECK_INTERVAL_SECONDS",
        1
    )

    scheduler.start_scheduler(db_path=tmp_db)

    try:
        reservation = res_svc.create_reservation(
            order_id=order_a["id"],
            inventory_id=notebook["id"],
            quantity=20,
            ttl_minutes=0,
            db_path=tmp_db
        )

        deadline = time.monotonic() + 10

        while time.monotonic() < deadline:
            result = res_svc.get_reservation_by_id(
                reservation["id"],
                db_path=tmp_db
            )

            if result["status"] == "EXPIRED":
                break

            time.sleep(0.1)

        assert result["status"] == "EXPIRED"

        item = inv_svc.get_inventory_by_id(
            notebook["id"],
            db_path=tmp_db
        )

        assert item["reserved_quantity"] == 0
        assert item["available_quantity"] == 100

    finally:
        scheduler.stop_scheduler()


def test_scheduler_start_and_stop(tmp_db):
    try:
        scheduler.start_scheduler(db_path=tmp_db)

        instance = scheduler.get_scheduler()

        assert instance is not None
        assert instance.running

        scheduler.start_scheduler(db_path=tmp_db)

        assert scheduler.get_scheduler() is instance

    finally:
        scheduler.stop_scheduler()

    assert scheduler.get_scheduler() is None
