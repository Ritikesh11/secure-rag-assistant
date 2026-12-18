import csv
import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from app.admin import deactivate_user, reset_password, upsert_user
from app.audit import FeedbackEvent, append_feedback_event, append_audit_event, make_audit_event
from app.auth import authenticate, hash_password, verify_password
from app.bootstrap import initialize_users
from app.dashboard import export_log_csv, read_log_rows, daily_summary
from app.health import collect_health_checks
from app.monitoring import UsageEvent, append_usage_event
from app.rbac import DEFAULT_USER_RECORDS, DEMO_USERS, records_to_profiles
from app.storage import SQLiteStore, SCHEMA_VERSION

ADMIN = DEMO_USERS["arjun.admin@northstar.local"]
MAYA = DEMO_USERS["maya.marketing@northstar.local"]


def test_account_create_edit_disable_survives_reopen(isolated_runtime):
    path = isolated_runtime.db_path
    email = "new.marketing@example.org"
    upsert_user(
        path,
        email,
        "New Employee",
        "Analyst",
        "employee",
        ["marketing"],
        True,
        "Private-demo-pass-2026!",
        actor=ADMIN,
    )
    assert authenticate(email, "Private-demo-pass-2026!").departments == ("marketing",)
    before = SQLiteStore(path).load_users()[email]
    upsert_user(
        path,
        email,
        "New Employee",
        "Manager",
        "employee",
        ["finance", "marketing"],
        True,
        actor=ADMIN,
    )
    after = SQLiteStore(path).load_users()[email]
    assert after["password_hash"] == before["password_hash"]
    assert after["departments"] == ["finance", "marketing"] and after["auth_version"] == 1
    deactivate_user(path, email, actor=ADMIN)
    assert not authenticate(email, "Private-demo-pass-2026!")
    assert SQLiteStore(path).load_users()[email]["auth_version"] == 2
    assert not isolated_runtime.user_store_path.exists()


def test_password_reset_and_profile_edit_do_not_lose_each_other(isolated_runtime):
    def edit():
        upsert_user(
            isolated_runtime.db_path,
            MAYA.email,
            "Maya Patel",
            "Updated role title",
            "employee",
            ["marketing"],
            True,
            actor=ADMIN,
        )

    def reset():
        reset_password(isolated_runtime.db_path, MAYA.email, "Replacement-pass-2026!", actor=ADMIN)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(edit), pool.submit(reset)]
        for future in futures:
            future.result()
    record = SQLiteStore(isolated_runtime.db_path).load_users()[MAYA.email]
    assert record["title"] == "Updated role title" and record["auth_version"] == 2
    assert verify_password("Replacement-pass-2026!", record["password_hash"])
    assert not verify_password("Demo-marketing-2026!", record["password_hash"])


def test_concurrent_admin_deactivations_keep_one_active_admin(isolated_runtime):
    store = SQLiteStore(isolated_runtime.db_path)
    other = "second.admin@example.org"
    with store.edit_users() as users:
        users[other] = {**users[ADMIN.email], "email": other}
    actors = records_to_profiles(store.load_users())

    def deactivate(email):
        try:
            deactivate_user(store.path, email, actor=actors[email])
        except ValueError as error:
            assert "at least one" in str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(deactivate, [ADMIN.email, other]))
    assert (
        sum(
            record["active"] and record["role"] == "admin" for record in store.load_users().values()
        )
        == 1
    )


def test_stale_or_forged_admin_profile_cannot_mutate(isolated_runtime):
    store = SQLiteStore(isolated_runtime.db_path)
    with store.edit_users() as users:
        users[ADMIN.email]["auth_version"] += 1
    with pytest.raises(PermissionError, match="expired"):
        reset_password(store.path, MAYA.email, "Replacement-pass-2026!", actor=ADMIN)
    with pytest.raises(PermissionError):
        reset_password(
            store.path, MAYA.email, "Replacement-pass-2026!", actor=replace(MAYA, role="admin")
        )


def test_sql_logging_redaction_exports_and_daily_views(isolated_runtime):
    path = isolated_runtime.db_path
    append_usage_event(
        path, UsageEvent(MAYA.email, "test-model", 12, 8, 0.25, "Contact jane@example.org")
    )
    append_audit_event(path, make_audit_event(MAYA, "Contact jane@example.org", "answered", 1))
    append_feedback_event(
        path,
        FeedbackEvent(MAYA.email, "Contact jane@example.org", "Email jane@example.org", "helpful"),
    )
    store = SQLiteStore(path)
    for kind in ["usage", "audit", "feedback"]:
        rows = read_log_rows(path, kind, limit=None)
        assert len(rows) == 1 and "jane@example.org" not in json.dumps(rows)
        with pytest.raises(PermissionError):
            export_log_csv(path, DEMO_USERS["nisha.ceo@northstar.local"], kind=kind)
        output = list(csv.DictReader(io.StringIO(export_log_csv(path, ADMIN, kind=kind).decode())))
        assert output == rows
    assert not isolated_runtime.usage_log_path.exists()
    assert not isolated_runtime.audit_log_path.exists()
    assert not isolated_runtime.feedback_log_path.exists()
    summary = daily_summary(
        store.read_logs("usage"), store.read_logs("audit"), store.read_logs("feedback")
    )
    assert summary["requests"].sum() == 1 and summary["tokens"].sum() == 20
    assert summary["helpful"].sum() == 1


def test_sql_exports_keep_extra_columns_and_neutralize_formulas(isolated_runtime):
    store = SQLiteStore(isolated_runtime.db_path)
    store.append_log("audit", {"timestamp": "2026-12-09", "question": " =FORMULA"})
    store.append_log("audit", {"timestamp": "2026-12-09", "question": "normal", "extra": "@IMPORT"})
    rows = list(
        csv.DictReader(io.StringIO(export_log_csv(store.path, ADMIN, kind="audit").decode()))
    )
    assert rows[0]["question"] == "' =FORMULA" and rows[0]["extra"] == ""
    assert rows[1]["extra"] == "'@IMPORT"
    assert store.read_logs("audit")[0]["question"] == " =FORMULA"


def test_bootstrap_migrates_without_reseeding_and_preserves_sources(isolated_runtime):
    settings = isolated_runtime.model_copy(
        update={"database_path": isolated_runtime.db_path.with_name("imported.sqlite3")}
    )
    original = deepcopy(DEFAULT_USER_RECORDS)
    original[MAYA.email].update(auth_version=7, active=False, display_name="Preserved name")
    original[MAYA.email]["password_hash"] = hash_password("Existing-custom-password!")
    settings.user_store_path.write_text(json.dumps(original))
    before = settings.user_store_path.read_bytes()
    initialize_users(settings)
    first = SQLiteStore(settings.db_path).load_users()
    initialize_users(settings)
    assert SQLiteStore(settings.db_path).load_users() == first
    assert first[MAYA.email]["password_hash"] == original[MAYA.email]["password_hash"]
    assert first[MAYA.email]["auth_version"] == 7 and not first[MAYA.email]["active"]
    assert settings.user_store_path.read_bytes() == before


def test_empty_legacy_store_not_seeded_on_application_start(isolated_runtime):
    settings = isolated_runtime.model_copy(
        update={"database_path": isolated_runtime.db_path.with_name("empty.sqlite3")}
    )
    settings.user_store_path.write_text("{}")
    initialize_users(settings)
    assert SQLiteStore(settings.db_path).load_users() == {}


def test_health_checks_real_sqlite_state(isolated_runtime):
    checks = collect_health_checks(isolated_runtime, 38)
    assert next(check for check in checks if check.name == "SQLite storage").ok
    broken = isolated_runtime.db_path.with_name("corrupt.sqlite3")
    broken.write_bytes(b"not a database")
    settings = isolated_runtime.model_copy(update={"database_path": broken})
    assert not next(
        check for check in collect_health_checks(settings, 38) if check.name == "SQLite storage"
    ).ok


def test_database_rejects_newer_schema_without_modifying_it(isolated_runtime):
    with sqlite3.connect(isolated_runtime.db_path) as connection:
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    before = isolated_runtime.db_path.read_bytes()
    with pytest.raises(ValueError, match="Unsupported"):
        SQLiteStore(isolated_runtime.db_path)
    assert isolated_runtime.db_path.read_bytes() == before


def test_ui_expires_old_session_after_sql_password_reset(isolated_runtime, monkeypatch):
    monkeypatch.setattr("app.rag.RagService.collection_count", lambda self: 38)
    app = AppTest.from_file("streamlit_app.py", default_timeout=20)
    app.session_state["user_email"] = MAYA.email
    app.session_state["auth_version"] = 0
    app.run()
    assert len(app.chat_input) == 1
    reset_password(isolated_runtime.db_path, MAYA.email, "Replacement-pass-2026!", actor=ADMIN)
    app.run()
    assert not app.exception and not app.chat_input
    assert any(widget.label == "Password" for widget in app.text_input)


def test_bad_import_blocks_ui_instead_of_seeding_demo_accounts(isolated_runtime, monkeypatch):
    settings = isolated_runtime.model_copy(
        update={"database_path": isolated_runtime.db_path.with_name("bad-import.sqlite3")}
    )
    settings.user_store_path.write_text("not valid JSON")
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    app = AppTest.from_file("streamlit_app.py", default_timeout=20).run()
    assert not app.exception
    assert any("could not be initialized" in error.value for error in app.error)
    assert SQLiteStore(settings.db_path).load_users() == {}
