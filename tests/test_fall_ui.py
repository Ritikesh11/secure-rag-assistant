from streamlit.testing.v1 import AppTest
from app.rbac import DEMO_USERS


def app_for(user, monkeypatch):
    # UI tests use a known chunk count and avoid loading embeddings.
    monkeypatch.setattr("app.rag.RagService.collection_count", lambda self: 38)
    app = AppTest.from_file("streamlit_app.py", default_timeout=20)
    app.session_state["user_email"] = user.email
    app.session_state["auth_version"] = user.auth_version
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
    assert not app.tabs
    assert "Marketing" in " ".join(m.value for m in app.markdown)


def test_executive_has_monitoring_but_no_admin(monkeypatch):
    app = app_for(DEMO_USERS["nisha.ceo@northstar.local"], monkeypatch)
    assert not app.exception
    assert [tab.label for tab in app.tabs] == ["Chat", "Monitoring"]
    assert not any("Export Logs" == s.value for s in app.subheader)


def test_admin_has_reset_and_exports(monkeypatch):
    app = app_for(DEMO_USERS["arjun.admin@northstar.local"], monkeypatch)
    assert not app.exception
    assert [tab.label for tab in app.tabs] == ["Chat", "Monitoring", "Admin"]
    assert any(e.label == "Reset user password" for e in app.expander)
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
    app.button(key="helpful_history_0").click().run()
    assert not app.exception
    assert "helpful" in isolated_runtime.feedback_log_path.read_text()
    assert app.button(key="helpful_history_0").disabled
