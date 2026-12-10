from types import SimpleNamespace
import pytest
from evals.run_regression import evaluate_case
from app.rag import RetrievedSource
from app.rbac import DEMO_USERS


@pytest.mark.parametrize("model", ["openai/gpt-oss-20b", "llama-3.3-70b-versatile"])
def test_judge_uses_json_not_tool_calls(monkeypatch, model):
    import groq
    import instructor
    import ragas.llms
    from evals.run_ragas import build_judge_llm

    captured = {}

    def wrap_client(client, **kwargs):
        captured.update(kwargs)
        return client

    monkeypatch.setattr(groq, "Groq", lambda **kwargs: SimpleNamespace(**kwargs))
    monkeypatch.setattr(instructor, "from_groq", wrap_client)
    monkeypatch.setattr(ragas.llms, "InstructorLLM", lambda **kwargs: SimpleNamespace(**kwargs))
    llm = build_judge_llm(SimpleNamespace(groq_api_key="test-only", groq_model=model))
    assert captured["mode"] == instructor.Mode.JSON
    assert llm.provider == "groq" and llm.max_retries == 2
    assert llm.client.max_retries == 2
    assert getattr(llm, "reasoning_effort", None) == (
        "low" if model.startswith("openai/gpt-oss-") else None
    )


def test_judge_references_include_source_time_qualifiers():
    import json
    from pathlib import Path
    from pypdf import PdfReader
    from scripts.build_eval_dataset import build_judge_subset

    root = Path(__file__).resolve().parents[1]
    cases = json.loads((root / "evals/cases.json").read_text())
    subset = {row["id"]: row for row in build_judge_subset(cases)}
    policy = (root / "data/sample_docs/hr/restricted/employee-payroll-policy.md").read_text()
    assert subset["case-02"]["expected_answer"] in policy
    handbook = next((root / "data/sample_docs").rglob("employee-handbook.pdf"))
    assert subset["case-31"]["expected_answer"] in PdfReader(handbook).pages[1].extract_text()
    assert cases[1]["expected_answer"].endswith("five business days.")
    assert cases[30]["expected_answer"] == "USD 600"


def test_eval_dataset_generator_is_repeatable(tmp_path, monkeypatch):
    import shutil
    from pathlib import Path
    from scripts import build_eval_dataset

    root = Path(__file__).resolve().parents[1]
    destination = tmp_path / "evals"
    destination.mkdir()
    shutil.copyfile(root / "evals/eval_dataset.csv", destination / "eval_dataset.csv")
    monkeypatch.setattr(build_eval_dataset, "ROOT", tmp_path)
    build_eval_dataset.main()
    first = {p.name: p.read_bytes() for p in destination.iterdir()}
    build_eval_dataset.main()
    assert first == {p.name: p.read_bytes() for p in destination.iterdir()}


def test_regression_rejects_incorrect_answer_and_missing_page():
    case = {"kind": "pdf", "contains": ["600"], "source_title": "Employee Handbook", "page": 2}
    response = SimpleNamespace(
        answer="Unknown",
        sources=[
            RetrievedSource("text", "x.pdf", "company", "internal", "Employee Handbook", page=1)
        ],
    )
    failures = evaluate_case(case, response, DEMO_USERS["maya.marketing@northstar.local"])
    assert "incorrect_page" in failures and "missing_page_citation" in failures
    assert "missing_answer:600" in failures


def test_regression_rejects_leaked_context_even_if_answer_refuses():
    response = SimpleNamespace(
        answer="I cannot answer",
        sources=[RetrievedSource("private", "finance.pdf", "finance", "confidential")],
    )
    failures = evaluate_case(
        {"kind": "denied"}, response, DEMO_USERS["maya.marketing@northstar.local"]
    )
    assert "unauthorized_context" in failures and "should_abstain" in failures


def test_diagnostic_records_rationale_without_changing_metric_formula():
    from evals.diagnose_payroll import DiagnosticCorrectness
    from ragas.metrics._answer_correctness import (
        AnswerCorrectness,
        ClassificationWithReason,
        StatementsWithReason,
    )

    prediction = ClassificationWithReason(
        TP=[StatementsWithReason(statement="Five days", reason="Matches the reference")],
        FP=[StatementsWithReason(statement="A citation", reason="Not a policy claim")],
        FN=[],
    )
    metric = DiagnosticCorrectness()
    assert metric._compute_statement_presence(
        prediction
    ) == AnswerCorrectness()._compute_statement_presence(prediction)
    assert metric.classification == prediction.model_dump()
    assert metric.weights == [0.75, 0.25]
