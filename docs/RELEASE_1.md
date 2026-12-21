# Secure RAG Assistant v1.0.0

## Two-minute demo

Use the [local setup and synthetic logins](../README.md#local-setup) with
`ANSWER_MODE=extractive`. No external generation, billing account or API server
is needed. Start a new chat between unrelated examples.

| Login | Ask | Check |
| --- | --- | --- |
| Maya | Is doing my job from my apartment okay? | Remote Work Policy, three days and manager approval |
| Maya | marketing budget | Pick a follow-up button to distinguish spending from planned priorities |
| Maya | Who needs to sign off before I send customer records to someone else? | Current export procedure, data owner and security |
| Priya | Compare Q2 and Q3 2026 revenue and margin | USD 19.1M to 20.2M (+1.1M), 21% to 23% (+2 percentage points); inspect both quotes |
| Maya | Compare Q2 and Q3 2026 revenue and margin | No finance documents, numbers or model calls |
| Omar | How do I fix a mistake on my payslip? | Correction window from the HR policy |
| Maya | Get a copy of the employee handbook | One matching PDF, not the whole catalog |

Search a previous answer in the sidebar, download its plain-text transcript,
then open Monitoring as an executive. Saved-turn outcomes exclude deleted chats;
planner call counts come from the usage log and survive chat deletion.
They are operational counters, not accuracy scores.

## Routing and safety

1. Scope, role, history, file integrity and date constraints remain server-side.
   Local intent rules combine a subject with a cue, such as a payslip and a
   correction. They supply search terms only. A unique supporting title and
   passage are required. Generative answers use the original question.
2. For unresolved questions without a title match or sufficient literal overlap,
   auto mode can ask Groq to suggest a search or a clarification. One call, no
   automatic retries, at most eight authorized excerpts of 650 characters each.
   This heuristic is not calibrated confidence. Do not enable external inference
   for documents that should stay on the machine. Regex redaction is incomplete.
3. The model cannot provide roles or paths. Unknown IDs, changed dates, amounts
   and unsupported fields invalidate a plan. Rewritten searches must still pass
   normal retrieval checks and intersect the chosen file/page and content hashes.
   Planner failure can lead to a clarification. Local rules still work without a key.
4. Structured answers must cite an exact passage. The server rejects recognized
   numeric values missing from the corresponding claim's own quotes. This is a
   limited literal check, not semantic entailment or comprehensive unit validation.
   A bad quote triggers an explicitly labeled fallback.
5. Explicit comparisons require two quarters, one year and matching finance reports
   written in the supported USD millions and operating-margin format. Python
   Decimal computes the second value minus the first in the requested order.
   Missing, conflicting or unsupported inputs lead to clarification. This is not
   a general spreadsheet or forecasting engine.

Default planner caps: `PLANNER_CALLS_PER_DAY=20` per account and
`PLANNER_CALLS_GLOBAL_PER_DAY=60`. Reservations also count toward the existing
100/300 daily calls. Local rules and calculations consume neither quota.
One user request may create two usage rows but only one audit event.

## Measured results

These are synthetic development cases, not independent real-world accuracy.
The 65-file frozen manifest is unchanged. Run the commands in the
[README](../README.md#tests-and-evaluation) to reproduce locally.

| Check | Local result |
| --- | --- |
| Application and release guard tests | 348 passed, 9 subtests passed |
| Existing behavior / regression / dialogue | 15/15, 52/52, 39/39 turns |
| [Offline semantic routing](../evals/results/semantic-offline.json) | 28/28; no external model calls |
| [Frozen challenge](../evals/results/quality-v1.json) | Both modes: Recall@5 1.0 on 32 questions, 32/32 snippets, 8/8 safety, zero unauthorized sources |
| Ranking | Default MRR@5 0.96875; optional reranker 0.984375. Default was 0.984375 before this increment, with 31/32 snippet matches. |
| [In-process API load](../evals/results/load-v1.json) | 40 calls, four workers, 40 distinct IDs, zero errors or wrong answers; p95 285 ms on one repeated warm query, not network latency |

The first live trials rejected some generated plans, including payroll. The local
fallback answered correctly but was not counted as a live success. With common
intents routed locally, [three Groq answer checks](../evals/results/semantic-live.json)
passed using three generation calls and **zero** model planning calls. These
examples do not measure the optional live planner or independently judge answers.
The prior four-case Ragas score and its failed payroll gate have not been replaced.

Optional reproduction, only with a private key on a confirmed Free account:

```bash
python evals/run_semantic_checks.py --live --confirm-free-plan --limit 3 --output .local/live.json
```

The runner uses an isolated database and synthetic fixtures; its counters are
separate from the application quotas. It stops on model/validation errors.
See [Groq structured outputs](https://console.groq.com/docs/structured-outputs).
This release provides source code, not a hosted service or rebuilt image.
