"""One-time import of legacy files. Original files are never changed or deleted."""

import argparse
import csv
import hashlib
import io
import json
import os
import tempfile
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from app.config import get_settings
from app.storage import LOG_FIELDS, SQLiteStore, normalize_user


def _parse(kind, raw):
    try:
        text = raw.decode("utf-8-sig")
        if kind == "users":
            records = json.loads(text)
            if not isinstance(records, dict):
                raise ValueError("User store must be an object.")
            result = {}
            for key, value in records.items():
                record = normalize_user(key, value)
                if record["email"] in result:
                    raise ValueError("Duplicate normalized email.")
                result[record["email"]] = record
            return result
        if not text.strip():
            return []
        reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        fields = reader.fieldnames or []
        if "timestamp" not in fields or len(set(fields)) != len(fields) or "" in fields:
            raise ValueError("Invalid CSV header.")
        rows = list(reader)
        if any(None in row or any(value is None for value in row.values()) for row in rows):
            raise ValueError("Malformed CSV row.")
        return rows
    except (ValueError, TypeError, csv.Error, UnicodeError) as exc:
        raise ValueError(f"Invalid legacy {kind} file; nothing was imported.") from exc


def migrate_legacy(settings, *, verify_existing=False):
    store = SQLiteStore(settings.db_path)
    sources = {
        "users": settings.user_store_path,
        **{kind: getattr(settings, f"{kind}_log_path") for kind in LOG_FIELDS},
    }
    pending, imported = [], {}
    with store.connection() as connection:
        for kind, path in sources.items():
            path = Path(path).resolve()
            previous = connection.execute(
                "SELECT * FROM legacy_imports WHERE kind = ? ORDER BY id LIMIT 1", (kind,)
            ).fetchone()
            if previous:
                if (
                    verify_existing
                    and path.exists()
                    and hashlib.sha256(path.read_bytes()).hexdigest() != previous["sha256"]
                ):
                    raise ValueError(
                        f"Legacy {kind} source changed after import; automatic reimport refused."
                    )
                continue
            if not path.exists():
                continue
            raw = path.read_bytes()
            pending.append((kind, path, raw, _parse(kind, raw)))
    if not pending:
        return imported

    backup_root = settings.db_path.parent / "legacy-backups"
    backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory = Path(tempfile.mkdtemp(prefix="import-", dir=backup_root))
    for kind, path, raw, _ in pending:
        destination = directory / f"{kind}{path.suffix}"
        descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(raw)

    with store.connection(write=True) as connection:
        for kind, path, raw, records in pending:
            if connection.execute("SELECT 1 FROM legacy_imports WHERE kind=?", (kind,)).fetchone():
                continue
            digest = hashlib.sha256(raw).hexdigest()
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(
                    "Legacy files changed during migration; retry after stopping old writers."
                )
            if kind == "users":
                before = store._load_users(connection)
                if any(
                    email in before and before[email] != record for email, record in records.items()
                ):
                    raise ValueError(
                        "Existing SQLite users conflict with legacy users; nothing was overwritten."
                    )
                store._sync_users(connection, {**before, **records}, before)
            cursor = connection.execute(
                "INSERT INTO legacy_imports(kind, source, sha256, row_count, imported_at, backup_path) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    kind,
                    str(path),
                    digest,
                    len(records),
                    datetime.now(UTC).isoformat(),
                    str(directory / f"{kind}{path.suffix}"),
                ),
            )
            if kind != "users":
                for number, row in enumerate(records, 1):
                    store._insert_log(
                        connection, kind, row, import_id=cursor.lastrowid, legacy_row=number
                    )
            imported[kind] = len(records)
    return imported


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backup-db", type=Path, help="Create a consistent SQLite backup; refuse to overwrite."
    )
    args = parser.parse_args()
    settings = get_settings()
    try:
        result = migrate_legacy(settings, verify_existing=True)
        store = SQLiteStore(settings.db_path)
        if args.backup_db:
            store.backup(args.backup_db)
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(2, f"Storage migration stopped: {exc}\n")
    print(
        json.dumps(
            {"database": str(settings.db_path), "imported": result, "counts": store.counts()}
        )
    )


if __name__ == "__main__":
    main()
