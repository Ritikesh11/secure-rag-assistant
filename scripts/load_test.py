"""Free in-process ASGI concurrency benchmark with real local retrieval."""

import argparse
import json
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from app.api import create_app
from app.config import Settings
from app.demo import DEMO_PASSWORDS
from app.ingest import ingest
from evals.benchmark_retrieval import percentile


def run(count=40, workers=4):
    runtime = ROOT / ".local/load-test"
    settings = Settings(
        _env_file=None, demo_mode=True, groq_api_key=None, answer_mode="extractive",
        database_path=runtime / "assistant.sqlite3", user_store_path=runtime / "users.json",
        chroma_dir=runtime / "chroma", upload_dir=runtime / "uploads",
        usage_log_path=runtime / "usage.csv", audit_log_path=runtime / "audit.csv",
        feedback_log_path=runtime / "feedback.csv", sample_docs_dir=ROOT / "data/sample_docs",
        api_requests_per_minute=10000, chat_requests_per_minute=10000,
        rerank_mode="off", answer_format="text",
    )
    ingest(settings.sample_docs_dir, settings=settings)
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        email = "maya.marketing@northstar.local"
        login = client.post("/auth/login", json={"email": email, "password": DEMO_PASSWORDS[email]})
        login.raise_for_status()
        headers = {"Authorization": "Bearer "+login.json()["access_token"]}
        # Exclude model/index warmup from the concurrent timing interval.
        warm = client.post("/questions", headers=headers, json={"question": "What is the remote work policy?"})
        warm.raise_for_status()

        def request(_):
            start = perf_counter()
            response = client.post("/questions", headers=headers, json={"question": "What is the remote work policy?"})
            return {"status": response.status_code, "latency_ms": (perf_counter()-start)*1000,
                    "request_id": response.headers.get("x-request-id"),
                    "correct": response.status_code == 200 and "three days" in response.json().get("answer", "")}

        start = perf_counter()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(request, range(count)))
        elapsed = perf_counter()-start
        client.post("/auth/logout", headers=headers)
    values = [r["latency_ms"] for r in rows]
    return {
        "type": "in_process_asgi_load_test", "generated_at": datetime.now(UTC).isoformat(),
        "requests": count, "workers": workers, "elapsed_seconds": elapsed,
        "requests_per_second": count/elapsed,
        "p50_ms": statistics.median(values), "p95_ms": percentile(values, 0.95),
        "failures": sum(r["status"] != 200 for r in rows),
        "incorrect_answers": sum(not r["correct"] for r in rows),
        "unique_request_ids": len({r["request_id"] for r in rows}),
        "mode": "extractive", "api_calls": 0,
        "limitations": "Local ASGI TestClient, not a network or production capacity benchmark. One repeated synthetic question; warm model and index; includes SQLite history/log writes. Rate limit raised only in this isolated benchmark.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=40, choices=range(1, 501), metavar="1..500")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 17), metavar="1..16")
    parser.add_argument("--output", type=Path, default=ROOT / ".local/evidence/portfolio/load.json")
    args = parser.parse_args()
    report = run(args.requests, args.workers)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(report, indent=2))
    return int(bool(report["failures"] or report["incorrect_answers"] or report["unique_request_ids"] != args.requests))


if __name__ == "__main__":
    raise SystemExit(main())
