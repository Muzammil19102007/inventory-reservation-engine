import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from contextlib import closing


ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "inventory.db"
BACKUP_DIR = ROOT / "backups"


def create_backup():
    if not DB_PATH.is_file():
        raise FileNotFoundError("Database not found.")

    BACKUP_DIR.mkdir(exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime(
        "%Y%m%d_%H%M%S_%f"
    )

    backup_path = BACKUP_DIR / f"inventory_{timestamp}.db"

    with closing(sqlite3.connect(DB_PATH)) as source:
        with closing(sqlite3.connect(backup_path)) as target:
            source.backup(target)

            result = target.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]

            if result != "ok":
                raise RuntimeError("Backup integrity check failed.")

    print("Backup created successfully!")
    print(f"Location: {backup_path}")
    return backup_path


if __name__ == "__main__":
    try:
        create_backup()
    except Exception as error:
        raise SystemExit(f"Backup failed: {error}")
