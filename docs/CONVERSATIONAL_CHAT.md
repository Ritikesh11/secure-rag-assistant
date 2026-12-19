# Conversational Chat

The assistant should not require the user to know the exact evaluation question
or file title. It now asks useful follow-ups when a request is broad or the
requested reporting period is missing. It never creates missing company facts.

## Try It

| Signed-in user | First message | Next message | Expected behavior |
| --- | --- | --- | --- |
| Maya, Marketing | marketing budget | spending | Ask which budget information; then answer recorded campaign spend |
| Maya | budget | second | Choose planned budget priorities |
| Maya | marketing budget | approval limits | Answer the campaign approval threshold |
| Priya, Finance | give Q1 report | 2026 | Ask the year; then acknowledge no matching Q1 2026 report |
| Priya | give Q1 report | the Q4 one | Offer available reports; summarize Q4 only after it is selected |
| Maya | Can I work from home? | How many days? | Answer the remote-work policy; resolve the follow-up |
| Maya | marketing budget | What is the remote work policy? | Switch topic without carrying over budget context |

The sample corpus has a Q4 financial report and an annual forecast, but no Q1
financial report. Its Q1 marketing calendar is not a substitute. Recorded campaign
expenses also do not establish a total approved Marketing budget.

## Processing

1. Check the raw message for greetings, scope and injection rules. History cannot
   bypass an explicit guardrail block; random text does not reuse an old answer.
2. Reload the signed-in owner's saved conversation, validating current account,
   role/department fingerprint and source-file grants/digests.
3. Resolve a bounded recent reference, reporting-period change or offered choice.
   Default a generic budget/report to a single employee department, not Finance
   for every budget question. Ask executives for a department when needed.
4. Retrieve again with current RBAC. Check requested quarter/year against source
   title first, then body where the title has no period. Similarity alone cannot
   make a Q4 source answer a Q1 request.
5. Answer supported questions or ask a clarification. Low-lexical-support semantic
   candidates with MiniLM distance at most 0.72 can be offered for confirmation;
   this development-corpus cutoff is not proof of answerability or a quality score.
6. Save redacted query/choice state with normal source grants. Offered documents
   appear under **Related documents**, not as citations proving a missing fact.

Local extractive mode can summarize selected reports and answer supported facts.
Live generation uses the same context and can receive at most six recent redacted
messages, each capped at 1,200 characters, only to resolve references. Prior model
answers are not independent evidence. Known rejected attack/out-of-scope turns
are excluded from that prompt history. No extra model router or rewrite API call
is required. Explicit response types are also available through the HTTP API.

## Verification

```bash
pytest tests -q
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python evals/run_dialogue_checks.py
```

The multi-turn evaluator creates temporary runtime state and indexes the synthetic
sample corpus. It reloads saved messages on each turn and checks answer snippets,
source access, expected clarifications, unknown periods and unsafe continuations.
HF offline flags assume the embedding weights are cached. Generation is always
extractive, even if a real API key exists in the shell or `.env`.

Recorded evidence: [39 turns / 17 conversations](../evals/results/dialogue.json).
The full local test suite passed 237 tests. These are development regressions,
not an independent holdout, general semantic-understanding benchmark or live
Ragas evaluation. The existing Ragas scores are unchanged.

## Limits And Keys

- Reference resolution is deliberately bounded and rule-based, not universal
  language understanding. Complex multi-period comparisons, large-context
  reasoning and ambiguous references can still need rephrasing.
- An extractive fallback selects document sentences; it cannot provide the same
  flexible synthesis as a live LLM. The UI labels the actual generation mode.
- New Chat clears conversational context. Changing a source or access scope can
  hide older chats until the user starts a new one; it must not preserve stale access.
- A reporting year absent from both source title and text is not assumed to match.
  A year or metric supplied while choosing a report is retained. Multi-quarter
  or multi-year requests ask for one period, and a generic "the report" does not
  silently select an option. Long context cannot truncate the latest follow-up.
- Guardrails and PII redaction are limited rules, not complete adversarial defenses.
- To restore live Groq answers, replace `GROQ_API_KEY` directly in local `.env`,
  use `ANSWER_MODE=auto`, and restart the app. Do not paste the key into chat or
  commit it. A longer expiration prevents frequent renewal; it does not improve
  the model. Account quotas and available models still apply.

The initial conversation increment was tested without external model calls.
A subsequent private key refresh and the [quality upgrade](QUALITY_UPGRADES.md)
verified live synthetic answers, reported separately from these deterministic
conversation checks. No key or private smoke transcript is published here.
