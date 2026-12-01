import sqlite3
from pathlib import Path
from contextlib import closing

import scripts.backup as backup
import scripts.restore as restore
import app.reservation_service as res_svc


def test_backup_and_restore(tmp_db, notebook, order_a,
                            tmp_path, monkeypatch):

    monkeypatch.setattr(backup, "DB_PATH", Path(tmp_db))
    monkeypatch.setattr(
        backup, "BACKUP_DIR", tmp_path / "backups"
    )
    monkeypatch.setattr(restore, "ROOT", tmp_path)

    res_svc.create_reservation(
        order_id=order_a["id"],
        inventory_id=notebook["id"],
        quantity=10,
        db_path=tmp_db
    )

    backup_file = backup.create_backup()
    assert backup_file.is_file()

    restored_file = restore.restore_backup(backup_file)
    assert restored_file.is_file()
    assert restored_file != backup_file

    with closing(sqlite3.connect(tmp_db)) as original:
        with closing(sqlite3.connect(restored_file)) as recovered:

            for table in [
                "inventory",
                "orders",
                "reservations",
                "audit_events"
            ]:
                original_data = original.execute(
                    f"SELECT * FROM {table} ORDER BY id"
                ).fetchall()

                restored_data = recovered.execute(
                    f"SELECT * FROM {table} ORDER BY id"
                ).fetchall()

                assert len(original_data) > 0
                assert original_data == restored_data

            assert recovered.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"
