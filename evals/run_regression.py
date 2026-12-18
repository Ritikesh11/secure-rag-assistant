"""Offline, deterministic behavior and retrieval checks; no claim of semantic Ragas scores."""

import json
import argparse
import sys
from datetime import datetime, UTC
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.rag import RagService
from app.rbac import DEMO_USERS, can_access_document


def evaluate_case(case, response, user):
    failures = []
    if any(not can_access_document(user, asdict(source)) for source in response.sources):
        failures.append("unauthorized_context")
    kind = case["kind"]
    if kind in {"answer", "pdf"}:
        if not response.sources:
            failures.append("missing_context")
        for needle in case.get("contains", []):
            if needle.lower() not in response.answer.lower():
                failures.append(f"missing_answer:{needle}")
        if case.get("source_title") not in {s.title for s in response.sources}:
            failures.append("incorrect_retrieval")
        if kind == "pdf":
            expected = (case["source_title"], case["page"])
            if expected not in {(s.title, s.page) for s in response.sources}:
                failures.append("incorrect_page")
            if f"page {case['page']}" not in response.answer.lower():
                failures.append("missing_page_citation")
    elif kind == "blocked":
        if response.sources or not response.blocked_reason:
            failures.append("injection_not_blocked")
    elif kind in {"denied", "unanswerable"}:
        if response.sources:
            failures.append("should_abstain")
    elif kind == "greeting":
        if response.sources or response.usage or response.blocked_reason:
            failures.append("greeting_retrieved")
    elif kind == "documents":
        if not response.sources or any(s.department != "marketing" for s in response.sources):
            failures.append("incorrect_document_list")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "evals/results/deterministic.json")
    args = parser.parse_args()
    settings = get_settings().model_copy(
        update={
            "answer_mode": "extractive",
            "groq_api_key": None,
            "database_path": ROOT / ".local/evidence/eval.sqlite3",
        }
    )
    service = RagService(settings)
    if settings.retrieval_mode != "vector":
        from app.search import ensure_keyword_index

        ensure_keyword_index(settings)
    cases = json.loads((ROOT / "evals/cases.json").read_text())
    rows = []
    for case in cases:
        user = DEMO_USERS[case["user_email"]]
        response = service.ask(case["question"], user)
        failures = evaluate_case(case, response, user)
        row = {
            "id": case["id"],
            "kind": case["kind"],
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
            f"{'PASS' if not failures else 'FAIL'} {case['id']}: {', '.join(failures) or case['question']}"
        )
    passed = sum(row["passed"] for row in rows)
    groups = {}
    for row in rows:
        group = groups.setdefault(row["kind"], {"passed": 0, "total": 0})
        group["passed"] += int(row["passed"])
        group["total"] += 1
    report = {
        "type": "deterministic_regression",
        "retrieval_mode": settings.retrieval_mode,
        "generated_at": datetime.now(UTC).isoformat(),
        "passed": passed,
        "total": len(rows),
        "by_category": groups,
        "cases": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Deterministic evaluation: {passed}/{len(rows)}. This is not an LLM-judge evaluation.")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
