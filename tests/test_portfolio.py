import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from app.api import create_app
from app.comparison import compare_reports
from app.dashboard import daily_summary
from app.demo import DEMO_PASSWORDS
from app.evidence import validate_answer
from app.history import ChatHistory, ConversationNotFound
from app.llm import LlmAnswer
from app.local_intents import offline_intent
from app.planner import needs_semantic_plan
from app.presentation import starters
from app.rag import RagResponse, RagService, RetrievalResult, RetrievedSource, build_llm_context
from app.rbac import DEMO_USERS
from app.telemetry import quality_summary

MAYA = DEMO_USERS["maya.marketing@northstar.local"]
PRIYA = DEMO_USERS["priya.finance@northstar.local"]
CEO = DEMO_USERS["nisha.ceo@northstar.local"]
REPORT = "Compare Q2 and Q3 2026 revenue and margin"


@pytest.mark.parametrize(
    "claim",
    ["The limit is 7 days.", "The limit is five days.", "The fee is 3%.", "The budget is USD 3M."],
)
def test_number_must_be_present_in_its_own_quote(claim):
    quote = "The limit is three days."
    refs = [dict(source_id="E1", quote=quote)]
    result = dict(status="answer", claims=[dict(text=claim, references=refs)], follow_up="")
    with pytest.raises(ValueError, match="value"):
        validate_answer(json.dumps(result), [dict(source_id="E1", title="Limit", text=quote)])


def test_numeric_equivalence_and_claim_isolation():
    quotes = ["The cap is USD 19.1M.", "The margin is 21%."]
    sources = [dict(source_id=f"E{i}", title="Report", text=t) for i, t in enumerate(quotes, 1)]
    claims = [
        dict(text=t, references=[dict(source_id=s["source_id"], quote=s["text"])])
        for t, s in zip(["USD 19.1 million", "21 percent"], sources)
    ]
    data = dict(status="answer", claims=claims, follow_up="")
    assert validate_answer(json.dumps(data), sources)[2] == "answer"
    claims[0]["text"] = "21 percent"
    with pytest.raises(ValueError):
        validate_answer(json.dumps(data), sources)


def test_local_retrieval_prompt_has_no_private_path():
    s = RetrievedSource(
        "Employee policy", "/private/work/contract.md", "company", "internal", "Policy"
    )
    assert "/private" not in build_llm_context("policy", [s])
    assert not needs_semantic_plan("employee policy", [s])
    assert needs_semantic_plan("Who can send customer records?", [replace(s, text="Ad spend")])


@pytest.mark.parametrize(
    "question",
    [
        "How much do we spend per qualified lead?",
        "Compare PTO and vacation days",
        "Can I work from my apartment 6 days?",
        "Who does the customer report to?",
        "What is the laptop price?",
        "How long do we keep database copies in version 3?",
    ],
)
def test_unrelated_topics_and_constraints_do_not_trigger_local_aliases(question):
    assert not offline_intent(question, MAYA)


def report_sources():
    return [
        RetrievedSource(
            f"Q{i} 2026 revenue of USD {v}M and operating margin of {p}%.",
            f"file-{i}",
            "finance",
            "confidential",
            f"Q{i} 2026 Financial Report",
        )
        for i, v, p in [(2, "19.1", 21), (3, "20.2", 23)]
    ]


@pytest.mark.parametrize(
    "case", ["missing", "duplicate", "wrong_period", "unit", "wrong_department"]
)
def test_incomplete_or_conflicting_data_never_produces_deltas(case):
    sources = report_sources()
    if case == "missing":
        sources.pop()
    elif case == "duplicate":
        sources.append(replace(sources[0], source="other"))
    elif case == "wrong_period":
        sources[0] = replace(sources[0], text=sources[1].text)
    elif case == "wrong_department":
        sources[0] = replace(sources[0], department="marketing")
    else:
        sources[0] = replace(sources[0], text=sources[0].text.replace("M ", "K "))
    assert compare_reports(REPORT, PRIYA, lambda *a, **kw: RetrievalResult(sources, 0)) is None


def test_comparison_never_probes_inaccessible_reports():
    assert compare_reports(REPORT, MAYA, lambda *a, **kw: pytest.fail("no access")) is None


def test_comparison_retains_precision_and_direction():
    usage, sources = compare_reports(
        REPORT, PRIYA, lambda *a, **kw: RetrievalResult(report_sources(), 0)
    )
    assert "+1.1M" in usage.answer and "+2 percentage points" in usage.answer
    assert [s.evidence_id for s in sources] == ["E1", "E2"]
    assert all(item["quote"] in s.text for item, s in zip(usage.evidence, sources))
    assert usage.prompt_tokens == usage.completion_tokens == 0


def test_document_copy_selects_exact_title_and_file_type(isolated_runtime):
    service = RagService(isolated_runtime)
    response = service.ask("Could I get the employee handbook PDF?", MAYA)
    assert [s.title for s in response.sources] == ["Employee Handbook"]
    assert not service.ask("Please get the Q1 2026 financial report file", PRIYA).sources
    assert not service.ask("Get the customer export version 3 file", MAYA).sources


def save_chat(settings):
    history = ChatHistory(settings)
    path = settings.upload_dir / "company/internal/guide.md"
    path.parent.mkdir(parents=True)
    path.write_text("# Guide\nSynthetic instructions.")
    source = RetrievedSource(
        "synthetic internal text", str(path), "company", "internal", "Guide", page=2
    )
    usage = LlmAnswer("Correct passage", 0, 0, 0, "extractive")
    data = {"response_type": "answer", "planning": {"action": "local_search"}}
    reply = RagResponse("Correct passage", [source], None, usage, dialogue=data)
    identifier, _ = history.save_turn(MAYA, "Ask person@example.org about options", reply)
    return history, identifier, path


def test_search_export_and_revocation(isolated_runtime):
    history, identifier, path = save_chat(isolated_runtime)
    assert history.list(MAYA, "PASSAGE")[0]["id"] == identifier
    assert not history.list(MAYA, "%") and not history.list(CEO, "passage")
    with pytest.raises(ConversationNotFound):
        history.transcript(identifier, CEO)
    content = history.transcript(identifier, MAYA)
    assert "Guide, page 2" in content and "Correct passage" in content
    assert all(
        s not in content for s in ["person@example.org", str(path), "synthetic internal text"]
    )
    path.write_text("# Guide\nChanged")
    assert not history.list(MAYA, "passage")
    with pytest.raises(ConversationNotFound):
        history.transcript(identifier, MAYA)


def test_quality_totals_do_not_duplicate_requests_or_return_text(isolated_runtime):
    history, identifier, _ = save_chat(isolated_runtime)
    stamp = "2026-12-18T19:00:00Z"
    for mode in ["planner_live", "planner_rejected", "planner_unavailable", "live_llm"]:
        history.store.append_log(
            "usage",
            dict(
                timestamp=stamp,
                mode=mode,
                prompt_tokens=10,
                completion_tokens=2,
                total_cost_usd=0.001,
            ),
        )
    with pytest.raises(PermissionError):
        quality_summary(isolated_runtime, MAYA)
    stats = quality_summary(isolated_runtime, CEO)
    assert stats["saved_turns"] == stats["local_plans"] == 1
    assert stats["planner_calls"] == 3 and stats["planner_tokens"] == 36
    assert stats["rejected_plans"] == stats["planner_errors"] == 1
    assert all(type(v) is int for v in stats.values())
    trend = daily_summary(history.store.read_logs("usage"), [{"timestamp": stamp}], [])
    assert trend.iloc[0]["requests"] == 1 and trend.iloc[0]["tokens"] == 48
    assert trend.iloc[0]["estimated_cost_usd"] == pytest.approx(0.004)
    history.delete(identifier, MAYA)
    assert not quality_summary(isolated_runtime, CEO)["saved_turns"]


def test_search_and_transcript_api_permissions(isolated_runtime):
    history, identifier, _ = save_chat(isolated_runtime)
    with TestClient(create_app(isolated_runtime)) as client:
        for who in [MAYA, CEO]:
            session = client.post(
                "/auth/login", json={"email": who.email, "password": DEMO_PASSWORDS[who.email]}
            ).json()
            headers = {"Authorization": "Bearer " + session["access_token"]}
            results = client.get("/conversations?q=PASSAGE", headers=headers)
            assert bool(results.json()) == (who == MAYA)
            response = client.get(f"/conversations/{identifier}/transcript", headers=headers)
            assert response.status_code == (200 if who == MAYA else 404)
            assert "no-store" in response.headers["cache-control"]
            assert response.headers["x-content-type-options"] == "nosniff"
            assert client.get("/monitoring/quality", headers=headers).status_code == (
                403 if who == MAYA else 200
            )


def test_streamlit_starters_delete_confirmation_and_clear(isolated_runtime, monkeypatch):
    monkeypatch.setattr(RagService, "collection_count", lambda self: 62)
    app = AppTest.from_file("streamlit_app.py", default_timeout=20)
    app.session_state["user_email"] = MAYA.email
    app.session_state["auth_version"] = 0
    app.run()
    assert app.button(key="starter_0").label == starters(MAYA)[0]
    app.button(key="starter_2").click().run()
    assert not app.exception and app.session_state["messages"][-1]["listing"]
    assert ChatHistory(isolated_runtime).list(MAYA)
    app.text_input(key="chat_filter").input("handbook").run()
    app.button(key="confirm_delete").click().run()
    assert not app.exception and not ChatHistory(isolated_runtime).list(MAYA)


def test_streamlit_options_continue_the_same_chat(isolated_runtime, monkeypatch):
    monkeypatch.setattr(RagService, "collection_count", lambda self: 62)
    monkeypatch.setattr(RagService, "retrieve", lambda *a, **kw: RetrievalResult([], 0))
    app = AppTest.from_file("streamlit_app.py", default_timeout=20)
    app.session_state["user_email"] = MAYA.email
    app.session_state["auth_version"] = 0
    app.run().chat_input[0].set_value("marketing budget").run()
    key = app.session_state["conversation_id"]
    app.button(key="option_1_1").click().run()
    assert not app.exception
    assert ChatHistory(isolated_runtime).load(key, MAYA)["messages"][-2]["content"] == "second"
