# Data Retention and Recovery Policy

## 1. Purpose

The Inventory Reservation Engine is designed to preserve NGO inventory, order, reservation and audit records for a minimum of seven years.

## 2. Data Retention Rules

- The project requires records to be retained for at least seven years; statutory obligations must be verified separately.
- Permanent deletion is prohibited through normal application operations.
- Soft deletion is used instead of physical deletion.
- Soft-deleted records can be restored subject to business rules.
- Historical audit records must remain unchanged.

## 3. Database Protection

- Database triggers prevent permanent deletion through protected database operations.
- Audit history is protected against modification and replacement.
- Database transactions maintain data consistency.
- Concurrency-safe locking prevents overselling.

## 4. Backup Policy

- Daily database backups are recommended.
- Backups use unique timestamped filenames.
- SQLite integrity checks validate backup consistency.
- Historical backups must be stored securely with restricted access. Production storage should preserve backups for at least seven years and use checksums and periodic restore verification.
- Backup copies should also be maintained in a separate secure storage location.

## 5. Backup Procedure

Run the following command from the project root:

```bash
python scripts/backup.py
```

The backup is saved in the `backups/` directory.

## 6. Recovery Procedure

Run the following command:

```bash
python scripts/restore.py backups/BACKUP_FILENAME.db
```

The recovered database is saved in the `restored/` directory without overwriting the original database.

Replace `BACKUP_FILENAME.db` with the actual backup filename. The recovered database must be verified before being used in production.

## 7. Testing and Verification

Automated tests verify:

- Soft deletion and restoration.
- Permanent deletion protection.
- Audit history protection.
- Database backup and recovery.
- Preservation of historical records.
- Database integrity after recovery.

## 8. Security and Privacy

Database files, backups and recovered copies must not be committed to GitHub repositories. Review screenshots for personal or sensitive data before publication.

Access to historical records and backups must be restricted to authorized personnel.

## 9. Production Responsibilities

The organization must configure automated daily backups, secure long-term storage, access controls and periodic recovery testing to maintain the seven-year retention requirement.

The application provides retention safeguards and recovery utilities, but operational compliance depends on proper deployment and maintenance.