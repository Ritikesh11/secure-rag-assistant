from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from app.admin import reset_password, upsert_user
from app.auth import authenticate
from app.history import ChatHistory, ConversationNotFound
from app.rag import RagResponse, RetrievedSource
from app.rbac import DEMO_USERS
from app.storage import SQLiteStore

MAYA = DEMO_USERS["maya.marketing@northstar.local"]
PRIYA = DEMO_USERS["priya.finance@northstar.local"]
ADMIN = DEMO_USERS["arjun.admin@northstar.local"]


def answer(sources=None):
    return RagResponse("Synthetic answer.", sources or [], None, None, request_id="test-request")


def test_saved_chats_survive_reopen_are_owner_only_and_delete_cascades(isolated_runtime):
    history = ChatHistory(isolated_runtime)
    identifier, _ = history.save_turn(MAYA, "What is the remote work policy?", answer())
    reopened = ChatHistory(isolated_runtime)
    assert reopened.list(MAYA)[0]["id"] == identifier
    assert reopened.load(identifier, MAYA)["messages"][1]["content"] == "Synthetic answer."
    assert reopened.list(PRIYA) == [] and reopened.list(ADMIN) == []
    for actor in [PRIYA, ADMIN]:
        with pytest.raises(ConversationNotFound):
            reopened.load(identifier, actor)
        with pytest.raises(ConversationNotFound):
            reopened.delete(identifier, actor)
    reopened.delete(identifier, MAYA)
    assert reopened.list(MAYA) == []
    with history.store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM conversation_turns").fetchone()[0] == 0


def test_pii_is_redacted_in_saved_question_and_answer(isolated_runtime):
    history = ChatHistory(isolated_runtime)
    result = replace(answer(), answer="Contact person@example.org")
    identifier, _ = history.save_turn(MAYA, "Contact person@example.org", result)
    saved = history.load(identifier, MAYA)
    assert "person@example.org" not in str(saved)


def test_profile_permission_changes_hide_old_chat_titles_and_answers(isolated_runtime):
    history = ChatHistory(isolated_runtime)
    identifier, _ = history.save_turn(MAYA, "Marketing confidential question", answer())
    upsert_user(isolated_runtime.db_path, MAYA.email, "Maya", "Finance", "employee", ["finance"], True, actor=ADMIN)
    current = authenticate(MAYA.email, "Demo-marketing-2026!", isolated_runtime)
    assert history.list(current) == []
    with pytest.raises(ConversationNotFound):
        history.load(identifier, current)
    with pytest.raises(PermissionError):
        history.load(identifier, MAYA)


def test_password_reset_preserves_history_for_new_valid_session(isolated_runtime):
    history = ChatHistory(isolated_runtime)
    identifier, _ = history.save_turn(MAYA, "Remote work policy", answer())
    reset_password(isolated_runtime.db_path, MAYA.email, "New-valid-password!", actor=ADMIN)
    current = authenticate(MAYA.email, "New-valid-password!", isolated_runtime)
    assert history.load(identifier, current)["messages"]


@pytest.mark.parametrize("change", ["update", "delete", "classification"])
def test_changed_or_removed_documents_hide_stale_answers(isolated_runtime, change):
    path = isolated_runtime.upload_dir / "finance/confidential/vendor-policy.md"
    path.parent.mkdir(parents=True)
    path.write_text("# Vendor Policy\nFinance approval is required.")
    source = RetrievedSource("Finance approval is required.", str(path), "finance", "confidential", "Vendor Policy")
    history = ChatHistory(isolated_runtime)
    identifier, _ = history.save_turn(PRIYA, "Vendor approval?", answer([source]))
    assert history.load(identifier, PRIYA)["messages"][1]["sources"][0]["title"] == "Vendor Policy"
    if change == "update":
        path.write_text("Updated approval policy.")
    elif change == "delete":
        path.unlink()
    else:
        destination = path.parent.parent.parent / "hr/restricted/vendor-policy.md"
        destination.parent.mkdir(parents=True)
        path.rename(destination)
    assert history.list(PRIYA) == []
    with pytest.raises(ConversationNotFound):
        history.load(identifier, PRIYA)


def test_fake_role_and_external_sources_cannot_be_saved(isolated_runtime):
    history = ChatHistory(isolated_runtime)
    with pytest.raises(PermissionError):
        history.save_turn(replace(MAYA, role="admin"), "Policy?", answer())
    source = RetrievedSource("private", "/etc/passwd", "company", "internal", "Unsafe")
    with pytest.raises(ConversationNotFound):
        history.save_turn(MAYA, "Policy?", answer([source]))
    assert history.list(MAYA) == []


def test_source_changed_after_generation_is_not_saved_with_new_hash(isolated_runtime):
    path = isolated_runtime.upload_dir / "company/internal/policy.md"
    path.parent.mkdir(parents=True)
    path.write_text("Changed policy")
    source = RetrievedSource("Old policy", str(path), "company", "internal", "Policy", content_hash="old-hash")
    history = ChatHistory(isolated_runtime)
    with pytest.raises(ConversationNotFound):
        history.save_turn(MAYA, "Policy?", answer([source]))
    assert history.list(MAYA) == []


def test_concurrent_feedback_is_recorded_once(isolated_runtime):
    history = ChatHistory(isolated_runtime)
    identifier, turn = history.save_turn(MAYA, "Remote policy?", answer())
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: history.feedback(identifier, turn, MAYA, "helpful"), range(4)))
    assert sum(results) == 1
    assert len(history.store.read_logs("feedback")) == 1
    assert history.load(identifier, MAYA)["messages"][1]["rated"]


def test_concurrent_turns_are_not_lost(isolated_runtime):
    history = ChatHistory(isolated_runtime)
    identifier, _ = history.save_turn(MAYA, "First policy question", answer())
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda i: history.save_turn(MAYA, f"Policy question {i}", answer(), identifier=identifier), range(8)))
    assert len({turn for _, turn in results}) == 8
    assert len(history.load(identifier, MAYA)["messages"]) == 18


def test_streamlit_can_open_saved_chat_and_start_new_without_deleting_it(isolated_runtime, monkeypatch):
    monkeypatch.setattr("app.rag.RagService.collection_count", lambda self: 38)
    history = ChatHistory(isolated_runtime)
    identifier, _ = history.save_turn(MAYA, "Saved policy question", answer())
    app = AppTest.from_file("streamlit_app.py", default_timeout=20)
    app.session_state["user_email"] = MAYA.email
    app.session_state["auth_version"] = 0
    app.run()
    selector = next(s for s in app.selectbox if s.label == "Saved chats")
    selector.select(identifier).run()
    assert not app.exception
    assert app.session_state["conversation_id"] == identifier
    assert any(m.value == "Synthetic answer." for m in app.markdown)
    app.button(key="new_chat").click().run()
    assert not app.exception and app.session_state["messages"] == []
    assert history.load(identifier, MAYA)["messages"]


def test_streamlit_persists_new_turn_and_feedback(isolated_runtime, monkeypatch):
    monkeypatch.setattr("app.rag.RagService.collection_count", lambda self: 38)
    monkeypatch.setattr("app.rag.RagService.ask", lambda *args, **kwargs: answer())
    app = AppTest.from_file("streamlit_app.py", default_timeout=20)
    app.session_state["user_email"] = MAYA.email
    app.session_state["auth_version"] = 0
    app.run().chat_input[0].set_value("What is the remote work policy?").run()
    assert not app.exception
    identifier = app.session_state["conversation_id"]
    app.get("feedback")[0].set_value(1).run()
    assert not app.exception
    assert ChatHistory(isolated_runtime).load(identifier, MAYA)["messages"][1]["rated"]
    assert len(SQLiteStore(isolated_runtime.db_path).read_logs("feedback")) == 1
