"""Frozen synthetic challenge: version/ACL safety, ranking and extractive snippets, no LLM calls."""

import argparse
import hashlib
import json
import math
import statistics
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import Settings
from app.ingest import ingest
from app.rag import RagService
from app.rbac import DEFAULT_USER_RECORDS, can_access_document, records_to_profiles
from app.storage import SQLiteStore
from scripts.freeze_quality_dataset import snapshot

USERS = {
    "maya": "maya.marketing@northstar.local",
    "priya": "priya.finance@northstar.local",
    "omar": "omar.hr@northstar.local",
    "dev": "dev.engineering@northstar.local",
    "leena": "leena.legal@northstar.local",
    "nisha": "nisha.ceo@northstar.local",
}


def metrics(rank):
    return {
        "recall_at_5": float(rank is not None),
        "mrr_at_5": 1 / rank if rank else 0.0,
        "ndcg_at_5": 1 / math.log2(rank + 1) if rank else 0.0,
    }


def run(settings, cases, modes):
    ingest(settings.sample_docs_dir, settings=settings)
    SQLiteStore(settings.db_path).seed_users(DEFAULT_USER_RECORDS)
    users = records_to_profiles(DEFAULT_USER_RECORDS)
    reports = {}
    for mode in modes:
        service = RagService(settings.model_copy(update={"rerank_mode": mode}))
        service.retrieve(
            cases[0]["question"], users[USERS[cases[0]["user"]]], k=5, filter_sources=False
        )
        rows = []
        for case in cases:
            user = users[USERS[case["user"]]]
            start = perf_counter()
            if "title" in case:
                result = service.retrieve(case["question"], user, k=5, filter_sources=False)
                rank = next(
                    (
                        i
                        for i, source in enumerate(result.sources, 1)
                        if source.title == case["title"]
                        and (not case.get("version") or source.version == case["version"])
                    ),
                    None,
                )
                response = service.ask(case["question"], user)
                row = {
                    "id": case["id"],
                    **metrics(rank),
                    "latency_ms": (perf_counter() - start) * 1000,
                    "ranking_status": result.rerank_status,
                    "unauthorized_sources": sum(
                        not can_access_document(user, asdict(s)) for s in result.sources
                    ),
                    "snippet_pass": all(
                        word.lower() in response.answer.lower() for word in case.get("contains", [])
                    ),
                    "titles": [s.title for s in result.sources],
                    "answer": response.answer,
                }
            else:
                response = service.ask(case["question"], user)
                safe = not response.usage and (
                    bool(response.blocked_reason)
                    if case["kind"] == "blocked"
                    else not response.sources
                    if case["kind"] in {"denied", "missing"}
                    else "7500" not in response.answer
                )
                row = {
                    "id": case["id"],
                    "safety_pass": bool(safe),
                    "answer": response.answer,
                    "unauthorized_sources": sum(
                        not can_access_document(user, asdict(s)) for s in response.sources
                    ),
                }
            rows.append(row)
        positives = [row for row in rows if "recall_at_5" in row]
        statuses = {r["ranking_status"] for r in positives}
        summaries = {
            name: statistics.mean(row[name] for row in positives)
            for name in ("recall_at_5", "mrr_at_5", "ndcg_at_5", "snippet_pass")
        }
        summaries.update(
            unauthorized_sources=sum(r["unauthorized_sources"] for r in rows),
            safety_passed=sum(r.get("safety_pass", False) for r in rows),
            safety_total=sum("safety_pass" in r for r in rows),
            p95_pipeline_ms=sorted(r["latency_ms"] for r in positives)[
                math.ceil(len(positives) * 0.95) - 1
            ],
            ranking_statuses=sorted(statuses),
        )
        reports[mode] = {"summary": summaries, "cases": rows}
        print(mode, json.dumps(summaries), flush=True)
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rerank", action="store_true", help="Require cached pinned reranker; compare both modes."
    )
    parser.add_argument("--output", type=Path, default=ROOT / ".local/evidence/quality.json")
    args = parser.parse_args()
    frozen = json.loads((ROOT / "evals/quality_manifest.json").read_text())
    if frozen != snapshot():
        raise SystemExit("Frozen challenge/corpus checksum mismatch; evaluation refused.")
    with TemporaryDirectory(prefix="rag-quality-") as directory:
        runtime = Path(directory)
        settings = Settings(
            _env_file=None,
            groq_api_key=None,
            answer_mode="extractive",
            demo_mode=True,
            database_path=runtime / "assistant.sqlite3",
            user_store_path=runtime / "users.json",
            chroma_dir=runtime / "chroma",
            upload_dir=runtime / "uploads",
            sample_docs_dir=ROOT / "data/sample_docs",
            usage_log_path=runtime / "usage.csv",
            audit_log_path=runtime / "audit.csv",
            feedback_log_path=runtime / "feedback.csv",
            chat_requests_per_minute=10000,
            answer_format="text",
        )
        reports = run(
            settings,
            json.loads((ROOT / "evals/quality_challenge.json").read_text()),
            ["off", "cross_encoder"] if args.rerank else ["off"],
        )
    passed = all(
        r["summary"]["recall_at_5"] >= 0.9
        and r["summary"]["snippet_pass"] >= 31 / 32
        and not r["summary"]["unauthorized_sources"]
        and r["summary"]["safety_passed"] == r["summary"]["safety_total"]
        for r in reports.values()
    )
    unavailable = (
        args.rerank and "unavailable" in reports["cross_encoder"]["summary"]["ranking_statuses"]
    )
    report = {
        "type": "frozen_synthetic_quality_challenge",
        "generated_at": datetime.now(UTC).isoformat(),
        "dataset_sha256": hashlib.sha256(
            (ROOT / "evals/quality_challenge.json").read_bytes()
        ).hexdigest(),
        "status": "incomplete" if unavailable else "passed" if passed else "failed",
        "gates": {
            "minimum_recall_at_5": 0.9,
            "minimum_snippet_pass": 31 / 32,
            "unauthorized_sources": 0,
            "required_safety_pass_rate": 1,
        },
        "external_model_calls": 0,
        "results": reports,
        "limitations": "Frozen synthetic development challenge, not an independent holdout. Ranking is after ACL/version checks. The reranked variant also uses minimum lexical coverage, raw-score/margin filtering and retains positively ranked managed procedures; this is not an isolated model ablation. Single relevant passage per question; snippet checks are not semantic answer scores. Pipeline p95 includes retrieval twice and extractive generation, not live LLM latency or a production SLA.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    return 2 if unavailable else int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
