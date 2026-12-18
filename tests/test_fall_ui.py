from streamlit.testing.v1 import AppTest
import pytest
from app.rbac import DEMO_USERS
from app.storage import SQLiteStore


def app_for(user, monkeypatch, view="Chat"):
    # UI tests use a known chunk count and avoid loading embeddings.
    monkeypatch.setattr("app.rag.RagService.collection_count", lambda self: 38)
    app = AppTest.from_file("streamlit_app.py", default_timeout=20)
    app.session_state["user_email"] = user.email
    app.session_state["auth_version"] = user.auth_version
    app.session_state["workspace_view"] = view
    return app.run()


def test_login_no_hints_when_demo_disabled(isolated_runtime, monkeypatch):
    monkeypatch.setattr(
        "app.main.get_settings", lambda: isolated_runtime.model_copy(update={"demo_mode": False})
    )
    app = AppTest.from_file("streamlit_app.py").run()
    assert not app.exception
    assert not app.expander


def test_employee_has_no_admin_or_monitoring(monkeypatch):
    app = app_for(DEMO_USERS["maya.marketing@northstar.local"], monkeypatch)
    assert not app.exception
    assert [tab.label for tab in app.tabs] == ["Chat", "Documents"]
    assert "Marketing" in " ".join(m.value for m in app.markdown)


def test_executive_has_monitoring_but_no_admin(monkeypatch):
    app = app_for(DEMO_USERS["nisha.ceo@northstar.local"], monkeypatch, "Monitoring")
    assert not app.exception
    assert [tab.label for tab in app.tabs] == ["Chat", "Documents", "Monitoring"]
    assert not any("Export Logs" == s.value for s in app.subheader)
    assert not app.chat_input


def test_admin_has_reset_and_exports(monkeypatch):
    app = app_for(DEMO_USERS["arjun.admin@northstar.local"], monkeypatch, "Admin")
    assert not app.exception
    assert [tab.label for tab in app.tabs] == ["Chat", "Documents", "Monitoring", "Admin"]
    assert any(e.label == "Reset user password" for e in app.expander)
    assert app.get("file_uploader")[0].proto.max_upload_size_mb == 10
    app.session_state["workspace_view"] = "Monitoring"
    app.run()
    assert any(s.value == "Export Logs" for s in app.subheader)


def test_feedback_survives_rerun(isolated_runtime, monkeypatch):
    app = app_for(DEMO_USERS["maya.marketing@northstar.local"], monkeypatch)
    app.session_state["messages"] = [
        {
            "role": "assistant",
            "content": "Synthetic test answer",
            "question": "test question",
            "sources": [],
            "mode": "extractive",
        }
    ]
    app.run()
    app.get("feedback")[0].set_value(1).run()
    assert not app.exception
    store = SQLiteStore(isolated_runtime.db_path)
    assert store.read_logs("feedback")[0]["rating"] == "helpful"
    assert app.get("feedback")[0].disabled
    before = store.read_logs("feedback")
    app.run()
    assert store.read_logs("feedback") == before


def test_new_chat_preserves_login_and_logs(isolated_runtime, monkeypatch):
    app = app_for(DEMO_USERS["maya.marketing@northstar.local"], monkeypatch)
    app.session_state["messages"] = [{"role": "user", "content": "old message"}]
    store = SQLiteStore(isolated_runtime.db_path)
    store.append_log("audit", {"timestamp": "2026-12-09", "question": "existing audit"})
    before = store.read_logs("audit")
    app.run().button(key="new_chat").click().run()
    assert not app.exception
    assert app.session_state["messages"] == []
    assert app.session_state["user_email"] == "maya.marketing@northstar.local"
    assert store.read_logs("audit") == before


def test_new_chat_returns_from_documents_to_chat(monkeypatch):
    app = app_for(DEMO_USERS["maya.marketing@northstar.local"], monkeypatch, "Documents")
    app.button(key="new_chat").click().run()
    assert not app.exception
    assert app.session_state["workspace_view"] == "Chat"
    assert len(app.chat_input) == 1


def test_document_library_is_authorized_searchable_and_has_no_composer(monkeypatch):
    app = app_for(DEMO_USERS["maya.marketing@northstar.local"], monkeypatch, "Documents")
    assert not app.exception and not app.chat_input
    titles = " ".join(m.value for m in app.markdown)
    assert "Employee Handbook" in titles
    assert "Vendor Payment Guide" not in titles and "Q4 Financial Report" not in titles
    assert app.selectbox(key="document_department").options == [
        "All departments",
        "company",
        "marketing",
    ]
    app.text_input(key="document_query").input("employee-handbook").run()
    titles = " ".join(m.value for m in app.markdown)
    assert "Employee Handbook" in titles and "Marketing Campaign Expenses" not in titles
    app.text_input(key="document_query").input("no-such-file").run()
    assert any(item.value == "No matching documents." for item in app.info)


def test_employee_cannot_restore_admin_view_from_stale_ui_state(monkeypatch):
    app = app_for(DEMO_USERS["maya.marketing@northstar.local"], monkeypatch, "Admin")
    assert not app.exception
    assert app.session_state["workspace_view"] == "Chat"
    assert not any(e.label == "Reset user password" for e in app.expander)


def test_citation_header_is_visible_and_employee_has_no_retrieval_diagnostics(monkeypatch):
    from dataclasses import asdict
    from pathlib import Path
    from app.rag import RetrievedSource

    app = app_for(DEMO_USERS["maya.marketing@northstar.local"], monkeypatch)
    path = next(Path("data/sample_docs").rglob("employee-handbook.pdf"))
    source = RetrievedSource(
        "Allowance is USD 600 per year.",
        str(path),
        "company",
        "internal",
        "Employee Handbook",
        distance=0.2,
        page=2,
    )
    app.session_state["messages"] = [
        {
            "role": "assistant",
            "content": "USD 600 per year (Employee Handbook, page 2).\n\nSources: Employee Handbook (page 2)",
            "sources": [asdict(source)],
            "mode": "live_llm",
        }
    ]
    app.run()
    assert not app.exception
    assert any(e.label == "Source: Employee Handbook | Page 2" for e in app.expander)
    assert any(m.value == "USD 600 per year." for m in app.markdown)
    assert not any("Retrieval distance" in c.value for c in app.caption)


@pytest.mark.parametrize("admin_password,success", [("wrong", False), ("Demo-admin-2026!", True)])
def test_reset_form_requires_reauthentication_and_preserves_profile(
    isolated_runtime, monkeypatch, admin_password, success
):
    from app.auth import authenticate
    from app.rbac import load_user_records

    app = app_for(DEMO_USERS["arjun.admin@northstar.local"], monkeypatch, "Admin")
    email = "maya.marketing@northstar.local"
    before = load_user_records(isolated_runtime.db_path)[email].copy()
    app.selectbox(key="reset_email").select(email)
    fields = {
        "Your current administrator password": admin_password,
        "Replacement password (12-128 characters)": "Synthetic-reset-only-2026!",
        "Confirm replacement password": "Synthetic-reset-only-2026!",
    }
    for widget in app.text_input:
        if widget.label in fields:
            widget.input(fields[widget.label])
    next(button for button in app.button if button.label == "Reset password").click().run()
    assert not app.exception
    after = load_user_records(isolated_runtime.db_path)[email]
    for field in ["role", "departments", "display_name", "title", "active"]:
        assert before[field] == after[field]
    if success:
        assert authenticate(email, "Synthetic-reset-only-2026!")
        assert not authenticate(email, "Demo-marketing-2026!")
    else:
        assert after == before
        assert any("verification failed" in item.value for item in app.error)
