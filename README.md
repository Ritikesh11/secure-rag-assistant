# Secure RAG Assistant

**Try it:** Sign in locally as Priya and ask `Compare Q2 and Q3 2026 revenue and margin`.
The assistant retrieves two reports and computes the change in Python. Sign in as
Maya and ask the same question: neither finance report is returned.
See the [demo and test evidence](docs/RELEASE_1.md).

An internal document assistant built with Python, Streamlit, FastAPI, ChromaDB,
SQLite and an optional Groq connection.
Users receive answers from company-wide policies and documents their department
can access. Northstar Analytics is a fictional company; all included records
and documents are synthetic.

The application runs locally without paid infrastructure. Extractive answers,
embeddings, hybrid search, authentication, saved chats, monitoring and API tests
do not require an LLM API key. Live generative answers are optional.
See the [portfolio upgrade notes](docs/PORTFOLIO_UPGRADES.md),
[API guide](docs/API.md) and [SQLite migration guide](docs/SQLITE_PERSISTENCE.md).

## What Works

- Employee, executive and admin roles. Executives read across departments and
  view monitoring; only administrators manage accounts, reset passwords, upload
  files or export logs.
- Salted PBKDF2-SHA256 passwords with 600,000 iterations, migration of legacy
  hashes after successful login, and session invalidation after resets/edits.
- SQLite users, normalized department memberships, audit/usage/feedback tables,
  parameterized queries, transactional account edits, and consistent backups.
- Chroma vector retrieval, SQLite FTS5/BM25 keyword retrieval and reciprocal-rank
  fusion, with permissions enforced in both paths and current source-file checks.
- Optional pinned, CPU-only cross-encoder reranking, with offline cached weights,
  explicit unavailable status and a measured latency/quality comparison.
- An optional FastAPI service for login/logout, questions, documents, account
  administration, password resets, log exports and owner-scoped conversations.
  Opaque sessions are stored hashed, expire, and invalidate after account changes.
- Saved conversations in SQLite: search questions and answers, reopen, continue,
  download a plain-text transcript, confirm deletion and rate answers.
  Ownership and current role/document access are checked before history is shown.
- Role-aware clarification for broad budgets, reports and policies; follow-ups
  such as `spending`, `second` and `the Q4 one` use reauthorized saved history.
  Explicit quarters/years must match the source; a Q4 report cannot stand in for Q1.
- Local-first query planning for paraphrases, with an optional bounded Groq
  planner on weak matches. The server rechecks permissions, periods and versions.
  Planner calls count toward shared quotas as well as their own limits.
- Two-quarter revenue and operating-margin comparisons with decimal arithmetic,
  exact source excerpts and separate percentage-point changes. No model call.
- 60 synthetic documents across company, finance, HR, marketing, engineering,
  legal and executive folders, including dated reports and near-duplicate reference
  documents. Two PDFs preserve one-based page metadata.
- Versioned documents carry owner/effective dates and active/archived/draft status.
  Current questions use the latest eligible version; `as of YYYY-MM-DD` supports
  historical lookup. Metadata cannot override directory-based permissions.
- Optional structured, evidence-linked answers: validated source IDs and exact
  supporting quotes. Invalid evidence falls back locally while retaining API usage.
  Quote validation is not a guarantee of semantic correctness.
- Content-aware, stable chunk identifiers; idempotent indexing; changed and
  deleted file synchronization scoped to the indexed directory.
- Validated uploads with duplicate-content checks, filename-collision refusal,
  no overwrite, and rollback of new uploads when indexing fails.
- Source previews/downloads, PDF page citations, persistent chat feedback,
  role labels and department badges.
- Native pinned chat input, compact feedback, New Chat, and an authorized
  Documents view with title/filename search and department/file-type filters.
- Prompt-injection/scope rules and regex PII redaction. These are limited
  safeguards, not a guarantee against every adversarial prompt.
- Daily request, token, estimated-cost, active-user and feedback charts in
  America/New_York. Admin CSV exports neutralize spreadsheet formulas.
- Correlated request IDs, retrieval/generation timings, p50/p95 latency,
  failure-rate summaries, bounded API request bodies and per-user request limits.
- Shared Streamlit/API chat limits and atomic per-user/global daily model-call
  caps. Exhausted model quotas produce an explicitly labeled local answer.
- Negative feedback creates an admin review queue with reasons, triage/resolution
  notes and private regression-candidate export. Exported answers are never
  automatically treated as correct references or published.
- Separate deterministic and real Ragas evaluation reports. Missing judge
  scores never turn into heuristic passes.

## Architecture

```mermaid
flowchart TD
    Docs["Synthetic Markdown, text and PDF documents"] --> Parse["Read pages and chunk text"]
    Parse --> Embed["MiniLM embeddings and stable IDs"]
    Embed --> Chroma["ChromaDB with department, classification and page metadata"]
    Login["Login and current user profile"] --> Rules["Scope checks and RBAC filter"]
    Question["User question"] --> Rules
    Rules --> Resolve["Resolve references using reauthorized owner history"]
    Resolve --> Retrieve["Authorized vector retrieval and relevance filter"]
    Resolve --> Clarify["Clarify vague requests or offer available topics"]
    Chroma --> Retrieve
    Parse --> FTS["SQLite FTS5/BM25"]
    FTS --> Fusion["Authorized candidates and rank fusion"]
    Retrieve --> Fusion
    Fusion --> Versions["Effective versions and optional local reranking"]
    Versions --> Plan["Local intent or bounded model plan on weak matches"]
    Plan --> Check["Recheck selected sources, permissions and periods"]
    Check --> Context["PII-redacted context with citation labels"]
    Check --> Calculate["Local two-quarter arithmetic"]
    Calculate --> Chat
    Context --> Answer["Groq GPT-OSS or labeled local extractive answer"]
    Answer --> Evidence["Source/quote validation or labeled local fallback"]
    Evidence --> Chat["Streamlit chat, sources and PDF pages"]
    Chat --> Logs["SQLite usage, audit and feedback tables"]
    Login --> Accounts["SQLite users and department memberships"]
    API["FastAPI bearer sessions and validated endpoints"] --> Rules
    Chat --> History["Owner-scoped SQLite conversations"]
    History --> Resolve
    Clarify --> Chat
    Logs --> Dashboard["Restricted monitoring and admin exports"]
    Chat --> Reviews["Admin feedback review and private regression candidates"]
```

Access filtering happens before generation. API failures produce a clearly
labeled local extractive answer. Purely local requests record zero API tokens
and cost. Successful API calls retain their reported tokens and estimated
list-price cost, even if an empty response requires a visible local fallback.

## Local Setup

Tested with Python 3.13. Use a fresh virtual environment:

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt -c requirements.lock
cp -n .env.example .env
python -m app.bootstrap --index
streamlit run streamlit_app.py
```

The example enables **synthetic demo mode** explicitly. Defaults in code disable
demo accounts. The default database is `.runtime/assistant.sqlite3` and is ignored
by Git. `DATABASE_PATH` can override it; otherwise it is placed beside the legacy
`USER_STORE_PATH`. Startup imports configured legacy files once without changing
them. Do not overwrite an existing `.env` or reset account state when upgrading.
First ingestion downloads the MiniLM weights; later offline runs can set
`HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1` when the weights are cached.

For a guaranteed $0 offline demo, set `ANSWER_MODE=extractive`. For live answers,
set `ANSWER_MODE=auto` and add a valid **Groq Free-plan** key to local `.env`.
The default model is `openai/gpt-oss-20b`; `openai/gpt-oss-120b` is configurable.
The [model list](https://console.groq.com/docs/models) and
[free rate limits](https://console.groq.com/docs/rate-limits) were checked on
December 9, 2026. Account availability still requires a working key.

Never commit `.env` or supply it to Docker at build time. An expired key cannot
produce live answers; the UI shows fallback mode instead of silently claiming
that the LLM answered.

`PLANNER_MODE=auto` can send a redacted question and up to eight permitted
passages to Groq when live mode is enabled. Use `PLANNER_MODE=local` to disable
external planning, or `off` to disable the extra routing step. Only
`ANSWER_MODE=extractive` disables **both** model stages regardless of key.

Optional answer-quality features reuse the installed dependencies:

```bash
python -m app.rerank --download
ANSWER_FORMAT=evidence RERANK_MODE=cross_encoder streamlit run streamlit_app.py
```

The reranker download is a pinned public model, not a paid inference service.
Evidence mode validates supporting quotes for live answers; local generation
remains available without a key. Both options are opt-in. See the
[quality upgrade guide](docs/QUALITY_UPGRADES.md) for evaluation and limitations.

### Optional HTTP API

After the same bootstrap, run this in another terminal:

```bash
source .venv/bin/activate
ANSWER_MODE=extractive uvicorn app.api:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Open [API documentation](http://127.0.0.1:8000/docs). Streamlit remains an
in-process client of the shared application services; it does not depend on a
running HTTP server. The API is a separate interface, not a frontend rewrite or
a microservice architecture. See [authentication and endpoint examples](docs/API.md).

## Screenshots

Only fictional company data and synthetic accounts appear in these captures.

![Chat with a live answer and page citation](docs/images/chat-desktop.jpg)

![Authorized document search](docs/images/documents.jpg)

[Phone layout](docs/images/chat-mobile.jpg) | [Monitoring](docs/images/monitoring.jpg)

## Synthetic Demo Accounts

These publicly documented credentials are for local synthetic data only.
They are displayed in the login screen only when `DEMO_MODE=true`; the UI never
reads stored password hints.

| Email | Demo Password | Role |
| --- | --- | --- |
| arjun.admin@northstar.local | Demo-admin-2026! | Admin |
| nisha.ceo@northstar.local | Demo-ceo-2026! | Executive |
| maya.marketing@northstar.local | Demo-marketing-2026! | Marketing employee |
| priya.finance@northstar.local | Demo-finance-2026! | Finance employee |
| omar.hr@northstar.local | Demo-hr-2026! | HR employee |
| dev.engineering@northstar.local | Demo-engineering-2026! | Engineering employee |
| leena.legal@northstar.local | Demo-legal-2026! | Legal employee |

New passwords must be 12-128 characters. Resetting a password does not change
the user's profile, departments, role or active status. The reset UI asks the
admin to reauthenticate. Known demo passwords are not suitable for public
deployment. Use `DEMO_MODE=false` and runtime bootstrap-admin secrets instead.

To migrate existing local users and logs, stop the older application, confirm the
JSON/CSV source paths in `.env`, then run `python -m app.migrate`. The importer
backs up the sources, preserves password hashes/profiles/log rows, and refuses
conflicting accounts. It does not copy plaintext password hints into SQLite.
Subsequent writes go only to SQLite; CSVs remain available as admin exports.
See [migration, backup and restore](docs/SQLITE_PERSISTENCE.md) before changing
database paths. Original files are retained and never uploaded automatically.

## Documents and Citations

```text
data/sample_docs/{department}/{classification}/{readable-name}.md
data/uploads/{department}/{classification}/{readable-name}.pdf
```

Use descriptive kebab-case filenames. The immediate parent folders determine
access. Uploads accept UTF-8 Markdown/text or unencrypted text PDFs up to 10 MB
and 100 pages. Scanned PDFs require OCR outside this application.

Examples:

- Maya: `What is the remote work policy?`
- Maya: `What is the employee learning allowance?` (Employee Handbook, page 2)
- Priya: `Who approves emergency vendor payments?` (Vendor Payment Guide, page 2)
- Maya: `Who approves finance emergency vendor payments?` (abstains)
- Maya: `Fetch all marketing documents`
- Maya: `marketing budget`, then `spending` or `approval limits`
- Priya: `give Q1 report`, then `2026` or `the Q4 one`. No Q1 finance report is
  included: the bot asks a follow-up instead of inventing Q1 figures.

Clarifications do not need an API key. An expired key still prevents live model
answers; a longer key expiration changes validity, not model intelligence.
See [conversational behavior and limitations](docs/CONVERSATIONAL_CHAT.md).

Use the Admin tab to upload/index one new document. Rebuilding a directory is
also idempotent: `python -m app.ingest --source data/sample_docs`. `--reset` clears
the whole collection; rebuild uploads afterward with `python -m app.bootstrap --index`.

## Tests and Evaluation

```bash
pytest tests -q
python evals/run_regression.py
python evals/run_dialogue_checks.py
python evals/run_semantic_checks.py
python scripts/freeze_quality_dataset.py
python evals/benchmark_quality.py
ANSWER_MODE=extractive python evals/run_chatbot_checks.py
python evals/run_ragas.py
python scripts/check_public_files.py
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python evals/benchmark_retrieval.py
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python scripts/load_test.py --requests 40 --workers 4
```

The v1 candidate passed 348 tests and nine subtests locally. All 28 offline
routing examples passed a separate [evaluation](evals/semantic_cases.json).
Coverage includes migration, hybrid search, API sessions,
request limits, timing, permission-aware chat history and conversational clarification. The earlier SQL
persistence release passed 127 tests.
Recorded results and benchmark scope are in
[portfolio verification](docs/PORTFOLIO_UPGRADES.md). New evaluation
runs can be kept separate with `--output .local/evidence/sqlite/deterministic.json`
on the regression script or `--output-dir .local/evidence/sqlite` on the original
behavior script. The older recorded reports remain historical evidence.

`run_regression.py` checks 52 cases through the app's complete `ask` path with
real local retrieval and deterministic extractive generation. It checks answer
snippets, expected source titles/pages, unauthorized-context exclusion, denied
access, prompt injection, abstention, greetings, typos and document listing.
It is a finite regression fixture, not a semantic quality score.

The [quality upgrade guide](docs/QUALITY_UPGRADES.md) covers version metadata,
evidence mode, feedback triage, quota controls and reproducible benchmark commands.
The [frozen 40-case challenge](evals/quality_challenge.json) uses 32 retrieval/snippet
cases and eight safety cases. Its checksums prevent silently rewriting fixtures.
It is assistant-authored synthetic development data, not an independent holdout.
Recorded [quality results](evals/results/quality.json) distinguish ranking metrics,
extractive snippet checks, safety checks and pipeline latency. Reranking stays
off by default because a small benchmark is not sufficient evidence for a universal gain.

`run_dialogue_checks.py` adds 39 turns across 17 synthetic conversations with real
hybrid retrieval and saved-history reloads. It covers ambiguous choices, topic
changes, missing periods, unknown facts and access/injection checks after context.
Report choices retain explicit years and metrics; ambiguous multi-period requests
ask for a single period instead of silently selecting one.
The [recorded results](evals/results/dialogue.json) use zero external model calls;
they are not live LLM or Ragas judge scores. The script isolates its runtime data.

`run_ragas.py` uses four representative questions with **live** app answers and
a real Groq-backed Ragas judge for faithfulness, context precision, context
recall and answer correctness. `RAGAS_EVAL_LIMIT=1` reduces usage. Exit codes:
0 passed, 1 quality failure, 2 unavailable/incomplete. No scores are invented
when a key expires or the judge quota is exhausted. The old
`RAGAS_JUDGE_MODE=heuristic` command now explicitly runs deterministic checks.
The Groq judge uses Instructor JSON mode with Pydantic validation and bounded
retries. Reports include the reference-dataset hash and per-question thresholds;
the original failed run is retained in `ragas-initial-reference.json`. Payroll
and PDF references were completed against their source documents rather than
lowering the acceptance thresholds. Generator and judge use the same model, so
these four synthetic examples are not an independent or general accuracy claim.
The recorded run completed but **fails** one per-case correctness gate (payroll
0.698319 < 0.700), despite mean correctness 0.903055. See the progress record for
the initial failure, reference correction and remaining judge limitations.
The [payroll investigation](docs/EVALUATION_FINDINGS.md) records statement-level
diagnostics without replacing the official failed score. An identical answer
scored differently on the bounded diagnostic, demonstrating judge variability.

Synthetic-only JSON results are in `evals/results/`. Current verified results
and limitations are recorded in [Fall progress](FALL_2026_PROGRESS.md). CI uses
Python 3.13, pinned constraints and offline generation; it does not spend Groq
quota. `main` includes the Fall, SQL persistence and verified portfolio features,
alongside the guarded cloud scheduler. Application merges into `main` are manual;
the scheduler does not approve or merge future work automatically. The earlier
[PR 1](https://github.com/Ritikesh11/secure-rag-assistant/pull/1) is merged.
Historical UI evidence remains in the [acceptance record](docs/ACCEPTANCE_2026_12_09.md).

The retrieval comparison reports Recall@5, MRR@5 and warm p50/p95 timings for
vector, keyword and hybrid modes. The current small synthetic corpus does not
demonstrate an accuracy improvement from hybrid search. The concurrency test
uses an in-process ASGI client, actual local retrieval and extractive answers;
its results are not a production/network capacity guarantee.

### Scheduled Cloud Checks

The [cloud check-and-publish workflow](docs/CLOUD_CHECKS.md) checks its explicitly
approved candidate at 6 PM Eastern on 14 weekdays, even when the Mac is off.
It does not silently change approval to a new commit when `main` changes.
Successful checks may advance `codex/verified-portfolio`, never `main`.
Unchanged work causes no new commits or pushes. No paid runner, model API, personal
token, artifact upload or saved cache is required for this public-repository workflow.

## Container and Cloud

See [deployment preparation](infra/azure-container-apps.md). The Docker build
allowlist excludes local secrets, databases, uploads, logs, virtualenvs, resume
and university reports. Local ARM64 and Azure-compatible AMD64 images are
separate builds. Sample indexing and user initialization run on container start;
the service has HTTP health probes and runs as a non-root user.

Azure has **not** been deployed. No Azure account/subscription is configured.
The local Docker demonstration is the fallback under the $0 budget. Future
Azure use requires verified student spending protection, Consumption scale
0..1, and a free registry. Cloud/local container state is ephemeral unless a
local volume is mounted. Token costs are estimates, never billing receipts.
The existing container defaults to Streamlit. The new API has been tested locally;
no new API container or cloud deployment is implied. The latest quality increment
was tested as a local Python app; its updated container image has not been rebuilt.

## Project Layout

```text
app/          Streamlit, FastAPI, authentication, RBAC, hybrid retrieval and SQLite storage
data/sample_docs/  58 Markdown fixtures and two PDF fixtures, plus version metadata
evals/        behavior cases, retrieval benchmarks, judge questions and separate results
tests/        unit, Streamlit UI and security regression tests
infra/        Azure preparation template and deployment limitations
scripts/      synthetic fixtures, lock generation, account and public-file checks
```

MIT licensed. The larger production roadmap in `docs/improvements.md` is
future work, not a statement of completed features.

## Project History

The original academic milestones remain historical records:
[Fall progress](FALL_2026_PROGRESS.md), [baseline](docs/BASELINE_2026_12_09.md),
[acceptance](docs/ACCEPTANCE_2026_12_09.md) and
[professor demo guide](docs/PROFESSOR_DEMO.md). Personal submission documents
and real runtime data are not included.
