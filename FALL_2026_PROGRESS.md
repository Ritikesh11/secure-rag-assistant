# Fall 2026 progress: Internal RAG Chatbot

Prepared December 9, 2026, for the December 10 meeting. This continues the
May 6 progress report and the GitHub baseline `edd5c6f` from May 31.
All company data is synthetic. Out-of-pocket spending in this upgrade: **$0**.

## Baseline and preservation

The local repository was clean and matched remote `main` at `edd5c6f` (four
commits). The original working files, local data, environment and personal
documents were preserved in a private ignored archive under `.local/backups/`.
The existing virtualenv was retained. Work is on `codex/fall-2026-upgrades`;
remote `main` was not replaced or force-pushed. The submitted university report
was read for scope and was not copied into the public repository or image.

Before modifications, 36 tests passed. The old 12-question heuristic eval passed
with lexical proxies of 0.958 faithfulness and 1.000 precision/recall/correctness.
Those are **not genuine Ragas judge scores**. Live checks failed because the
configured Groq key expired. See [baseline evidence](docs/BASELINE_2026_12_09.md).

## May-to-Fall comparison

| Area | Spring / restored baseline | Fall implementation |
| --- | --- | --- |
| Synthetic corpus | 17 Markdown files | 36 files: 34 Markdown, two two-page PDFs |
| Index | 17 order-dependent chunks | 38 page-aware chunks with stable path/page/content identities |
| Uploads | Same filenames could overwrite; full uploads directory indexed | Content duplicate detection, collision refusal, validation, per-file indexing and rollback |
| PDF citations | Pages concatenated | One-based pages preserved through chunks, Chroma, retrieval, answer and preview |
| Passwords | Unsalted SHA-256 and plaintext hints | Salted PBKDF2-SHA256, 600,000 iterations; legacy login migration; no stored new plaintext |
| Admin boundary | Executives could mutate users/documents | Only active admins mutate/reset/export; executives retain broad read/monitoring access |
| Reset workflow | Generic user-edit password field | Dedicated reset form, admin reauthentication, no profile overwrite, session invalidation |
| Profile | Plain role/department text | Escaped profile content, readable role label and department badges |
| Monitoring | Recent 200-row totals used for daily alerts | All-row Eastern-day aggregation; daily requests, tokens, estimated cost, users and feedback |
| Log export | No dedicated exports | Admin CSV downloads; formula neutralization |
| Answer source | API failures interrupted chat; fallback indistinguishable | Live/extractive/fallback mode labels and zero local API token usage |
| Tests | 36 passing | 65 passing in the recorded local run |
| Behavior dataset | 12 authorized Q&A cases | 52 cases covering answers, access denials, injection, abstention, PDFs, greetings and typos |
| Real judge | Fragile optional Ragas with heuristic score substitution | Four-case real-judge entrypoint; incomplete results remain incomplete |
| Container | Whole-directory COPY; no ignore/health/init | Allowlisted build, CPU wheels, version constraints, non-root user, baked model, startup initialization and HTTP health |
| Cloud | Potentially billable ACR Basic commands | Consumption 0..1 template, free-registry guidance, read-only spending-limit check, tested local Docker alternative |

## Status of the nine proposed upgrades

- [x] **1. More documents:** 36 useful synthetic documents across all departments,
  including company-wide policies and PDF fixtures.
- [x] **2. Upload workflow:** byte-content hashing, no overwrite, filename/size/
  UTF-8/PDF validation, per-document indexing, safe messages and rollback.
- [x] **3. PDF citations:** two multi-page fixtures; page metadata preserved and
  tested. Finance PDF retrieval remains denied to marketing.
- [x] **4. Profile card:** role labels, department badges, escaped content and
  wrapping; existing Streamlit frontend retained.
- [x] **5. Admin password reset:** dedicated UI; current admin password required;
  profile fields preserved; old password rejected and sessions invalidated.
- [x] **6. Monitoring charts:** requests, actual reported API tokens, estimated
  list-price costs, active users and feedback by Eastern calendar day. These
  are not actual billing charges. Legacy mode is explicitly unknown.
- [ ] **7. Expanded evaluations:** implementation and deterministic execution
  complete (52/52); 65 tests and 15/15 original behavior checks pass. The
  genuine four-question Ragas run is **blocked by the expired Groq key**.
  Its report records `incomplete`, HTTP 401 and no scores. No substitute score
  is presented as an LLM result.
- [x] **8. Admin log exports:** audit, usage and feedback CSVs, with independent
  backend authorization checks and spreadsheet-formula neutralization.
- [x] **9. Deployment preparation and permitted fallback:** ARM64 and AMD64
  builds/startup/health and citation/RBAC smoke checks performed locally.
  Azure configuration/documentation is prepared; **Azure was not deployed**.
  No Azure account or protected Students subscription exists. The local Docker
  option satisfies the zero-cost fallback, with storage limitations documented.

## Evaluation evidence

| Check | Actual result | Evidence |
| --- | --- | --- |
| Original baseline tests | 36 passed | Baseline record |
| Upgraded local tests | 65 passed | `pytest tests -q` |
| Clean native Linux container tests | 65 passed | Same suite against the image's pinned dependencies |
| Expanded deterministic evaluation | 52/52 passed | `evals/results/deterministic.json` |
| Original behavior checks, extractive mode | 15/15 passed | Local ignored `evals/chatbot_quality_report.md` |
| Genuine Ragas judge | Incomplete: Groq HTTP 401 | `evals/results/ragas.json` |
| Pinned Ragas imports/metric constructors | Passed without network | Local constructor check; not a judge evaluation |
| Local dependencies | `pip check` passed | Local environment and tested container |
| Native ARM64 Docker | Build, HTTP health, PDF page and denied-access smoke checks passed | Local Docker engine |
| Azure-compatible AMD64 Docker | Build, startup, HTTP health and citation/RBAC smoke checks passed under emulation | Local Docker engine |
| Private files in image | Non-root verified; `.env`, `.git`, `.venv`, personal docs and host logs absent | Container filesystem check |
| Remote CI for Fall changes | Not run; changes are local | No new remote workflow result claimed |
| Azure/Community Cloud deployment | Not performed | No account/authorization/resource created |

The deterministic checks use real MiniLM/Chroma retrieval with extractive
generation through the app's `ask` path. They verify expected snippets, source
titles, PDF pages, denied context and response behavior. They do not establish
general semantic accuracy, resistance to every prompt injection, or production
security. Negative tests verify that incorrect pages, missing answer text and
leaked context cause evaluation failures.

The full 52-case suite also passed inside the clean ARM64 Linux container.
Both final images match hashes of all 53 reviewed application/sample files.
Acceptance JSONs in `evals/results/container-arm64.json` and
`evals/results/container-amd64.json` record 38 chunks, duplicate-upload handling,
idempotent indexing, PDF page accuracy and denied access. Emulated AMD64 startup
was slower; an initial readiness check ran too early and was rerun after adding
a bounded readiness wait. The final check passed; that initial failure is not
presented as an application or cloud success.

## Security and reliability work

User storage no longer persists password hints. Legacy SHA-256 records are
accepted only for migration and rehashed after a successful login. File writes
are atomic with restrictive permissions. Demo accounts are seeded only with
`DEMO_MODE=true`; otherwise an initial admin requires runtime bootstrap secrets.
Employees cannot gain executive rights by an `all` department assignment.
Executives no longer inherit administrator mutation privileges. The last active
admin cannot be deactivated accidentally.

Index synchronization keys are independent of file enumeration order. Repeated
ingestion preserves chunk identities; edits remove stale chunks; deleted files
are removed only from their indexed root. PDF pages are chunked individually.
New uploads cannot replace existing filenames or reuse duplicate bytes under
another name. On an indexing error, only the new file/chunks are rolled back.

The LLM receives redacted question/context and no user email. API failures lead
to labeled local extraction. Successful but empty API responses retain their
reported token/cost estimate even when the visible answer falls back locally.
Usage/audit/feedback question text is PII-redacted; identity columns remain
restricted administrative data. Chat feedback/download controls survive reruns.

## Cost and deployment decisions

Groq Free plan confirmed by the owner. Current public docs list GPT-OSS 20B and
120B on Free; the default changed to `openai/gpt-oss-20b`. Account-specific
availability/live generation is unverified until the key is replaced locally.
Public list-price estimates were refreshed from Groq's model page; Free-account
estimated values are not charges.

Free Colima/Docker tools were installed and a local VM was used. No image was
published. Builds target Apple Silicon `linux/arm64` and Azure `linux/amd64`.
The container build context excludes secrets, university documents, local data
and environments. The image runs as UID 10001 and initializes fixtures without
paid services. Its HTTP health check does not imply that Groq credentials work.

Azure preparation removes the old paid-registry path. A public GHCR registry is
the suggested future registry. Container Apps Consumption, scale-to-zero and a
single maximum replica reduce usage, but are not a spending guarantee; verified
student credit/spending protection is a prerequisite. See the deployment guide
for details and sources. No paid subscription or resource was enabled.

## Genuine remaining limitations

- A fresh Groq Free key is required to complete live generation and the real
  Ragas run. Rate limits can still cause incomplete judge results.
- Azure has no account/subscription yet; the cloud template has not been
  validated against an Azure account. Local Docker is the demonstrated fallback.
- Tests and data are synthetic and small. A 52/52 regression pass is not a
  measure of general factual accuracy or a security certification.
- Rule-based scope/injection checks and regex PII detection are incomplete.
  Production authentication still needs rate limiting and a dedicated identity
  provider. No enterprise SSO claim is made.
- Scanned/encrypted PDFs need preprocessing. Citation metadata identifies the
  retrieved page; it does not prove the model's every claim is correct.
- Extractive answers can miss paraphrases and may include an extra matching
  sentence. Multi-turn semantic memory is not implemented.
- JSON user storage, CSV logs and upload duplicate scans are intended for a
  small single-instance demonstration. Concurrent administrative writes are
  not a transactional multi-user database; large workloads need further work.
- Container/cloud storage is ephemeral. Recreating a container without a volume
  loses uploads, user edits/password resets, Chroma state and CSV logs. Bundled
  samples can be rebuilt; unsaved runtime changes cannot.
- Versions and base image are pinned for repeatability, not automatically
  security-audited. Embedding weights are cached in the built image; remote
  artifact hosting and a future fresh build still depend on upstream services.

## Continue and demonstrate

Use [the short demo guide](docs/PROFESSOR_DEMO.md). After replacing the key
locally, run `RAGAS_EVAL_LIMIT=1 python evals/run_ragas.py` first, then the default
four-case subset if quota permits. Review the resulting status and scores before
updating this record. Keep heuristic, judge and human-review results distinct.
