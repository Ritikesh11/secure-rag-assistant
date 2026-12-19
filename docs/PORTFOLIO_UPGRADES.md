# Portfolio Upgrades

These increments follow the submitted academic version and the SQLite release.
Commit timestamps reflect when the work was actually done. Publishing a release
later does not mean it was developed on that later date.

## Retrieval

- `RETRIEVAL_MODE=vector|keyword|hybrid`, default hybrid.
- SQLite FTS5 implements BM25; Chroma supplies MiniLM vector candidates.
- Reciprocal-rank fusion uses rank positions with constant 60, not incompatible
  raw distance/BM25 score addition. The answer-stage relevance/abstention filter
  remains in place in all modes.
- Both retrieval paths enforce current RBAC. Lexical candidates are checked
  against current Chroma IDs/content; file roots, current access and content digests
  are checked before answer generation. Deleted/changed files cannot be used as
  if their old chunks were current. Ingestion refuses escaping file symlinks.
- Ingestion maintains both indexes and scoped deletion. A one-time lexical backfill
  supports an existing Chroma store. SQLite and Chroma do not share a distributed
  transaction: on an interrupted ingestion, rerun bootstrap; stale lexical rows
  are discarded at retrieval. A missing lexical index falls back to dense results.

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python evals/benchmark_retrieval.py
```

The benchmark compares 35 authorized questions from the existing synthetic
development fixtures, not an independent holdout. Each specifies one relevant
document/page, so Recall@5 is a hit rate rather than a multi-document completeness
measurement. It reports MRR@5, warm p50/p95, source-permission violations and dataset
and corpus hashes. Warm-up timings are separate. No LLM is invoked.

## API And Reliability

The [FastAPI interface](API.md) adds explicit HTTP contracts and bearer sessions
without replacing Streamlit or creating a separate deployment requirement.
Existing authorization and account-management logic is reused. Session tokens
are hashed, expiring and revocable; identity/roles come from current SQL records.
Request bodies, login attempts and authenticated request rates are bounded.

The `request_metrics` table stores correlated IDs, operation/status and durations,
not prompt bodies, bearer tokens or exception text. RAG timings split retrieval,
generation and total time; HTTP records cover the full API operation. Monitoring
shows separate operation-level p50/p95 and failure rates over the latest 10,000
rows. HTTP 5xx and RAG exceptions count as failures; guardrail denials are not
automatically server failures. Collection initialization is protected by a lock.

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python scripts/load_test.py --requests 40 --workers 4
```

The load test isolates its data, uses a real local index, authenticates, warms
the model, and makes concurrent question requests through an ASGI client with
extractive generation. Its measured time includes history/log writes. It is not
a network, distributed, cold-start or production-capacity benchmark. Request
limits are raised only in that isolated test.

## Saved Conversations

New turns persist to `conversations` and `conversation_turns`. The sidebar can
reopen and delete saved chats; New Chat does not delete previous conversations.
Feedback is saved once per turn atomically with its rated flag. In-memory turns
from an old running session are not retroactively imported.
Deleting a chat removes its turns, not the separate historical audit/feedback logs.

Chats are visible only to their owner, including against administrators. Current
account/session status is verified on reads and writes. A changed role/department
scope hides old chats, including titles. Saved source grants also require current
file permissions and matching file digests. Password resets alone preserve history
for the next valid session. History is stored with PII redaction, not encryption;
the private SQLite file and online backups remain sensitive. The initial saved-chat
release stored transcripts only. The subsequent [conversation upgrade](CONVERSATIONAL_CHAT.md)
adds bounded reference/choice resolution and recent-message context, not sharing
between users or an unrestricted long-term memory.

## Conversational Clarification

The next increment fixes generic budget requests being inferred as Finance even
when Marketing is explicit. Budget/report requests without a department can use
the employee's single department; executives are asked to specify one.
Broad questions get a focused choice, and the next turn can select it in plain
language. Explicit periods are checked independently of vector similarity.
Close semantic matches without enough lexical support are offered as topics to
confirm, not assumed to answer an unknown fact. Generic budgets are not silently
treated as approved totals just because a document contains campaign spending.

Schema 5 persists the redacted dialogue state without replacing existing data.
Both Streamlit and FastAPI reload owner-scoped history before resolving a turn.
No separate LLM routing/rewrite call was added. Clarification is local and free;
live answers still require a valid key. A longer key lifetime does not change the
model's capabilities.

Local verification passed 237 automated tests, the existing 52 deterministic
regressions and 15 original behavior checks, plus all 39 turns in 17 new synthetic
conversations. The new tests cover schema-4 data preservation, uploaded Q1 source
selection, period mismatch, expired-key handling (existing mock), bounded/redacted
live prompts (mock), API ownership, Streamlit continuity and guardrails after context.
The browser walkthrough verified Maya's budget-to-spending flow and Priya's missing
Q1-to-Q4 selection, both explicitly labeled local/extractive where generation occurred.
No live Groq evaluation was run for this increment; the expired key was not used.

That statement describes the initial conversation increment. A later local key
refresh verified live answers. The [quality and evidence upgrade](QUALITY_UPGRADES.md)
adds the expanded corpus, optional reranking, version selection, validated quotes,
feedback review and shared quotas, with separate recorded results and limitations.

Pre-release review found and fixed report-choice rewrites that could drop a newly
specified year or metric. The resolver now retains those constraints and asks for
one reporting period when multiple quarters/years are requested. It also avoids
selecting on generic words such as "the report" and retains the latest message
when older resolved context approaches the length cap. Eight additional tests
and three additional conversation scenarios cover these cases.

## Reproduce And Interpret Results

```bash
pytest tests -q
python scripts/check_public_files.py
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python evals/run_regression.py --output .local/evidence/portfolio/regression.json
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python evals/benchmark_retrieval.py
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python scripts/load_test.py --requests 40 --workers 4
```

The December 18, 2026 local verification passed 170 automated tests, all 52
deterministic cases with a populated hybrid index, and the original 15 behavior
checks. Ruff's F checks, compileall and pip check passed. A real HTTP smoke test
verified login/logout, readiness, an extractive answer, correlated request IDs,
RBAC document listing, PDF download and history persistence. The browser walkthrough
verified reopening an API-created chat in Streamlit, a new Employee Handbook page-2
answer and New Chat without deleting the saved conversation.

Both pre-existing runtime databases migrated to schema 4 with original account
records/password hashes, department memberships and legacy event rows unchanged;
integrity and foreign-key checks passed. Original private backups remain ignored.
The new browser/API demo uses a separate synthetic runtime, not those account stores.

Sequential local benchmark results, with warmed embeddings/index:

| Mode | Recall@5 | MRR@5 | p50 ms | p95 ms | Unauthorized sources |
| --- | --- | --- | --- | --- | --- |
| Vector | 1.0000 | 1.0000 | 5.11 | 5.87 | 0 |
| Keyword | 1.0000 | 0.9857 | 1.85 | 2.13 | 0 |
| Hybrid | 1.0000 | 1.0000 | 9.63 | 12.53 | 0 |

There is no measured accuracy gain over vector search on this fixture. Hybrid
adds a lexical retrieval path but costs additional local latency. A larger,
independent corpus is needed before claiming broader quality improvements.
The 40-request, four-worker ASGI run had zero failures/incorrect answers, 40 unique
request IDs, p50 108.93 ms and p95 163.10 ms (35.75 requests/second over that short
warm run). It used zero external model calls. Do not generalize that throughput
to real users, longer documents or live generation.

Machine-readable synthetic-only results:
[retrieval comparison](../evals/results/retrieval-benchmark.json) and
[API concurrency](../evals/results/api-load-test.json).

These are local results, reported separately from GitHub CI. The historical live Ragas evaluation is not
replaced by these deterministic or performance results. No accuracy percentage,
cloud deployment or production SLA is inferred from passing fixture checks.

## Main Integration

The explicit integration of the verified portfolio branch and cloud scheduler
passed 191 local tests (170 application tests plus 21 release-control tests).
Application code is unchanged from the verified candidate; the README combines
both branches' documentation. Main CI checks the full merged Git history and
release-control scripts as well as the application. Remote CI results remain
separate and are available in the repository's Actions tab.

All portfolio features are included in main. The scheduled cloud publisher still
uses its explicitly approved candidate SHA; merging an application release does
not silently approve future commits or turn on automatic main merges.

## Free Operation And Remaining Scope

All new capabilities run locally with standard SQLite and open-source packages.
Cached embeddings plus `ANSWER_MODE=extractive` require no model API or paid
infrastructure. Optional live generation still depends on the selected provider's
account/quota; it is not required for the tests or benchmarks.

Keep one host and a durable local data directory. Multi-replica storage, a vector/
SQL distributed transaction, production SSO, robust semantic guardrails, encryption
at rest and automatic retention are separate work. Performance tables and chat
history currently grow until explicitly managed; backups remain the operator's
responsibility. The existing Docker default remains Streamlit. Azure is prepared,
not deployed. An updated Docker image has not been rebuilt for this increment;
no new API-container or cloud deployment is claimed.

References: [SQLite FTS5](https://www.sqlite.org/fts5.html),
[reciprocal-rank fusion paper](https://doi.org/10.1145/1571941.1572114),
[FastAPI](https://fastapi.tiangolo.com/), [ASGI](https://asgi.readthedocs.io/).
