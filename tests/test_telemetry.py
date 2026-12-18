import pytest

from app.rag import RagService
from app.rbac import DEMO_USERS
from app.storage import SQLiteStore
from app.telemetry import performance_summary, record_request
from evals.benchmark_retrieval import rank_metrics, percentile


def test_rag_error_is_timed_without_saving_exception_or_prompt(isolated_runtime, monkeypatch):
    service = RagService(isolated_runtime)

    def fail(*args, **kwargs):
        raise RuntimeError("private-error-value")

    monkeypatch.setattr(service, "_answer", fail)
    with pytest.raises(RuntimeError):
        service.ask("private-question", DEMO_USERS["maya.marketing@northstar.local"])
    with SQLiteStore(isolated_runtime.db_path).connection() as db:
        row = dict(db.execute("SELECT * FROM request_metrics").fetchone())
    assert row["status"] == "error" and row["total_ms"] >= 0
    assert "private-error-value" not in str(row) and "private-question" not in str(row)


def test_performance_summary_separates_http_and_generation(isolated_runtime):
    for value, status in [(1, "200"), (4, "500"), (10, "403")]:
        record_request(isolated_runtime, "id", None, "GET /test", status, value)
    row = performance_summary(isolated_runtime)[0]
    assert row["p50_ms"] == 4 and row["p95_ms"] == 10
    assert row["failures"] == 1 and row["failure_rate"] == pytest.approx(1/3)
    assert percentile([10, 1, 3], .95) == 10


def test_retrieval_metrics_check_rank_and_pdf_page():
    from app.rag import RetrievedSource
    sources = [RetrievedSource("text", "x", "company", "internal", "Other"),
               RetrievedSource("text", "x", "company", "internal", "Handbook", page=2)]
    assert rank_metrics(sources, "Handbook", 2) == {"recall_at_5": 1, "mrr_at_5": .5}
    assert rank_metrics(sources, "Handbook", 1) == {"recall_at_5": 0, "mrr_at_5": 0}
