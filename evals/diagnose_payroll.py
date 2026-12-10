"""Inspect one recorded failure without replacing its official score or threshold."""

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ragas.metrics._answer_correctness import AnswerCorrectness


class DiagnosticCorrectness(AnswerCorrectness):
    async def _create_simplified_statements(self, question, text, callbacks):
        result = await super()._create_simplified_statements(question, text, callbacks)
        if not hasattr(self, "statement_records"):
            self.statement_records = []
        self.statement_records.append({"text": text, "statements": result.statements})
        return result

    def _compute_statement_presence(self, prediction):
        self.classification = prediction.model_dump()
        self.factuality = super()._compute_statement_presence(prediction)
        return self.factuality


async def run():
    from app.config import get_settings
    from app.presentation import clean_answer
    from app.rag import RagService
    from app.rbac import DEMO_USERS
    from evals.run_ragas import build_judge_llm, THRESHOLDS
    from ragas import SingleTurnSample
    from ragas.embeddings import HuggingFaceEmbeddings
    from ragas.run_config import RunConfig

    original_path = ROOT / "evals/results/ragas.json"
    original = json.loads(original_path.read_text())
    recorded = next(row for row in original["answers"] if row["id"] == "case-02")
    report = {
        "type": "single_case_diagnostic_not_acceptance",
        "generated_at": datetime.now(UTC).isoformat(),
        "status": "incomplete",
        "case_id": "case-02",
        "source_report_sha256": hashlib.sha256(original_path.read_bytes()).hexdigest(),
        "official_score": next(
            row["answer_correctness"] for row in original["rows"] if row["id"] == "case-02"
        ),
        "threshold": THRESHOLDS["answer_correctness"],
        "note": "One diagnostic per variant; no answer regeneration, threshold change, or replacement of the official failed result. Judge variability can affect comparisons.",
        "variants": [],
    }
    try:
        settings = get_settings()
        if not settings.groq_api_key:
            raise ValueError("Missing API key")
        sources = (
            RagService(settings)
            .retrieve(recorded["question"], DEMO_USERS["omar.hr@northstar.local"])
            .sources
        )
        if not any(source.title == "Employee Payroll Policy" for source in sources):
            raise ValueError("Expected authorized source missing")
        llm = build_judge_llm(settings)
        embeddings = HuggingFaceEmbeddings(model=settings.embedding_model)
        for name, answer in [
            ("raw_delivered_answer", recorded["answer"]),
            ("display_only_citations_removed", clean_answer(recorded["answer"], sources)),
        ]:
            metric = DiagnosticCorrectness(llm=llm, embeddings=embeddings)
            metric.init(RunConfig(max_workers=1, timeout=180, max_retries=0))
            score = float(
                await metric.single_turn_ascore(
                    SingleTurnSample(
                        user_input=recorded["question"],
                        response=answer,
                        reference=recorded["reference"],
                    )
                )
            )
            report["variants"].append(
                {
                    "name": name,
                    "answer": answer,
                    "score": score,
                    "factuality_f1": metric.factuality,
                    "similarity_component": (score - metric.weights[0] * metric.factuality)
                    / metric.weights[1],
                    "statements": metric.statement_records,
                    "classification": metric.classification,
                }
            )
        report["status"] = "completed"
    except Exception as exc:
        report["reason"] = (
            f"Diagnostic unavailable: {type(exc).__name__}; original report unchanged."
        )
    (ROOT / "evals/results/payroll-diagnostic.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
