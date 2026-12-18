# Secure RAG Assistant

An internal document assistant built with Python, Streamlit, ChromaDB, SQLite and Groq.
Users receive answers from company-wide policies and documents their department
can access. Northstar Analytics is a fictional company; all included records
and documents are synthetic.

The Fall 2026 update extends the Spring prototype with safer authentication,
stable indexing, PDF page citations, monitoring charts and repeatable checks.
See [Fall progress](FALL_2026_PROGRESS.md), [baseline](docs/BASELINE_2026_12_09.md)
and the [professor demo guide](docs/PROFESSOR_DEMO.md).

Portfolio development now continues independently of the submitted school work.
The [SQLite persistence upgrade](docs/SQLITE_PERSISTENCE.md) adds transactional
account and log storage with a non-destructive import of the existing JSON/CSVs.

## What Works

- Employee, executive and admin roles. Executives read across departments and
  view monitoring; only administrators manage accounts, reset passwords, upload
  files or export logs.
- Salted PBKDF2-SHA256 passwords with 600,000 iterations, migration of legacy
  hashes after successful login, and session invalidation after resets/edits.
- SQLite users, normalized department memberships, audit/usage/feedback tables,
  parameterized queries, transactional account edits, and consistent backups.
- 36 synthetic documents across company, finance, HR, marketing, engineering,
  legal and executive folders. Two PDFs preserve one-based page metadata.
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
    Rules --> Retrieve["Authorized vector retrieval and relevance filter"]
    Chroma --> Retrieve
    Retrieve --> Context["PII-redacted context with citation labels"]
    Context --> Answer["Groq GPT-OSS or labeled local extractive answer"]
    Answer --> Chat["Streamlit chat, sources and PDF pages"]
    Chat --> Logs["SQLite usage, audit and feedback tables"]
    Login --> Accounts["SQLite users and department memberships"]
    Logs --> Dashboard["Restricted monitoring and admin exports"]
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

Use the Admin tab to upload/index one new document. Rebuilding a directory is
also idempotent: `python -m app.ingest --source data/sample_docs`. `--reset` clears
the whole collection; rebuild uploads afterward with `python -m app.bootstrap --index`.

## Tests and Evaluation

```bash
pytest tests -q
python evals/run_regression.py
ANSWER_MODE=extractive python evals/run_chatbot_checks.py
python evals/run_ragas.py
python scripts/check_public_files.py
```

The SQLite upgrade has 127 passing tests, including migration, rollback,
concurrency, backup/restore, and Streamlit permission/reset checks. New evaluation
runs can be kept separate with `--output .local/evidence/sqlite/deterministic.json`
on the regression script or `--output-dir .local/evidence/sqlite` on the original
behavior script. The older recorded reports remain historical evidence.

`run_regression.py` checks 52 cases through the app's complete `ask` path with
real local retrieval and deterministic extractive generation. It checks answer
snippets, expected source titles/pages, unauthorized-context exclusion, denied
access, prompt injection, abstention, greetings, typos and document listing.
It is a finite regression fixture, not a semantic quality score.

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
quota. The Fall upgrade is merged in
[PR 1](https://github.com/Ritikesh11/secure-rag-assistant/pull/1).
See the [acceptance record](docs/ACCEPTANCE_2026_12_09.md) for the historical UI
test scope, browser evidence and remaining limitations.

### Scheduled Cloud Checks

The earlier Fall and SQLite changes are now merged into `main`; PR 1 is merged.
The later [portfolio features](https://github.com/Ritikesh11/secure-rag-assistant/tree/codex/hybrid-api-history)
remain on their reviewed feature branch. The guarded
[cloud check-and-publish workflow](docs/CLOUD_CHECKS.md) checks its explicitly
approved commit at 6 PM Eastern on 14 weekdays, even when the Mac is off.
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
local volume is mounted. CSV costs are estimates, never billing receipts.

## Project Layout

```text
app/          Streamlit, authentication, RBAC, ingestion, retrieval and SQLite storage
data/sample_docs/  34 Markdown fixtures and two PDF fixtures
evals/        52 behavior cases, four judge questions and separate results
tests/        unit, Streamlit UI and security regression tests
infra/        Azure preparation template and deployment limitations
scripts/      synthetic fixtures, lock generation, account and public-file checks
```

MIT licensed. The larger production roadmap in `docs/improvements.md` is
future work, not a statement of completed features.
