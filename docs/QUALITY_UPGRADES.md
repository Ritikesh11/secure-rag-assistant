# Quality And Reliability Upgrades

These changes extend the portfolio version, not the submitted school report.
There are no paid services, new hosted inference endpoints or new database servers.

## What Changed

| Upgrade | Implementation |
| --- | --- |
| Realistic data and repeatable evaluation | 60 synthetic documents, 40 frozen challenge cases, corpus/dataset SHA-256 manifest |
| Version-aware retrieval | Validated sidecars, effective windows, historical lookup, global version selection before RBAC |
| Local reranking | Pinned MiniLM cross-encoder, CPU inference, no request-time downloads or remote model code |
| Evidence-linked answers | Structured claim/source/quote output, quote validation, precise page/version display, safe fallback |
| Feedback review | Owner feedback reasons, admin-only queue, triage/resolution, human-reference-required candidate export |
| Quota protection | Shared chat throttling and atomic user/global daily live-call reservations |

New topics can also be discovered from authorized document titles rather than
requiring additions to a keyword/question bank. Quantity questions preserve
numeric context instead of selecting only a sentence referring to "the same window."
Known credential formats are redacted from chat/log/review text alongside PII.

## Version Metadata

Existing files work unchanged. A managed document has an adjacent sidecar named
`document.md.metadata.json` (the same convention applies to PDFs and text files):

```json
{
  "document_key": "customer-export",
  "version": 2,
  "owner": "Data Governance",
  "effective_from": "2026-01-01",
  "effective_until": null,
  "status": "active"
}
```

Version numbers are positive integers. Effective-until is exclusive and must be
after effective-from. Archived documents require an end date. Drafts never supply
answers. Current retrieval chooses the highest effective active version for each
department/family; explicit `as of YYYY-MM-DD` permits an archived version within
its effective window. An inaccessible newer version does not revive an older
public one. Metadata cannot specify permissions, roles or classifications.

The admin upload form and API support this metadata. Upload a new filename and
version; content is never overwritten. This is immutable-version upload, not a
complete document approval or draft-promotion workflow. Changed metadata hashes
invalidate stale vector candidates and saved source grants until reindexing.
Legacy unversioned chats retain their original grant format and remain readable.

Examples:
- Maya: `Who approves customer data exports as of 2025-06-01?`
- Maya: `Who must approve a customer data export as of 2026-06-01?`
- Priya: `What was Q2 2026 revenue?`
- Maya: `What was finance Q2 2026 revenue?` (neutral abstention)

## Optional Local Reranking

```bash
python -m app.rerank --download
RERANK_MODE=cross_encoder streamlit run streamlit_app.py
```

The download is a public Apache-2.0 model, not a paid inference request. Model:
`cross-encoder/ms-marco-MiniLM-L6-v2`, revision
`233902d25c440f23af6f7d6e94d2946bac0bee0a`. Weights stay in the local Hugging Face
cache, not Git or the default Docker image. Requests only load cached safetensors,
on CPU, with remote code disabled. Missing weights or invalid scores preserve the
original authorized ranking and report unavailable; they never get fabricated scores.

CPU weights are materialized into owned, contiguous tensors. Without that step,
the local macOS runtime produced non-finite scores from mmap-backed weights;
the benchmark correctly marked that initial run incomplete. Validated finite
inference was rerun after the compatibility fix.

This optional path combines reranking with minimum lexical coverage, a raw-score
floor (default 0) and a margin from the leading score (default 2). Positively ranked
managed procedures remain eligible when a reference/FAQ scores higher. These are
development heuristics, not calibrated probabilities. RBAC, current files, effective
versions and explicit reporting periods remain authoritative.

## Supporting Evidence

Set `ANSWER_FORMAT=evidence` and use a supported structured-output model. The
existing GPT-OSS configuration supports the requested JSON schema. An answer is
a bounded list of claims, each with an Evidence ID and an exact supporting quote.
A clarification has no asserted claims. The application validates schema, source
IDs and quotes against the actual supplied context, then fills title/page/version
from server-owned metadata. The UI exposes supporting passages and matching IDs.

An invalid model response falls back locally and retains the API's consumed token
counts and estimated list-price value. No failed evidence check is labeled a live
validated answer. Local extractive answers expose literal supporting sentences.
Quote matching is whitespace-normalized; it does not establish entailment, completeness
or factual truth. Live output can still be wrong despite referencing a real passage.
Strict structured responses are not streamed. No extra routing/judge call is added.

Two synthetic live probes exercised Q2 revenue and remote work. The first remote
probe rejected evidence and fell back; clearer output-contract instructions and
tighter candidate selection were followed by a successful live, source-validated
remote answer. The finance probe was live and source-validated. Detailed raw smoke
evidence stays private under `.local/evidence`, not in the public repository.

A final browser smoke test signed in as synthetic Marketing user Maya and asked
for the current customer data export row limit. The app returned a live answer of
5000 rows, with matching Evidence ID E2, an exact procedure quote and the active
version-2 title, owner and effective date. The saved answer and download controls
rendered without a frontend exception. Across these four smoke requests, three
were source-validated live responses and one was correctly rejected and fell back;
this is not a broad live-quality or Ragas evaluation.

## Feedback And Quotas

New thumbs-down feedback creates one review item. Owners can add a reason;
current admins can triage, resolve with a note, and export a private regression
candidate. Executives cannot manage the queue. Candidate `expected_answer` is
empty by design: a reviewer must establish a correct reference before it becomes
a test. No user feedback is automatically trusted, trained on or published.

Schema 6 adds review and quota tables without replacing accounts, passwords,
events or chat columns. Quota settings:

```dotenv
CHAT_REQUESTS_PER_MINUTE=60
LIVE_GENERATIONS_PER_DAY=100
LIVE_GENERATIONS_GLOBAL_PER_DAY=300
```

The chat limit applies at the shared RAG entry point to both UIs. Daily counters
reserve user/global capacity in one transaction, use Eastern-calendar days, and
count attempted calls including failures. Local answers and clarifications do
not consume model reservations. Exhaustion serves a labeled local answer. These
caps are not provider-quota predictions or proof of zero charges on a paid account;
keep the provider account on Free. No billing settings were changed.

## Reproduce

```bash
pytest tests -q
python scripts/freeze_quality_dataset.py
python evals/run_regression.py --output .local/evidence/quality-regression.json
python evals/run_dialogue_checks.py
python evals/benchmark_quality.py
# Optional, after caching the pinned reranker:
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python evals/benchmark_quality.py --rerank
```

The corpus generator refuses to overwrite changed files. The frozen challenge
manifest refuses changed questions, answers or source bytes; it is not refreshed
by the evaluator. Fixtures are synthetic development data authored during this
work, not an independent or blind holdout. A truly independent set still needs
human authors/reviewers. Historical Ragas judge results are unchanged.

The full local suite passed 292 tests. Existing 52 RAG cases, 39 conversation
turns and 15 original behavior checks passed on the expanded corpus. See
[challenge results](../evals/results/quality.json) and
[regression results](../evals/results/quality-regression.json).
The challenge reports Recall@5, MRR@5, nDCG@5, exact extractive-snippet checks,
safety and latency separately. A snippet match is not a semantic accuracy score.
The reranked variant changes candidate retention too, so it is not a pure model
ablation. Pipeline timings include retrieval twice and local generation, not live
LLM latency or a production SLA. Reranking remains off by default.

| Frozen challenge measurement | Baseline | Optional reranking |
| --- | --- | --- |
| Recall@5 | 1.0000 | 1.0000 |
| MRR@5 | 0.9844 | 0.9844 |
| nDCG@5 | 0.9885 | 0.9885 |
| Extractive snippet checks | 31/32 | 32/32 |
| Safety cases | 8/8 | 8/8 |
| Unauthorized sources | 0 | 0 |

The live-preview schema migrated from 5 to 6. Read-only comparisons against the
pre-change SQLite backup verified every original account/password row, department
membership, usage/audit/feedback event, conversation and saved turn was unchanged.
Database integrity and foreign-key checks passed. The two original workspace
databases remain at schema 4 and were not modified. Backups and live runtime state
remain private and ignored.

Ruff's Python error checks, dependency consistency and frozen-fixture validation
also passed locally. The updated Docker image was not rebuilt: the local Docker
daemon was not running. No cloud deployment is claimed. Release CI outcomes are
reported separately in GitHub Actions, not inferred from local test results.

## Pre-Publication Review

The review added regression coverage and fixed these edge cases before publishing:

- Reject whitespace-only claims and supporting quotes instead of labeling them source-validated.
- Escape Markdown link/image syntax in untrusted chat, source and review text so
  answers cannot automatically load an external tracking image. Ordinary emphasis
  remains available; documents still use authorized download controls. HTML rendering
  remains disabled for these messages.
- Reject broken metadata symlinks, not just links with an existing target.
- Clarify malformed as-of dates before document listing. An as-of day is separate
  from the reporting year and can replace the prior day in a follow-up.
- Support explicitly dated historical document listings/downloads through the API,
  while keeping current account and document authorization authoritative.
- Preserve the original authorized ranking when reranker output contains a nonnumeric value.
- Raise both API and shared chat limits only inside the isolated concurrency
  benchmark, so larger runs measure the app rather than intentional throttling.

The final local suite passed 292 tests plus nine subtests. Existing users, logs and
private configuration were not changed during this review. Public-file and full
reachable-history scans run again as publication gates; their exact historical
synthetic-demo exception does not exempt private runtime accounts or API keys.

## Still Deliberately Deferred

- The bounded planner is now implemented in [v1](RELEASE_1.md); broader language coverage remains open.
- Response caching with complete identity, history, source and permission invalidation.
- Independently authored evaluation, broader live-judge coverage and calibrated thresholds.
- OCR/table extraction and a full document approval/promotion workflow.
- Structured streaming, distributed persistence and cloud hosting.

References: [Sentence Transformers reranking](https://sbert.net/docs/cross_encoder/usage/usage.html),
[pinned model](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2),
[Groq structured outputs](https://console.groq.com/docs/structured-outputs).
