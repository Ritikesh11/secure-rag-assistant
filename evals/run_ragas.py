"""Real Ragas judge scores. Missing judge results remain missing, never heuristic-filled."""

from __future__ import annotations
import json
import hashlib
import os
from pathlib import Path
import sys
from datetime import datetime, UTC

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

THRESHOLDS = {
    "faithfulness": 0.8,
    "llm_context_precision_without_reference": 0.7,
    "context_recall": 0.7,
    "answer_correctness": 0.7,
}


def build_judge_llm(settings):
    import instructor
    from groq import Groq
    from ragas.llms import InstructorLLM

    options = (
        {"reasoning_effort": "low"} if settings.groq_model.startswith("openai/gpt-oss-") else {}
    )
    return InstructorLLM(
        client=instructor.from_groq(
            Groq(api_key=settings.groq_api_key, timeout=45, max_retries=2),
            mode=instructor.Mode.JSON,
        ),
        model=settings.groq_model,
        provider="groq",
        temperature=0,
        max_tokens=1200,
        max_retries=2,
        **options,
    )


def main():
    if os.getenv("RAGAS_JUDGE_MODE", "built_in").lower() == "heuristic":
        from evals.run_regression import main as deterministic

        return deterministic()
    import pandas as pd
    from groq import Groq, APIError
    from app.config import get_settings
    from app.rag import RagService
    from app.rbac import DEMO_USERS

    output = ROOT / "evals/results/ragas.json"
    output.parent.mkdir(exist_ok=True)
    report = {
        "type": "ragas_llm_judge",
        "generated_at": datetime.now(UTC).isoformat(),
        "status": "incomplete",
        "scores": None,
        "note": "No heuristic substitutions are permitted.",
    }

    def finish(code, reason=None):
        if reason:
            report["reason"] = reason
        output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        print(json.dumps(report, indent=2))
        return code

    settings = get_settings().model_copy(
        update={
            "answer_mode": "live",
            "audit_log_path": ROOT / ".local/evidence/judge-audit.csv",
            "usage_log_path": ROOT / ".local/evidence/judge-usage.csv",
        }
    )
    report["model"] = settings.groq_model
    report["thresholds"] = THRESHOLDS
    report["judge_output_mode"] = "validated_json"
    if not settings.groq_api_key:
        return finish(2, "Missing GROQ_API_KEY; a free-tier key is required.")
    try:
        client = Groq(api_key=settings.groq_api_key, timeout=30, max_retries=0)
        available = {m.id for m in client.models.list().data}
        if settings.groq_model not in available:
            return finish(2, "Configured model is not available to this account.")
    except APIError as exc:
        return finish(
            2,
            f"Groq preflight failed (HTTP {getattr(exc, 'status_code', 'unavailable')}); no judge scores produced.",
        )
    dataset_path = ROOT / "evals/ragas_subset.csv"
    report["dataset_sha256"] = hashlib.sha256(dataset_path.read_bytes()).hexdigest()
    dataset = pd.read_csv(dataset_path)
    limit = int(os.getenv("RAGAS_EVAL_LIMIT", "4"))
    if not 1 <= limit <= 4:
        return finish(2, "Use RAGAS_EVAL_LIMIT between 1 and 4 to bound free-tier use.")
    dataset = dataset.head(limit)
    service = RagService(settings)
    samples, answers = [], []
    for row in dataset.to_dict(orient="records"):
        response = service.ask(row["question"], DEMO_USERS[row["user_email"]])
        if not response.usage or response.usage.mode != "live_llm":
            return finish(
                2, "An application answer fell back locally; live LLM evaluation is incomplete."
            )
        sample = {
            "user_input": row["question"],
            "response": response.answer,
            "reference": row["expected_answer"],
            "retrieved_contexts": [
                f"{s.title}" + (f", page {s.page}" if s.page else "") + "\n" + s.text
                for s in response.sources
            ],
        }
        samples.append(sample)
        answers.append(
            {
                "id": row["id"],
                "question": row["question"],
                "reference": row["expected_answer"],
                "answer": response.answer,
                "mode": response.usage.mode,
                "prompt_tokens": response.usage.prompt_tokens,
                "completion_tokens": response.usage.completion_tokens,
                "estimated_cost_usd": response.usage.cost_usd,
            }
        )
    report["answers"] = answers
    try:
        from ragas import EvaluationDataset, SingleTurnSample, evaluate
        from ragas.run_config import RunConfig
        from ragas.embeddings import HuggingFaceEmbeddings
        from ragas.metrics._answer_correctness import AnswerCorrectness
        from ragas.metrics._context_precision import LLMContextPrecisionWithoutReference
        from ragas.metrics._context_recall import LLMContextRecall
        from ragas.metrics._faithfulness import Faithfulness

        llm = build_judge_llm(settings)
        embeddings = HuggingFaceEmbeddings(model=settings.embedding_model)
        metrics = [
            Faithfulness(llm=llm),
            LLMContextPrecisionWithoutReference(llm=llm),
            LLMContextRecall(llm=llm),
            AnswerCorrectness(llm=llm, embeddings=embeddings),
        ]
        result = evaluate(
            EvaluationDataset(samples=[SingleTurnSample(**s) for s in samples]),
            metrics=metrics,
            embeddings=embeddings,
            raise_exceptions=False,
            run_config=RunConfig(max_workers=1, timeout=180, max_retries=0),
        )
        scores = result.to_pandas()[list(THRESHOLDS)]
        report["rows"] = [
            {"id": answer["id"], **{k: None if pd.isna(v) else float(v) for k, v in row.items()}}
            for answer, row in zip(answers, scores.to_dict(orient="records"), strict=True)
        ]
        report["scores"] = {
            key: None if scores[key].isna().any() else float(scores[key].mean())
            for key in THRESHOLDS
        }
        if scores.isna().any().any():
            return finish(
                2,
                "Judge returned missing scores (quota, parsing or timeout); evaluation is incomplete.",
            )
        report["status"] = (
            "passed"
            if all((scores[k] >= threshold).all() for k, threshold in THRESHOLDS.items())
            else "failed"
        )
        report["failures"] = [
            {"id": row["id"], "metric": metric, "score": row[metric], "threshold": threshold}
            for row in report["rows"]
            for metric, threshold in THRESHOLDS.items()
            if row[metric] < threshold
        ]
        return finish(0 if report["status"] == "passed" else 1)
    except Exception as exc:
        return finish(
            2, f"Judge unavailable: {type(exc).__name__}. No heuristic score substitution."
        )


if __name__ == "__main__":
    raise SystemExit(main())
