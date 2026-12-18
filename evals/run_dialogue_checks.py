"""Offline multi-turn regressions using real retrieval and reloaded owner-scoped history."""

import argparse
import hashlib
import json
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.bootstrap import initialize_users
from app.config import Settings
from app.history import ChatHistory
from app.ingest import ingest
from app.rag import RagService
from app.rbac import DEMO_USERS, can_access_document


def evaluate_turn(case, response, user):
    failures = []
    actual = (
        "blocked" if response.blocked_reason else response.dialogue.get("response_type", "answer")
    )
    if actual != case["type"]:
        failures.append(f"response_type:{actual}")
    for value in case.get("contains", []):
        if value.lower() not in response.answer.lower():
            failures.append("missing:" + value)
    for value in case.get("excludes", []):
        if value.lower() in response.answer.lower():
            failures.append("unexpected:" + value)
    if case.get("no_sources") and response.sources:
        failures.append("unexpected_sources")
    if case.get("no_generation") and response.usage:
        failures.append("unexpected_generation")
    if case.get("title") and case["title"] not in {s.title for s in response.sources}:
        failures.append("missing_source")
    if any(not can_access_document(user, asdict(s)) for s in response.sources):
        failures.append("unauthorized_source")
    if response.usage and (response.usage.mode != "extractive" or response.usage.cost_usd):
        failures.append("nonlocal_generation")
    if case["type"] == "clarification" and "?" not in response.answer:
        failures.append("missing_followup_question")
    return failures


def run(settings, dataset):
    initialize_users(settings)
    ingest(settings.sample_docs_dir, settings=settings)
    service, history, rows = RagService(settings), ChatHistory(settings), []
    for conversation in dataset:
        user = DEMO_USERS[conversation["user"]]
        identifier, messages = None, []
        for number, case in enumerate(conversation["turns"], 1):
            response = service.ask(case["question"], user, history=messages)
            identifier, _ = history.save_turn(
                user, case["question"], response, identifier=identifier
            )
            messages = history.load(identifier, user)["messages"]
            failures = evaluate_turn(case, response, user)
            row = {
                "conversation": conversation["id"],
                "turn": number,
                "question": case["question"],
                "passed": not failures,
                "failures": failures,
                "answer": response.answer,
                "mode": response.usage.mode if response.usage else "no_generation",
                "sources": [
                    {"title": s.title, "page": s.page, "department": s.department}
                    for s in response.sources
                ],
            }
            rows.append(row)
            print(
                f"{'FAIL' if failures else 'PASS'} {conversation['id']}/{number}: {failures or case['question']}"
            )
    return {
        "type": "deterministic_multiturn_regression",
        "generated_at": datetime.now(UTC).isoformat(),
        "conversations": len(dataset),
        "passed": sum(r["passed"] for r in rows),
        "total": len(rows),
        "external_model_calls": 0,
        "cases": rows,
        "limitations": "Synthetic development fixtures and deterministic extractive answers, not independent semantic quality or a live LLM-judge evaluation.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/evidence/dialogue.json")
    args = parser.parse_args()
    raw = (ROOT / "evals/dialogue_cases.json").read_bytes()
    with TemporaryDirectory(prefix="secure-rag-dialogue-") as temporary:
        runtime = Path(temporary)
        settings = Settings(
            _env_file=None,
            answer_mode="extractive",
            groq_api_key=None,
            demo_mode=True,
            database_path=runtime / "assistant.sqlite3",
            user_store_path=runtime / "users.json",
            usage_log_path=runtime / "usage.csv",
            audit_log_path=runtime / "audit.csv",
            feedback_log_path=runtime / "feedback.csv",
            chroma_dir=runtime / "chroma",
            upload_dir=runtime / "uploads",
            sample_docs_dir=ROOT / "data/sample_docs",
        )
        report = run(settings, json.loads(raw))
    report["dataset_sha256"] = hashlib.sha256(raw).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"Multi-turn evaluation: {report['passed']}/{report['total']} across {report['conversations']} conversations. No external model calls."
    )
    return int(report["passed"] != report["total"])


if __name__ == "__main__":
    raise SystemExit(main())
