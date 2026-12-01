import sqlite3
import sys
from pathlib import Path
from contextlib import closing
from datetime import datetime, timezone


ROOT = Path(__file__).resolve().parent.parent


def restore_backup(backup_file):
    backup_path = Path(backup_file).resolve()

    if not backup_path.is_file():
        raise FileNotFoundError("Backup file not found.")

    timestamp = datetime.now(timezone.utc).strftime(
        "%Y%m%d_%H%M%S_%f"
    )

    restore_dir = ROOT / "restored"
    restore_dir.mkdir(exist_ok=True)

    restore_path = restore_dir / f"inventory_{timestamp}.db"

    with closing(sqlite3.connect(
        backup_path.as_uri() + "?mode=ro", uri=True
    )) as source:

        result = source.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0]

        if result != "ok":
            raise RuntimeError("Backup database is corrupted.")

        with closing(sqlite3.connect(restore_path)) as target:
            source.backup(target)

    print("Database restored successfully!")
    print(f"Location: {restore_path}")
    print("Original database remains unchanged.")

    return restore_path


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError(
                "Usage: python scripts/restore.py BACKUP_FILE"
            )

        restore_backup(sys.argv[1])

    except Exception as error:
        raise SystemExit(f"Restore failed: {error}")
