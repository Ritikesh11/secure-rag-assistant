from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from app.api import create_app
from app.demo import DEMO_PASSWORDS
from app.history import ChatHistory, ConversationNotFound
from app.llm import generate_answer
from app.quota import ChatRateLimited, reserve_generation
from app.rag import RagResponse, RagService
from app.rbac import DEMO_USERS
from app.reviews import ReviewQueue
from app.storage import SQLiteStore, SCHEMA_VERSION

MAYA = DEMO_USERS["maya.marketing@northstar.local"]
ADMIN = DEMO_USERS["arjun.admin@northstar.local"]
CEO = DEMO_USERS["nisha.ceo@northstar.local"]


def turn(settings):
    history = ChatHistory(settings)
    identifier, number = history.save_turn(
        MAYA,
        "Remote work?",
        RagResponse("Synthetic answer.", [], None, None, request_id="review-request"),
    )
    return history, identifier, number


def login(client, actor):
    result = client.post(
        "/auth/login", json={"email": actor.email, "password": DEMO_PASSWORDS[actor.email]}
    )
    assert result.status_code == 200
    return {"Authorization": "Bearer " + result.json()["access_token"]}


def test_daily_quota_is_atomic_and_resets_on_eastern_calendar_day(isolated_runtime):
    settings = isolated_runtime.model_copy(update={"live_generations_per_day": 3})
    instant = datetime(2026, 12, 19, 4, 59, tzinfo=UTC)
    with ThreadPoolExecutor(max_workers=8) as pool:
        granted = list(
            pool.map(lambda _: reserve_generation(settings, MAYA, now=instant), range(15))
        )
    assert sum(granted) == 3
    assert reserve_generation(settings, MAYA, now=instant + timedelta(minutes=2))


def test_global_quota_applies_across_users_without_partly_charging_rejection(isolated_runtime):
    settings = isolated_runtime.model_copy(update={"live_generations_global_per_day": 1})
    assert reserve_generation(settings, MAYA)
    assert not reserve_generation(settings, ADMIN)
    with SQLiteStore(settings.db_path).connection() as db:
        assert db.execute("SELECT SUM(count) FROM generation_quotas").fetchone()[0] == 2


def test_quota_fallback_is_explicit_and_never_constructs_api_client(isolated_runtime, monkeypatch):
    def unexpected(**kwargs):
        raise AssertionError("Groq must not be called after quota exhaustion")

    monkeypatch.setattr("app.llm.Groq", unexpected)
    settings = isolated_runtime.model_copy(
        update={
            "groq_api_key": "synthetic-test-key",
            "answer_mode": "auto",
            "live_generations_per_day": 0,
        }
    )
    response = generate_answer(
        "remote work", "Remote work requires manager approval.", MAYA, settings
    )
    assert response.mode == "quota_fallback" and response.error_code == "daily_quota"
    assert response.cost_usd == 0 and response.prompt_tokens == 0


def test_chat_rate_limit_is_shared_between_api_and_service(isolated_runtime):
    settings = isolated_runtime.model_copy(update={"chat_requests_per_minute": 1})
    with TestClient(create_app(settings)) as client:
        headers = login(client, MAYA)
        assert (
            client.post("/questions", headers=headers, json={"question": "hi"}).status_code == 200
        )
        with pytest.raises(ChatRateLimited):
            RagService(settings).ask("thanks", MAYA)
        result = client.post("/questions", headers=headers, json={"question": "thanks"})
        assert result.status_code == 429 and result.headers["retry-after"] == "60"


def test_streamlit_handles_shared_rate_limit_without_losing_chat(isolated_runtime, monkeypatch):
    settings = isolated_runtime.model_copy(update={"chat_requests_per_minute": 1})
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    monkeypatch.setattr("app.rag.RagService.collection_count", lambda self: 62)
    RagService(settings).ask("hi", MAYA)
    app = AppTest.from_file("streamlit_app.py", default_timeout=20)
    app.session_state["user_email"] = MAYA.email
    app.session_state["auth_version"] = 0
    app.run().chat_input[0].set_value("hi").run()
    assert not app.exception and app.warning
    assert app.session_state["messages"] == []


def test_negative_feedback_creates_one_review_and_preserves_feedback_logs(isolated_runtime):
    history, identifier, number = turn(isolated_runtime)
    assert history.feedback(
        identifier, number, MAYA, "needs_work", "Wrong policy. Contact person@example.org"
    )
    assert not history.feedback(identifier, number, MAYA, "needs_work")
    queue = ReviewQueue(isolated_runtime)
    reviews = queue.list(ADMIN)
    assert len(reviews) == 1 and reviews[0]["request_id"] == "review-request"
    assert "person@example.org" not in reviews[0]["reason"]
    assert len(SQLiteStore(isolated_runtime.db_path).read_logs("feedback")) == 1
    history.feedback_reason(identifier, number, MAYA, "Needs a current procedure.")
    assert queue.list(ADMIN)[0]["reason"] == "Needs a current procedure."
    candidate = queue.candidate(ADMIN, reviews[0]["id"])
    assert candidate["expected_answer"] is None and candidate["status"] == "needs_human_reference"


@pytest.mark.parametrize("actor", [MAYA, CEO, replace(ADMIN, auth_version=999)])
def test_review_queue_requires_current_admin(isolated_runtime, actor):
    with pytest.raises(PermissionError):
        ReviewQueue(isolated_runtime).list(actor)


def test_review_resolution_and_feedback_reason_authorization(isolated_runtime):
    history, identifier, number = turn(isolated_runtime)
    history.feedback(identifier, number, MAYA, "needs_work")
    queue = ReviewQueue(isolated_runtime)
    review = queue.list(ADMIN)[0]
    with pytest.raises(ValueError, match="resolution"):
        queue.update(ADMIN, review["id"], "resolved")
    queue.update(ADMIN, review["id"], "triaged", "Inspect retrieval.")
    queue.update(
        ADMIN, review["id"], "resolved", "Added a regression case and checked its reference."
    )
    assert queue.list(ADMIN, "resolved")[0]["status"] == "resolved"
    with pytest.raises(ConversationNotFound):
        history.feedback_reason(identifier, number, CEO, "Not my chat")


def test_schema5_upgrade_keeps_accounts_events_and_chats(isolated_runtime):
    _, identifier, _ = turn(isolated_runtime)
    store = SQLiteStore(isolated_runtime.db_path)
    store.append_log("audit", {"timestamp": "2026-12-18", "question": "preserved"})
    before_users, before_events = store.load_users(), store.read_logs("audit")
    with store.connection(write=True) as db:
        old_turns = [tuple(r) for r in db.execute("SELECT * FROM conversation_turns")]
        db.execute("DROP TABLE answer_reviews")
        db.execute("DROP TABLE generation_quotas")
        db.execute("PRAGMA user_version=5")
    upgraded = SQLiteStore(store.path)
    assert upgraded.load_users() == before_users and upgraded.read_logs("audit") == before_events
    with upgraded.connection() as db:
        assert old_turns == [tuple(r) for r in db.execute("SELECT * FROM conversation_turns")]
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert ChatHistory(isolated_runtime).load(identifier, MAYA)["messages"]


def test_review_api_permissions_owner_reason_and_admin_resolution(isolated_runtime):
    with TestClient(create_app(isolated_runtime)) as client:
        headers, admin = login(client, MAYA), login(client, ADMIN)
        question = client.post("/questions", headers=headers, json={"question": "hi"}).json()
        url = f"/conversations/{question['conversation_id']}/turns/{question['turn_id']}/feedback"
        assert (
            client.post(
                url, headers=headers, json={"rating": "needs_work", "reason": "Not useful"}
            ).status_code
            == 200
        )
        assert (
            client.put(
                url + "/reason",
                headers=headers,
                json={"reason": "Please provide a clearer greeting."},
            ).status_code
            == 204
        )
        assert client.get("/admin/reviews", headers=headers).status_code == 403
        review = client.get("/admin/reviews", headers=admin).json()[0]
        assert (
            client.patch(
                f"/admin/reviews/{review['id']}",
                headers=admin,
                json={"status": "resolved", "notes": "Checked greeting scope."},
            ).status_code
            == 204
        )
        candidate = client.get(f"/admin/reviews/{review['id']}/regression", headers=admin).json()
        assert candidate["expected_answer"] is None


def test_admin_review_ui_renders_and_saves_status(isolated_runtime, monkeypatch):
    history, identifier, number = turn(isolated_runtime)
    history.feedback(identifier, number, MAYA, "needs_work", "Unclear answer.")
    monkeypatch.setattr("app.rag.RagService.collection_count", lambda self: 62)
    app = AppTest.from_file("streamlit_app.py", default_timeout=20)
    app.session_state["user_email"] = ADMIN.email
    app.session_state["auth_version"] = 0
    app.session_state["workspace_view"] = "Admin"
    app.run()
    assert not app.exception
    next(s for s in app.selectbox if s.label == "Status").select("triaged")
    next(t for t in app.text_area if t.label == "Review notes").set_value(
        "Inspect the quoted source."
    )
    next(b for b in app.button if b.label == "Save review").click().run()
    assert not app.exception and ReviewQueue(isolated_runtime).list(ADMIN, "triaged")


def test_question_api_preserves_matching_evidence_ids_and_quotes(isolated_runtime, monkeypatch):
    from app.llm import LlmAnswer
    from app.rag import RetrievedSource

    path = isolated_runtime.sample_docs_dir / "company/internal/remote-work-policy.md"
    source = RetrievedSource(
        "Manager approval is required.",
        str(path.resolve()),
        "company",
        "internal",
        "Remote Work Policy",
        evidence_id="E1",
    )
    evidence = [
        {
            "source_id": "E1",
            "claim": "Approval is required.",
            "quote": source.text,
            "title": source.title,
            "page": None,
            "version": 0,
        }
    ]
    usage = LlmAnswer(
        "Approval is required. [E1]",
        10,
        10,
        0,
        evidence=evidence,
        evidence_status="source_validated",
    )
    service = RagService(isolated_runtime)
    monkeypatch.setattr(
        service,
        "ask",
        lambda *a, **kw: RagResponse(
            usage.answer, [source], None, usage, dialogue={"response_type": "answer"}
        ),
    )
    with TestClient(create_app(isolated_runtime, service)) as client:
        result = client.post(
            "/questions", headers=login(client, MAYA), json={"question": "Remote work approval?"}
        )
        assert result.status_code == 200
        payload = result.json()
        assert payload["sources"][0]["evidence_id"] == payload["evidence"][0]["source_id"] == "E1"
        assert payload["evidence"][0]["quote"] == source.text


def test_load_benchmark_controls_do_not_change_application_limits(isolated_runtime, monkeypatch):
    from scripts import load_test

    class CapturedSettings(Exception):
        pass

    def capture(settings):
        assert settings.api_requests_per_minute == settings.chat_requests_per_minute == 10000
        assert settings.db_path.is_relative_to(load_test.ROOT / ".local/load-test")
        assert settings.groq_api_key is None and settings.answer_mode == "extractive"
        assert settings.rerank_mode == "off" and settings.answer_format == "text"
        raise CapturedSettings()

    monkeypatch.setattr(load_test, "ingest", lambda *a, **k: None)
    monkeypatch.setattr(load_test, "create_app", capture)
    with pytest.raises(CapturedSettings):
        load_test.run(count=75, workers=2)
    assert isolated_runtime.chat_requests_per_minute == 60
