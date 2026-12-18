import hashlib
import io
import json
from dataclasses import replace

import pytest

from app.admin import reset_password, deactivate_user, save_uploaded_document, upload_and_index
from app.auth import hash_password, verify_password, authenticate, list_demo_credentials
from app.rbac import DEMO_USERS, can_access_document, load_user_records, build_chroma_filter
from app.storage import SQLiteStore

ADMIN = DEMO_USERS["arjun.admin@northstar.local"]
CEO = DEMO_USERS["nisha.ceo@northstar.local"]
MAYA = DEMO_USERS["maya.marketing@northstar.local"]


def test_hash_random_salt_and_verify():
    a, b = hash_password("Secure-test-password"), hash_password("Secure-test-password")
    assert a != b
    assert verify_password("Secure-test-password", a)
    assert not verify_password("wrong", a)
    assert not verify_password("anything", "pbkdf2_sha256$bad")


def test_legacy_login_migrates_and_scrubs_all_hints(isolated_runtime, monkeypatch):
    records = load_user_records(isolated_runtime.db_path)
    email = MAYA.email
    records[email]["password_hash"] = hashlib.sha256(b"old-password").hexdigest()
    records[email]["password_hint"] = "old-password"
    isolated_runtime.user_store_path.write_text(json.dumps(records))
    original = isolated_runtime.user_store_path.read_bytes()
    settings = isolated_runtime.model_copy(
        update={"database_path": isolated_runtime.db_path.with_name("migrated.sqlite3")}
    )
    from app.migrate import migrate_legacy

    migrate_legacy(settings)
    monkeypatch.setattr("app.auth.get_settings", lambda: settings)
    assert authenticate(email, "old-password")
    assert isolated_runtime.user_store_path.read_bytes() == original
    stored = json.dumps(load_user_records(settings.db_path))
    assert "password_hint" not in stored and "old-password" not in stored
    assert load_user_records(settings.db_path)[email]["password_hash"].startswith("pbkdf2_sha256$")


def test_demo_disabled_does_not_disclose_credentials(isolated_runtime, monkeypatch):
    monkeypatch.setattr(
        "app.auth.get_settings", lambda: replace_settings(isolated_runtime, demo_mode=False)
    )
    assert list_demo_credentials() == []


def replace_settings(settings, **kwargs):
    return settings.model_copy(update=kwargs)


@pytest.mark.parametrize("actor", [CEO, MAYA, replace(ADMIN, active=False)])
def test_nonadmins_cannot_mutate_users(isolated_runtime, actor):
    with pytest.raises(PermissionError):
        reset_password(isolated_runtime.db_path, MAYA.email, "New-long-password", actor=actor)
    with pytest.raises(PermissionError):
        deactivate_user(isolated_runtime.db_path, MAYA.email, actor=actor)


def test_reset_preserves_profile_invalidates_old_password(isolated_runtime):
    before = load_user_records(isolated_runtime.db_path)[MAYA.email]
    reset_password(isolated_runtime.db_path, MAYA.email, "A-new-long-password!", actor=ADMIN)
    after = load_user_records(isolated_runtime.db_path)[MAYA.email]
    for field in ["role", "departments", "display_name", "title", "active"]:
        assert after[field] == before[field]
    assert not authenticate(MAYA.email, "Demo-marketing-2026!")
    assert authenticate(MAYA.email, "A-new-long-password!").auth_version == 1
    assert "A-new-long-password!" not in json.dumps(
        SQLiteStore(isolated_runtime.db_path).load_users()
    )


def test_weak_reset_and_last_admin_rejected(isolated_runtime):
    with pytest.raises(ValueError):
        reset_password(isolated_runtime.db_path, MAYA.email, "short", actor=ADMIN)
    with pytest.raises(ValueError):
        deactivate_user(isolated_runtime.db_path, ADMIN.email, actor=ADMIN)


def test_employee_all_department_cannot_escalate():
    user = replace(MAYA, departments=("all",))
    assert not user.is_executive and not user.can_manage_users
    assert not can_access_document(user, {"department": "hr", "classification": "restricted"})
    assert not can_access_document(replace(ADMIN, active=False), {"department": "hr"})
    assert build_chroma_filter(replace(ADMIN, active=False)) == {
        "department": {"$eq": "__no_access__"}
    }


def upload(name="policy.md", text=b"# New policy\nAll synthetic."):
    stream = io.BytesIO(text)
    stream.name = name
    return stream


def test_upload_duplicates_collision_validation(isolated_runtime):
    root = isolated_runtime.upload_dir
    first = save_uploaded_document(root, upload(), "marketing", "confidential", actor=ADMIN)
    with pytest.raises(ValueError, match="already present"):
        save_uploaded_document(root, upload("different.md"), "finance", "restricted", actor=ADMIN)
    with pytest.raises(ValueError, match="filename already exists"):
        save_uploaded_document(
            root, upload(text=b"different text"), "marketing", "confidential", actor=ADMIN
        )
    assert first.read_bytes() == b"# New policy\nAll synthetic."
    for dept, content in [("../../escape", b"hello"), ("hr", b""), ("hr", b"\x00")]:
        with pytest.raises(ValueError):
            save_uploaded_document(root, upload(text=content), dept, "internal", actor=ADMIN)
    with pytest.raises(PermissionError):
        save_uploaded_document(root, upload(), "hr", "internal", actor=CEO)
    with pytest.raises(ValueError):
        save_uploaded_document(root, upload("bad.pdf", b"not a pdf"), "hr", "internal", actor=ADMIN)


def test_upload_index_failure_rolls_back(isolated_runtime, monkeypatch):
    class BrokenCollection:
        def delete(self, **kwargs):
            pass

    monkeypatch.setattr("app.ingest.get_collection", lambda *args: BrokenCollection())

    def fail(*args):
        raise RuntimeError("simulated embedding outage")

    monkeypatch.setattr("app.ingest.index_file", fail)
    with pytest.raises(RuntimeError, match="rolled back"):
        upload_and_index(isolated_runtime, upload(), "marketing", "confidential", actor=ADMIN)
    assert not list(isolated_runtime.upload_dir.rglob("*.md"))


def test_bootstrap_without_demo_never_seeds_public_accounts(isolated_runtime):
    from app.bootstrap import initialize_users

    target = isolated_runtime.user_store_path.parent / "empty.json"
    settings = isolated_runtime.model_copy(
        update={
            "user_store_path": target,
            "database_path": target.with_suffix(".sqlite3"),
            "demo_mode": False,
        }
    )
    initialize_users(settings)
    assert not target.exists()
    settings = settings.model_copy(
        update={
            "bootstrap_admin_email": "admin@example.org",
            "bootstrap_admin_password": "Private-initial-password!",
        }
    )
    initialize_users(settings)
    records = load_user_records(settings.db_path)
    assert list(records) == ["admin@example.org"]
    assert "Private-initial-password!" not in json.dumps(records)
