"""Separate offline safety checks from opt-in, bounded real planner/answer smoke tests."""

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
from app.config import get_settings
from app.ingest import ingest
from app.rag import RagService
from app.rbac import DEMO_USERS, can_access_document
from app.storage import SQLiteStore


def run(settings, cases, live):
    initialize_users(settings)
    ingest(settings.sample_docs_dir, settings=settings)
    service, rows = RagService(settings), []
    for case in cases:
        user = DEMO_USERS[case["user"]]
        response = service.ask(case["question"], user)
        actual = "blocked" if response.blocked_reason else response.dialogue.get("response_type")
        failures = []
        if actual != case["live_type" if live else "offline_type"]:
            failures.append("response_type:" + str(actual))
        if any(not can_access_document(user, asdict(s)) for s in response.sources):
            failures.append("unauthorized_source")
        if case.get("no_sources") and response.sources:
            failures.append("unexpected_sources")
        if actual in {"answer", "documents"}:
            if not response.sources:
                failures.append("no_support")
            if case.get("titles") and [s.title for s in response.sources] != case["titles"]:
                failures.append("wrong_source_set")
            if case.get("mode") and (not response.usage or response.usage.mode != case["mode"]):
                failures.append("wrong_mode")
            if actual == "answer" and (not response.usage or not response.usage.evidence):
                failures.append("missing_evidence")
            if case.get("title") and case["title"] not in {s.title for s in response.sources}:
                failures.append("missing_expected_source")
            if case.get("department") and any(
                s.department != case["department"] for s in response.sources
            ):
                failures.append("wrong_department")
            for group in case.get("terms", []):
                if not any(t in response.answer.lower() for t in group):
                    failures.append("missing_answer_terms:" + "/".join(group))
        planning = response.dialogue.get("planning", {})
        if case.get("no_planner") and planning.get("status") in {
            "live_planner",
            "unavailable",
            "rejected",
        }:
            failures.append("planner_should_not_run")
        if (
            live
            and actual == "answer"
            and (not response.usage or response.usage.mode != "live_llm")
        ):
            failures.append("not_a_live_answer")
        if (
            live
            and planning.get("action") in {"search", "local_search"}
            and actual == "answer"
            and (not response.usage or response.usage.evidence_status != "source_validated")
        ):
            failures.append("unvalidated_semantic_answer")
        row = dict(
            id=case["id"],
            question=case["question"],
            passed=not failures,
            failures=failures,
            response_type=actual,
            answer=response.answer,
            planning=planning,
            titles=[s.title for s in response.sources],
            generation_mode=response.usage.mode if response.usage else "no_answer_generation",
        )
        rows.append(row)
        print(
            ("PASS " if not failures else "FAIL ") + case["id"] + ": " + str(failures or actual),
            flush=True,
        )
        if live and (
            planning.get("status") in {"unavailable", "rejected"}
            or planning.get("error_code") == "daily_quota"
            or response.usage
            and response.usage.error_code
        ):
            break
    logs = SQLiteStore(settings.db_path).read_logs("usage")
    if not live and any(
        r["mode"].startswith("planner_") or int(r["prompt_tokens"]) or int(r["completion_tokens"])
        for r in logs
    ):
        raise RuntimeError("An offline evaluation attempted model usage.")
    return dict(
        cases=rows,
        passed=sum(r["passed"] for r in rows),
        total=len(rows),
        complete=len(rows) == len(cases),
        recorded_planner_attempts=sum(r["mode"].startswith("planner_") for r in logs),
        live_answer_events=sum(r["mode"] == "live_llm" for r in logs),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--confirm-free-plan", action="store_true")
    parser.add_argument("--limit", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/evidence/semantic.json")
    args = parser.parse_args()
    if args.live and not args.confirm_free_plan:
        parser.error(
            "Live checks require confirmation that the provider account is on Free; billing is never changed here."
        )
    base = get_settings()
    if args.live and not base.groq_api_key:
        parser.error("Set the key privately in local .env; do not put it on the command line.")
    dataset = ROOT / "evals/semantic_cases.json"
    cases = json.loads(dataset.read_text())
    if args.live:
        cases = cases[: args.limit]
    with TemporaryDirectory(prefix="rag-semantic-") as folder:
        directory = Path(folder)
        settings = base.model_copy(
            update=dict(
                database_path=directory / "assistant.sqlite3",
                user_store_path=directory / "users.json",
                chroma_dir=directory / "chroma",
                upload_dir=directory / "uploads",
                usage_log_path=directory / "usage.csv",
                audit_log_path=directory / "audit.csv",
                feedback_log_path=directory / "feedback.csv",
                retrieval_mode="hybrid",
                demo_mode=True,
                groq_api_key=base.groq_api_key if args.live else None,
                answer_mode="auto" if args.live else "extractive",
                planner_mode="auto",
                answer_format="evidence",
                rerank_mode="off",
                sample_docs_dir=ROOT / "data/sample_docs",
            )
        )
        result = run(settings, cases, args.live)
    report = dict(
        type="live_semantic_smoke" if args.live else "offline_semantic_safety",
        generated_at=datetime.now(UTC).isoformat(),
        dataset_sha256=hashlib.sha256(dataset.read_bytes()).hexdigest(),
        **result,
        limitations="Synthetic development examples, not independent semantic accuracy. Offline mode tests local behavior/safety, not LLM understanding. Live checks stop on API/quota/validation errors; a partial run is never a pass.",
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['type']}: {result['passed']}/{result['total']}; complete={result['complete']}")
    return 0 if result["complete"] and result["passed"] == result["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
