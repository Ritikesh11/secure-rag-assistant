# Local HTTP API

FastAPI exposes the same application services used directly by Streamlit. Running
the API is optional; the existing Streamlit workflow still works without it.
No cloud account or paid API is needed in extractive mode.

## Start

Use the existing environment and private configuration. Do not overwrite `.env`:

```bash
source .venv/bin/activate
python -m app.bootstrap --index
ANSWER_MODE=extractive uvicorn app.api:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Interactive documentation: <http://127.0.0.1:8000/docs>. The OpenAPI schema is at
`/openapi.json`. Swagger's browser assets use a CDN; the API itself can run offline
once dependencies and embedding weights are present.

## Authentication

`POST /auth/login` accepts JSON with `email` and `password`. It returns an opaque
bearer token, lifetime and the current profile. Use the synthetic credentials only
with an explicitly enabled local demo, never with real/private publicly hosted data.

In Swagger, call login, then paste the returned token into **Authorize**. Never
paste a real token into source code, screenshots, issues, reports or chat.

Other routes accept `Authorization: Bearer <token>`. Tokens expire after one hour
by default; only SHA-256 digests are stored. Logout removes the session. Role,
department, active-status and password changes are checked against current SQL
records, so stale tokens cannot retain access. Roles supplied in login/question
payloads are rejected, not trusted. No JWT signing secret or external IdP is required.

Examples of non-secret request bodies:

```json
{"question": "What is the remote work policy?"}
```

Continue a saved chat by supplying the `conversation_id` from its earlier answer.
The server loads and reauthorizes that owner's history, resolves short follow-ups,
and retrieves current authorized context again. Client-supplied history, roles or
department claims are not accepted. Live generation can include at most six recent
redacted messages (1,200 characters each) for references, never as factual evidence.
The latest retrieved context remains the source of facts.

Responses include `response_type` (`answer`, `clarification`, `blocked`, `smalltalk`
or `documents`) and `options` (display labels, when a choice is offered). A
local clarification has mode `no_generation`. A live model can also return
a follow-up instead of an answer. For example,
ask `marketing budget`, then send `spending` with the returned `conversation_id`.
Full behavior and limits: [conversational chat](CONVERSATIONAL_CHAT.md).

`planning` is server-owned and empty when no extra route is required. It can
include `status`, `action`, `retrieval_query` and a bounded error code. A
local search can precede a live answer. `mode=local_calculation` identifies
computed comparisons with two source quotes and `evidence_status=calculated`.
The API asks clients not to cache responses. Do not include sensitive search
terms in URLs: access logs outside the application may record query strings.

Evidence-enabled answers also return an `evidence` array of claim/source-ID/quote,
title, version and page records. Each returned source includes its matching
`evidence_id`. Quotes are checked against supplied context, not a semantic judge.
Daily model exhaustion returns a local answer with mode `quota_fallback`; shared
chat throttling returns HTTP 429 and `Retry-After: 60`.

Negative feedback accepts an optional `reason` (at most 1,000 characters).
`PUT /conversations/{id}/turns/{turn}/feedback/reason` updates only the owner's
feedback. Admins can `GET /admin/reviews`, `PATCH /admin/reviews/{id}` with
`status`/`notes`, and `GET /admin/reviews/{id}/regression` to export a private
candidate with a deliberately empty expected answer. Resolving requires a note.
Executives cannot manage this queue. Review export is not automatic training.

Admin document upload accepts optional `version_metadata` as a JSON form field.
Its fields are documented in [quality upgrades](QUALITY_UPGRADES.md); it cannot
change department/classification. New version files never overwrite old files.

`GET /documents?as_of=2025-06-01` lists the effective historical versions.
Use the same `as_of` query parameter on `GET /documents/{id}` to download one.
Without a date, these routes expose only current eligible documents. Dates are
validated; a historical date does not bypass current RBAC or session revocation,
and drafts never become downloadable through these routes.

## Routes

| Route | Access | Purpose |
| --- | --- | --- |
| `GET /health` | Public | Liveness without private diagnostic data |
| `GET /health/ready` | Signed in | SQLite/index readiness, no live LLM call |
| `POST /auth/login` | Public, limited | Exchange credentials for a bearer session |
| `POST /auth/logout` | Signed in | Revoke that session |
| `GET /me` | Signed in | Current profile without password hashes |
| `POST /questions` | Signed in | Authorized answer, citations, timings and saved turn IDs |
| `GET /documents` | Signed in | Authorized document metadata |
| `GET /documents/{id}` | Signed in | Download after fresh path/permission checks |
| `GET /conversations?q=...` | Owner | Literal substring in titles, questions or answers (optional, 200 characters) |
| `GET /conversations/{id}/transcript` | Owner | Plain text with titles/pages, no raw chunks, paths or usage metadata |
| `GET /conversations/{id}` | Owner | Reauthorize and load saved turns |
| `DELETE /conversations/{id}` | Owner | Delete chat and its turns |
| `POST /conversations/{id}/turns/{turn}/feedback` | Owner | One atomic rating per turn |
| `GET /admin/users` | Admin | Profiles without password hashes |
| `PUT /admin/users` | Admin | Create/update through transactional user management |
| `DELETE /admin/users/{email}` | Admin | Deactivate, keeping last-admin protection |
| `POST /admin/users/{email}/password` | Admin + reauthentication | Reset without overwriting profile |
| `POST /admin/documents` | Admin | Multipart `file`, `department`, `classification` |
| `GET /admin/logs/{kind}` | Admin | Formula-safe audit/usage/feedback CSV |
| `GET /monitoring/performance` | Admin/executive | Aggregate local latency/failure statistics |
| `GET /monitoring/quality` | Admin/executive | Saved turn outcomes and lifetime planner usage counters |

Unknown and unauthorized document/conversation IDs both return 404. Validation
errors do not echo submitted passwords. Unexpected errors return a generic 500.
`X-Request-ID` correlates the HTTP request and RAG trace without storing the prompt
or token in the timing table. Questions/answers still follow existing redacted
audit, feedback and owner-history policies.

## Limits And Scope

Defaults are 10 login attempts per minute per peer IP and 60 authenticated requests
per minute per user. SQLite transactions make counters consistent across local
processes; fixed-minute windows can allow a burst around a boundary. 429 responses
include `Retry-After: 60`. Peer IP ignores forwarded headers under the documented
server command; change proxy trust only with a correctly configured trusted proxy.

Body buffering is capped at 11 MiB, with a stricter 10 MiB document-file limit.
Questions are limited to 2,000 characters. Existing PDF limits and upload collision,
duplicate and rollback rules still apply. TLS, distributed limits, enterprise SSO
and multi-host scale are not claimed. Keep the service on loopback for local use.

Both interfaces may use the same `DATABASE_PATH`, `CHROMA_DIR` and document roots.
Use separate paths for isolated demos. API startup initializes/migrates accounts;
explicit bootstrap builds the vector and keyword indexes. `/health/ready` returns
503 when no index is available instead of pretending that retrieval is ready.

References: [FastAPI](https://fastapi.tiangolo.com/features/),
[bearer authentication](https://fastapi.tiangolo.com/tutorial/security/first-steps/).
