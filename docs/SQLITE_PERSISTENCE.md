# SQLite persistence

This portfolio upgrade follows the submitted school version. The school report,
Fall evidence, source documents and vector collection are not rewritten by it.
Python's built-in `sqlite3` driver supplies the database; no ORM, external server
or additional package is required.

## Runtime and schema

Users and operational events are now read and written in one SQLite database per
runtime. `DATABASE_PATH` selects it explicitly. If unset, the default is
`assistant.sqlite3` beside the configured `USER_STORE_PATH`, usually
`.runtime/assistant.sqlite3`. This keeps the existing isolated preview independent
when it uses `.local/ui-preview/users.json` as its legacy user source.

| Table | Responsibility |
| --- | --- |
| `users` | Email primary key, profile, role, active status, password hash and authentication version |
| `user_departments` | Ordered department assignments with a foreign key to the user |
| `usage_events` | Reported tokens, estimated cost, model, answer mode and question |
| `audit_events` | Request status, user, role, source counts and source references |
| `feedback_events` | Question, answer and user rating |
| `legacy_imports` | Source path, digest, imported count, import time and backup location |
| `app_metadata` | Initialization markers, including intentionally empty user stores |

The initial SQLite release used schema version 1. Portfolio upgrades migrate it
transactionally through version 2 (FTS5), 3 (API sessions, request limits and timings)
and 4 (conversations and turns), without replacing existing users/events.
Version 5 adds `conversation_turns.dialogue_json` for clarification choices and
resolved query state. Existing turns receive `{}`; their original columns are
unchanged. The migration test compares every pre-existing table value before
and after this upgrade. Old source-backed turns can still anchor follow-ups.

Version 6 adds `generation_quotas` and `answer_reviews`; no legacy account, event,
conversation or turn columns are rewritten. Reservations count attempts before
calling Groq, including provider failures, against user and global limits in one
transaction. Days use America/New_York. Old feedback logs remain intact; only new
negative turn feedback creates a review item because old logs cannot be reliably
matched to a unique saved turn. Evidence is stored in the existing usage JSON.
The database has an application identifier and schema version. Unrelated or
newer databases are rejected rather than modified. Role/status/version constraints,
unique keys and foreign keys protect the relational structure. Values use SQL
parameters; table names come only from the fixed log-type allowlist.

Connections are short-lived, with a 15-second lock timeout. Account edits and
imports use `BEGIN IMMEDIATE` transactions. A role edit and password reset cannot
silently replace each other's work, and last-admin checks execute under the same
write lock as the change. Current administrator status and authentication version
are checked again inside the transaction. A legacy hash upgrade uses a conditional
update so it cannot overwrite a newer password reset.

SQLite's default rollback journal is retained; WAL is not enabled by this upgrade.
This is single-host storage, not an assertion of unlimited write concurrency.

## Import existing data

Stop older app versions that may still write JSON or CSV before upgrading.
Confirm these paths in local configuration:

```dotenv
USER_STORE_PATH=./.runtime/users.json
USAGE_LOG_PATH=./logs/usage.csv
AUDIT_LOG_PATH=./logs/audit.csv
FEEDBACK_LOG_PATH=./logs/feedback.csv
# Optional; otherwise inferred beside USER_STORE_PATH:
DATABASE_PATH=./.runtime/assistant.sqlite3
```

Do not replace `.env` with the example when a private configuration already exists.
Do not combine unrelated user stores into an existing database. Use a distinct
`DATABASE_PATH` for another runtime.

```bash
source .venv/bin/activate
python -m app.migrate
```

Startup/bootstrap performs the same one-time import automatically. The explicit
CLI is useful for checking the counts before launching the interface. Sources
are snapshotted in a private `legacy-backups/import-*` directory beside the
database. JSON/CSV source bytes are not changed or deleted. Password hashes,
roles, departments, profile fields, active state and authentication versions are
preserved. Plaintext password/hint fields are deliberately excluded from SQLite.
An intentionally empty legacy user store remains empty rather than being seeded
with demo credentials.

CSV row order and legitimate repeated rows are preserved. Event payloads retain
the original string values and extra columns, while native typed columns support
SQL queries. Invalid legacy numeric values become NULL only in their typed
projection; their original text remains in the payload/export. Historical usage
without a mode gets `legacy_unknown`, never an invented live-generation label.
Logs do not reference the current users table by foreign key: historical events
must survive account removal or changes.

All pending imports commit together or roll back. Malformed inputs and conflicting
SQLite accounts cause a refusal instead of overwriting data. Source fingerprints
and row positions make repeated or concurrent migration idempotent. Subsequent
startup does not reapply old sources over current SQLite state. The explicit CLI
also checks already imported files for changed bytes and refuses automatic reimport
when they differ. Moving the project folder does not turn the same legacy log
kind into a new import. Each runtime imports one source per kind; select a separate
database for another legacy dataset. Old CSVs are historical snapshots, not live mirrors.

## Back up and restore

```bash
python -m app.migrate --backup-db .local/backups/assistant-snapshot.sqlite3
```

This uses SQLite's online backup API and refuses to overwrite a destination. It
works with existing database writes, rather than blindly copying an active file.
To restore, stop the app, keep the current database, and select the snapshot as a
new `DATABASE_PATH` (or copy it to a fresh private path). Verify login and counts
before returning to regular use. Never replace the only copy of your current data.

On an explicitly enabled fresh demo, bootstrap seeds synthetic accounts only when
there is no initialized user store. Existing imported credentials are not reset
to public demo passwords. Outside demo mode, the initial administrator still
requires runtime bootstrap configuration.

## Monitoring and CSV exports

The existing monitoring views read SQLite event rows. Daily Eastern-calendar
aggregation, estimated-cost labeling and PII redaction for new events are retained.
Admin-only CSV exports include the union of event columns and neutralize spreadsheet
formulas without changing stored data. Executives can monitor but cannot export
or mutate users. Chroma remains the document vector database; SQLite does not
replace embedding search.

Example local queries for the file owner, not an exposed SQL endpoint:

```sql
SELECT u.email, u.role, GROUP_CONCAT(d.department, ', ') AS departments
FROM users AS u
JOIN user_departments AS d ON d.user_email = u.email
WHERE u.active = 1
GROUP BY u.email, u.role;

SELECT user_email, COUNT(*) AS requests
FROM audit_events
GROUP BY user_email
ORDER BY requests DESC;

SELECT mode, SUM(prompt_tokens + completion_tokens) AS reported_tokens,
       SUM(total_cost_usd) AS estimated_cost_usd
FROM usage_events
GROUP BY mode;
```

Only interpret token totals according to the recorded answer mode. Legacy unknown
usage and a model list-price estimate are not proof of a live request or a charge.

## Verification and scope

The final integrated local run passed 127 tests (82 existing and 45 new), the
52-case deterministic suite, and the original 15 behavior checks. Added coverage
includes source preservation, exact duplicate log rows, malformed imports,
atomic rollback, repeat migration, concurrent inserts/account changes, last-admin
protection, password/session behavior, backup restoration, CSV permissions and UI
views. Review added zero-row/invalid log-limit cases and public-file scanner tests.
The scanner now checks additional API-key formats and nested secret files, and
runs in CI. These are local results, not a live LLM-judge run; GitHub CI results
are reported separately.

The final ARM64 image also passed the offline container smoke suite and a restart
check: all seven seeded account records/password hashes and the recorded log
counts were unchanged after restart. The new image runs non-root and the checks
confirmed no legacy JSON/CSV mirror writes. The older demo images/containers were
kept untouched; AMD64 was not rebuilt for this increment.

The actual configured local migration preserved 7 users, 137 usage events and 224
audit events. The independent preview preserved 8 users, 9 usage events, 12 audit
events and 1 feedback event. Every original file was compared by digest, every
stored account by effective fields and password hash, and every legacy log cell
against its SQL payload. Private backups and verification records remain ignored
under `.local/backups/sqlite-2026-12-18/`; they are not public test fixtures.

```bash
pytest tests -q
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python evals/run_regression.py --output .local/evidence/sqlite/deterministic.json
```

The new database files, journals and source-backup directories are ignored by Git
and rejected by the public-file checker. The Docker build allowlist excludes
runtime databases and backups. Container configuration uses
`DATABASE_PATH=/data/assistant.sqlite3`; retain `/data` on a local volume for
durable container state. Existing stopped demo containers are not recreated or
silently upgraded: keep their original `/data` before migrating it to a new image.

SQLite contains private account hashes and operational identity data. File mode
0600 limits local access; it is not database encryption. SQLite also does not make
ephemeral cloud storage durable. Do not put this database on an arbitrary network
share or claim multi-replica readiness; a shared client/server database is a
separate architectural step.

Saved chat history is private owner-scoped state, not another legacy import.
Passwords, bearer tokens and role claims are never accepted as conversation
content metadata. Source files are checked by current authorization and digest
before old answers are shown. Changes to a user's role/departments hide chats
from the old permission scope; a password reset alone does not delete history.
See [portfolio upgrades](PORTFOLIO_UPGRADES.md) for the later verification results.

References: [Python sqlite3](https://docs.python.org/3.13/library/sqlite3.html),
[SQLite transactions](https://www.sqlite.org/lang_transaction.html), and
[SQLite deployment considerations](https://www.sqlite.org/whentouse.html).
