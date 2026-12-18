"""Compare authorized retrieval modes on synthetic fixtures without an LLM."""

import argparse
import hashlib
import json
import math
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.ingest import ingest
from app.rag import RagService
from app.rbac import DEMO_USERS, can_access_document


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else 0.0


def rank_metrics(sources, title, page=None):
    matches = [
        position for position, source in enumerate(sources[:5], 1)
        if source.title == title and (page is None or source.page == page)
    ]
    return {"recall_at_5": float(bool(matches)), "mrr_at_5": 1 / matches[0] if matches else 0.0}


def run(settings):
    ingest(settings.sample_docs_dir, settings=settings)
    service = RagService(settings)
    raw = (ROOT / "evals/cases.json").read_bytes()
    cases = [c for c in json.loads(raw) if c["kind"] in {"answer", "pdf"}]
    rows, summaries, cold = [], {}, {}
    for mode in ["vector", "keyword", "hybrid"]:
        start = perf_counter()
        service.retrieve(cases[0]["question"], DEMO_USERS[cases[0]["user_email"]], mode=mode)
        cold[mode] = (perf_counter() - start) * 1000
        selected = []
        for case in cases:
            user = DEMO_USERS[case["user_email"]]
            start = perf_counter()
            sources = service.retrieve(
                case["question"], user, k=5, mode=mode, filter_sources=False
            ).sources
            row = {
                "id": case["id"], "mode": mode,
                **rank_metrics(sources, case["source_title"], case.get("page")),
                "latency_ms": (perf_counter() - start) * 1000,
                "unauthorized_sources": sum(not can_access_document(user, s.__dict__) for s in sources),
                "titles": [s.title for s in sources],
            }
            rows.append(row)
            selected.append(row)
        summaries[mode] = {
            metric: statistics.mean(r[metric] for r in selected)
            for metric in ["recall_at_5", "mrr_at_5"]
        }
        summaries[mode].update(
            p50_ms=statistics.median(r["latency_ms"] for r in selected),
            p95_ms=percentile([r["latency_ms"] for r in selected], 0.95),
            unauthorized_sources=sum(r["unauthorized_sources"] for r in selected),
        )
    corpus_digest = hashlib.sha256()
    for path in sorted(settings.sample_docs_dir.rglob("*")):
        if path.is_file():
            corpus_digest.update(path.relative_to(settings.sample_docs_dir).as_posix().encode())
            corpus_digest.update(path.read_bytes())
    return {
        "type": "synthetic_retrieval_comparison", "generated_at": datetime.now(UTC).isoformat(),
        "case_count": len(cases), "reference_sha256": hashlib.sha256(raw).hexdigest(),
        "corpus_sha256": corpus_digest.hexdigest(), "embedding_model": settings.embedding_model,
        "warmup_ms": cold, "summary": summaries, "cases": rows,
        "limitations": "Single relevant document/page per fixture; recall is hit rate. Small development corpus, not independent holdout or LLM answer accuracy. Latencies are local warm timings, not a production SLA.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/evidence/portfolio/retrieval.json")
    args = parser.parse_args()
    runtime = ROOT / ".local/retrieval-benchmark"
    settings = Settings(_env_file=None, groq_api_key=None, answer_mode="extractive",
                        database_path=runtime / "assistant.sqlite3", chroma_dir=runtime / "chroma",
                        sample_docs_dir=ROOT / "data/sample_docs", upload_dir=runtime / "uploads")
    report = run(settings)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))
    return int(any(r["unauthorized_sources"] for r in report["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())
