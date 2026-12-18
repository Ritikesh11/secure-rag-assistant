import csv
import hashlib
import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

import pytest

from app.config import Settings
from app.migrate import migrate_legacy
from app.rbac import DEFAULT_USER_RECORDS
from app.storage import APPLICATION_ID, SCHEMA_VERSION, SQLiteStore


@pytest.fixture
def legacy(tmp_path):
    tmp_path = tmp_path / "legacy"
    tmp_path.mkdir()
    return Settings(
        _env_file=None,
        database_path=tmp_path / "assistant.sqlite3",
        user_store_path=tmp_path / "users.json",
        usage_log_path=tmp_path / "usage.csv",
        audit_log_path=tmp_path / "audit.csv",
        feedback_log_path=tmp_path / "feedback.csv",
        groq_api_key=None,
    )


def write_csv(path, rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    path.write_text(output.getvalue())


def test_sqlite_schema_users_and_reopen(tmp_path):
    path = tmp_path / "state.sqlite3"
    store = SQLiteStore(path)
    store.replace_users(DEFAULT_USER_RECORDS)
    reopened = SQLiteStore(path)
    assert len(reopened.load_users()) == 7
    assert reopened.users_initialized()
    assert reopened.load_users()["maya.marketing@northstar.local"]["departments"] == ["marketing"]
    with reopened.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert connection.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert path.stat().st_mode & 0o777 == 0o600


def test_migration_preserves_users_and_log_cells_is_idempotent(legacy):
    records = deepcopy(DEFAULT_USER_RECORDS)
    email = "maya.marketing@northstar.local"
    records[email].update(active=False, auth_version=8, title="Changed title", preference="compact")
    records[email]["password_hint"] = "should-not-be-in-sqlite"
    legacy.user_store_path.write_text(json.dumps(records))
    usage = {
        "timestamp": "2026-12-09T18:00:00Z",
        "user_email": email,
        "prompt_tokens": "0010",
        "completion_tokens": "20",
        "total_cost_usd": "0.0000100",
        "question": "Line one\nLine two",
        "custom": "kept",
    }
    write_csv(legacy.usage_log_path, [usage, usage])
    write_csv(
        legacy.audit_log_path,
        [{"timestamp": "not-a-date", "question": "=FORMULA", "source_count": "unknown"}],
    )
    write_csv(
        legacy.feedback_log_path,
        [{"timestamp": "2026-12-09", "rating": "helpful", "answer": "Answer"}],
    )
    paths = [
        legacy.user_store_path,
        legacy.usage_log_path,
        legacy.audit_log_path,
        legacy.feedback_log_path,
    ]
    before = {p: p.read_bytes() for p in paths}
    assert migrate_legacy(legacy) == {"users": 7, "usage": 2, "audit": 1, "feedback": 1}
    store = SQLiteStore(legacy.db_path)
    assert store.counts() == {"users": 7, "usage": 2, "audit": 1, "feedback": 1}
    migrated = store.load_users()[email]
    for field in ["password_hash", "title", "active", "auth_version", "preference"]:
        assert migrated[field] == records[email][field]
    assert "password_hint" not in migrated
    row = store.read_logs("usage")[0]
    assert all(row[key] == value for key, value in usage.items())
    assert row["mode"] == "legacy_unknown"
    assert store.read_logs("usage")[0] == store.read_logs("usage")[1]
    assert store.read_logs("audit")[0]["source_count"] == "unknown"
    assert migrate_legacy(legacy, verify_existing=True) == {}
    assert {p: p.read_bytes() for p in paths} == before
    with store.connection() as connection:
        backups = connection.execute(
            "SELECT source, backup_path, sha256 FROM legacy_imports"
        ).fetchall()
    assert len(backups) == 4
    for entry in backups:
        saved = Path(entry["backup_path"])
        assert saved.read_bytes() == before[Path(entry["source"])]
        assert saved.stat().st_mode & 0o777 == 0o600
        assert hashlib.sha256(saved.read_bytes()).hexdigest() == entry["sha256"]


def test_malformed_source_imports_nothing_and_can_retry(legacy):
    legacy.user_store_path.write_text(json.dumps(DEFAULT_USER_RECORDS))
    legacy.audit_log_path.write_text("timestamp,question\n2026-12-09,hello,extra-cell\n")
    with pytest.raises(ValueError, match="Invalid legacy audit"):
        migrate_legacy(legacy)
    store = SQLiteStore(legacy.db_path)
    assert store.counts() == {"users": 0, "usage": 0, "audit": 0, "feedback": 0}
    assert not store.users_initialized()
    legacy.audit_log_path.write_text("timestamp,question\n2026-12-09,hello\n")
    assert migrate_legacy(legacy) == {"users": 7, "audit": 1}


def test_import_conflict_does_not_overwrite_existing_account(legacy):
    store = SQLiteStore(legacy.db_path)
    store.replace_users(DEFAULT_USER_RECORDS)
    changed = deepcopy(DEFAULT_USER_RECORDS)
    changed["maya.marketing@northstar.local"]["title"] = "Conflicting profile"
    legacy.user_store_path.write_text(json.dumps(changed))
    write_csv(legacy.audit_log_path, [{"timestamp": "2026-12-09", "question": "kept"}])
    with pytest.raises(ValueError, match="conflict"):
        migrate_legacy(legacy)
    assert store.load_users()["maya.marketing@northstar.local"]["title"] == "Marketing Manager"
    assert store.read_logs("audit") == []
    with store.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM legacy_imports").fetchone()[0] == 0


def test_import_transaction_rolls_back_after_database_error(legacy, monkeypatch):
    legacy.user_store_path.write_text(json.dumps(DEFAULT_USER_RECORDS))
    write_csv(legacy.audit_log_path, [{"timestamp": "2026-12-09", "question": "hello"}])

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("simulated full disk")

    monkeypatch.setattr(SQLiteStore, "_insert_log", fail)
    with pytest.raises(sqlite3.OperationalError):
        migrate_legacy(legacy)
    assert SQLiteStore(legacy.db_path).counts() == {
        "users": 0,
        "usage": 0,
        "audit": 0,
        "feedback": 0,
    }


def test_changed_legacy_source_not_silently_reimported(legacy):
    write_csv(legacy.audit_log_path, [{"timestamp": "2026-12-09", "question": "first"}])
    migrate_legacy(legacy)
    write_csv(legacy.audit_log_path, [{"timestamp": "2026-12-09", "question": "second"}])
    with pytest.raises(ValueError, match="changed after import"):
        migrate_legacy(legacy, verify_existing=True)
    assert migrate_legacy(legacy) == {}
    assert SQLiteStore(legacy.db_path).read_logs("audit")[0]["question"] == "first"


def test_relocated_legacy_sources_do_not_duplicate_logs_or_restore_old_profiles(legacy):
    legacy.user_store_path.write_text(json.dumps(DEFAULT_USER_RECORDS))
    write_csv(legacy.usage_log_path, [{"timestamp": "2026-12-09", "prompt_tokens": "1"}] * 2)
    migrate_legacy(legacy)
    store = SQLiteStore(legacy.db_path)
    with store.edit_users() as users:
        users["maya.marketing@northstar.local"]["title"] = "Current SQLite profile"
    moved = legacy.user_store_path.parent / "relocated"
    moved.mkdir()
    for source in [legacy.user_store_path, legacy.usage_log_path]:
        (moved / source.name).write_bytes(source.read_bytes())
    settings = legacy.model_copy(
        update={"user_store_path": moved / "users.json", "usage_log_path": moved / "usage.csv"}
    )
    assert migrate_legacy(settings, verify_existing=True) == {}
    assert store.counts()["usage"] == 2
    assert store.load_users()["maya.marketing@northstar.local"]["title"] == "Current SQLite profile"


def test_concurrent_import_does_not_duplicate_legacy_rows(legacy):
    legacy.user_store_path.write_text(json.dumps(DEFAULT_USER_RECORDS))
    write_csv(legacy.usage_log_path, [{"timestamp": "2026-12-09", "prompt_tokens": "1"}] * 3)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: migrate_legacy(legacy), range(4)))
    assert SQLiteStore(legacy.db_path).counts()["usage"] == 3


def test_serialized_user_edits_do_not_lose_increments(tmp_path):
    store = SQLiteStore(tmp_path / "state.sqlite3")
    store.replace_users(DEFAULT_USER_RECORDS)
    email = "maya.marketing@northstar.local"

    def increment(_):
        with SQLiteStore(store.path).edit_users() as users:
            users[email]["auth_version"] += 1

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(increment, range(24)))
    assert store.load_users()[email]["auth_version"] == 24


def test_concurrent_log_inserts_and_recent_order(tmp_path):
    path = tmp_path / "state.sqlite3"

    def insert(number):
        SQLiteStore(path).append_log(
            "audit", {"timestamp": "2026-12-09", "question": f"row-{number}"}
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(insert, range(30)))
    store = SQLiteStore(path)
    all_rows = store.read_logs("audit")
    assert len(all_rows) == 30 and len({row["question"] for row in all_rows}) == 30
    assert store.read_logs("audit", limit=3) == all_rows[-3:]


def test_zero_log_limit_returns_no_rows(tmp_path):
    store = SQLiteStore(tmp_path / "state.sqlite3")
    store.append_log("audit", {"timestamp": "2026-12-18", "question": "saved"})
    assert store.read_logs("audit", limit=0) == []
    assert len(store.read_logs("audit", limit=None)) == 1


@pytest.mark.parametrize("limit", [-1, True, False, 1.5, "1"])
def test_invalid_log_limits_are_rejected(tmp_path, limit):
    store = SQLiteStore(tmp_path / "state.sqlite3")
    with pytest.raises(ValueError, match="nonnegative integer"):
        store.read_logs("audit", limit=limit)


def test_invalid_identifiers_and_failed_edit_do_not_corrupt_data(tmp_path):
    store = SQLiteStore(tmp_path / "state.sqlite3")
    store.replace_users(DEFAULT_USER_RECORDS)
    with pytest.raises(ValueError):
        store.append_log("audit; DROP TABLE users", {})
    with pytest.raises(ValueError):
        store.read_logs("users")
    with pytest.raises(ValueError):
        with store.edit_users() as users:
            users["maya.marketing@northstar.local"]["role"] = "root"
    assert store.load_users()["maya.marketing@northstar.local"]["role"] == "employee"


def test_database_backup_and_restore(tmp_path):
    store = SQLiteStore(tmp_path / "state.sqlite3")
    store.replace_users(DEFAULT_USER_RECORDS)
    store.append_log("audit", {"timestamp": "2026-12-09", "question": "saved"})
    backup = tmp_path / "saved.sqlite3"
    store.backup(backup)
    with pytest.raises(FileExistsError):
        store.backup(backup)
    restored = SQLiteStore(backup)
    assert restored.load_users() == store.load_users()
    assert restored.read_logs("audit") == store.read_logs("audit")


def test_unrelated_or_newer_database_rejected_without_modification(tmp_path):
    path = tmp_path / "other.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="Unsupported"):
        SQLiteStore(path)
    assert path.read_bytes() == before


def test_empty_legacy_user_store_is_not_reseeded_by_migration(legacy):
    legacy.user_store_path.write_text("{}")
    migrate_legacy(legacy)
    store = SQLiteStore(legacy.db_path)
    assert store.users_initialized()
    assert not store.seed_users(DEFAULT_USER_RECORDS)
    assert store.load_users() == {}


def test_legacy_hash_upgrade_cannot_overwrite_newer_reset(tmp_path):
    store = SQLiteStore(tmp_path / "state.sqlite3")
    store.replace_users(DEFAULT_USER_RECORDS)
    email = "maya.marketing@northstar.local"
    expected = store.load_users()[email]["password_hash"]
    with store.edit_users() as users:
        users[email]["password_hash"] = "replacement-hash"
        users[email]["auth_version"] += 1
    assert not store.upgrade_password_hash(email, expected, "stale-upgrade")
    assert store.load_users()[email]["password_hash"] == "replacement-hash"
