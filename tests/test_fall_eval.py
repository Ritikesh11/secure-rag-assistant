from types import SimpleNamespace
from evals.run_regression import evaluate_case
from app.rag import RetrievedSource
from app.rbac import DEMO_USERS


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
