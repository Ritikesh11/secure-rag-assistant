"""Local relational persistence. Connections are short-lived; writes are serialized."""

import json
import math
import os
import sqlite3
from contextlib import closing, contextmanager
from copy import deepcopy
from pathlib import Path

SCHEMA_VERSION = 6
APPLICATION_ID = int.from_bytes(b"SRAG", "big")
LOG_FIELDS = {
    "usage": (
        "timestamp",
        "user_email",
        "model",
        "prompt_tokens",
        "completion_tokens",
        "total_cost_usd",
        "question",
        "mode",
        "error_code",
    ),
    "audit": (
        "timestamp",
        "user_email",
        "role",
        "departments",
        "question",
        "status",
        "source_count",
        "denied_source_count",
        "blocked_reason",
        "sources",
    ),
    "feedback": ("timestamp", "user_email", "question", "answer", "rating"),
}
LOG_NUMBERS = {
    "prompt_tokens": "INTEGER",
    "completion_tokens": "INTEGER",
    "total_cost_usd": "REAL",
    "source_count": "INTEGER",
    "denied_source_count": "INTEGER",
}
USER_FIELDS = {
    "email",
    "display_name",
    "title",
    "role",
    "active",
    "auth_version",
    "password_hash",
    "departments",
}
UNSAFE_USER_FIELDS = {"password_hint", "password", "plain_password", "demo_password"}


def normalize_user(key: str, record: dict) -> dict:
    from app.rbac import KNOWN_DEPARTMENTS

    if not isinstance(key, str) or not isinstance(record, dict):
        raise ValueError("Invalid user record.")
    email = key.strip().lower()
    if not email or str(record.get("email", key)).strip().lower() != email:
        raise ValueError("User email and record key must match.")
    role = record.get("role")
    departments = record.get("departments", [])
    version = record.get("auth_version", 0)
    if role not in {"employee", "admin", "executive"}:
        raise ValueError("Invalid stored user role.")
    if (
        not isinstance(departments, (list, tuple))
        or not departments
        or any(not isinstance(d, str) for d in departments)
        or set(departments) - (KNOWN_DEPARTMENTS | {"all"})
        or (role == "employee" and "all" in departments)
    ):
        raise ValueError("Invalid stored user departments.")
    if not isinstance(version, int) or isinstance(version, bool) or version < 0:
        raise ValueError("Invalid authentication version.")
    if not isinstance(record.get("active", True), bool):
        raise ValueError("Invalid account status.")
    if not isinstance(record.get("password_hash"), str) or not record["password_hash"]:
        raise ValueError("A stored password hash is required.")
    result = {k: v for k, v in record.items() if k not in UNSAFE_USER_FIELDS}
    result.update(
        email=email,
        role=role,
        departments=list(dict.fromkeys(departments)),
        display_name=str(record.get("display_name", "")),
        title=str(record.get("title", "")),
        active=record.get("active", True),
        auth_version=version,
    )
    return result


class SQLiteStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self.connection() as connection:
            self._initialize(connection)
        os.chmod(self.path, 0o600)

    @contextmanager
    def connection(self, *, write=False):
        connection = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self, connection):
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        if version == SCHEMA_VERSION and app_id == APPLICATION_ID:
            return
        if app_id == APPLICATION_ID and 1 <= version < SCHEMA_VERSION:
            connection.execute("ROLLBACK")
            connection.execute("BEGIN IMMEDIATE")
            self._upgrade(connection)
            return
        if (
            version
            or app_id
            or connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone()
        ):
            raise ValueError("Unsupported or unrelated SQLite database; no data was changed.")
        # DDL is transactional too; avoid executescript's implicit commit.
        connection.execute("ROLLBACK")
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID:
            if 1 <= connection.execute("PRAGMA user_version").fetchone()[0] <= SCHEMA_VERSION:
                self._upgrade(connection)
                return
            raise ValueError("Unsupported database schema version.")
        connection.execute("""CREATE TABLE app_metadata (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""")
        connection.execute("""CREATE TABLE users (
            email TEXT PRIMARY KEY, display_name TEXT NOT NULL, title TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('employee', 'admin', 'executive')),
            active INTEGER NOT NULL CHECK(active IN (0, 1)),
            auth_version INTEGER NOT NULL CHECK(auth_version >= 0),
            password_hash TEXT NOT NULL, extras_json TEXT NOT NULL DEFAULT '{}'
        )""")
        connection.execute("""CREATE TABLE user_departments (
            user_email TEXT NOT NULL REFERENCES users(email) ON DELETE CASCADE,
            department TEXT NOT NULL, position INTEGER NOT NULL,
            PRIMARY KEY(user_email, department), UNIQUE(user_email, position)
        )""")
        connection.execute("""CREATE TABLE legacy_imports (
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, source TEXT NOT NULL,
            sha256 TEXT NOT NULL, row_count INTEGER NOT NULL,
            imported_at TEXT NOT NULL, backup_path TEXT NOT NULL,
            UNIQUE(kind, source)
        )""")
        for kind, fields in LOG_FIELDS.items():
            columns = ", ".join(f"{field} {LOG_NUMBERS.get(field, 'TEXT')}" for field in fields)
            connection.execute(f"""CREATE TABLE {kind}_events (
                id INTEGER PRIMARY KEY, {columns}, payload_json TEXT NOT NULL,
                import_id INTEGER REFERENCES legacy_imports(id), legacy_row INTEGER,
                UNIQUE(import_id, legacy_row)
            )""")
            connection.execute(f"CREATE INDEX idx_{kind}_timestamp ON {kind}_events(timestamp)")
            connection.execute(f"CREATE INDEX idx_{kind}_user ON {kind}_events(user_email)")
        connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        connection.execute("PRAGMA user_version = 1")
        self._upgrade(connection)

    def _upgrade(self, connection):
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if not 1 <= version <= SCHEMA_VERSION:
            raise ValueError("Unsupported database schema version.")
        if version < 2:
            connection.execute("""CREATE VIRTUAL TABLE search_chunks USING fts5(
                chunk_id UNINDEXED, source UNINDEXED, department UNINDEXED,
                classification UNINDEXED, page UNINDEXED, index_root UNINDEXED,
                content_hash UNINDEXED, title, text
            )""")
        if version < 3:
            connection.execute("""CREATE TABLE api_sessions (
                token_hash TEXT PRIMARY KEY, user_email TEXT NOT NULL REFERENCES users(email)
                ON DELETE CASCADE, auth_version INTEGER NOT NULL, expires_at REAL NOT NULL
            )""")
            connection.execute("""CREATE TABLE rate_windows (
                bucket TEXT NOT NULL, window INTEGER NOT NULL, count INTEGER NOT NULL,
                PRIMARY KEY(bucket, window)
            )""")
            connection.execute("""CREATE TABLE request_metrics (
                id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, request_id TEXT NOT NULL,
                user_email TEXT, operation TEXT NOT NULL, status TEXT NOT NULL,
                total_ms REAL NOT NULL, retrieval_ms REAL NOT NULL DEFAULT 0,
                generation_ms REAL NOT NULL DEFAULT 0
            )""")
            connection.execute("CREATE INDEX idx_metrics_timestamp ON request_metrics(timestamp)")
        if version < 4:
            connection.execute("""CREATE TABLE conversations (
                id TEXT PRIMARY KEY, owner_email TEXT NOT NULL REFERENCES users(email)
                ON DELETE CASCADE, acl_digest TEXT NOT NULL, title TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")
            connection.execute("CREATE INDEX idx_conversation_owner ON conversations(owner_email, updated_at)")
            connection.execute("""CREATE TABLE conversation_turns (
                id INTEGER PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id)
                ON DELETE CASCADE, question TEXT NOT NULL, answer TEXT NOT NULL,
                sources_json TEXT NOT NULL, grants_json TEXT NOT NULL, usage_json TEXT NOT NULL,
                listing INTEGER NOT NULL, rated INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL, request_id TEXT NOT NULL
            )""")
            connection.execute("CREATE INDEX idx_turn_conversation ON conversation_turns(conversation_id, id)")
        if version < 5:
            connection.execute("ALTER TABLE conversation_turns ADD COLUMN dialogue_json TEXT NOT NULL DEFAULT '{}'")
        if version < 6:
            connection.execute("""CREATE TABLE generation_quotas (
                bucket TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL CHECK(count >= 0),
                PRIMARY KEY(bucket, day)
            )""")
            connection.execute("""CREATE TABLE answer_reviews (
                id INTEGER PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                turn_id INTEGER NOT NULL UNIQUE REFERENCES conversation_turns(id) ON DELETE CASCADE,
                user_email TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','triaged','resolved')),
                notes TEXT NOT NULL DEFAULT '', reviewed_by TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")
            connection.execute("CREATE INDEX idx_review_status ON answer_reviews(status, updated_at)")
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _load_users(self, connection):
        records = {}
        for row in connection.execute("SELECT * FROM users ORDER BY email"):
            record = json.loads(row["extras_json"])
            record.update({field: row[field] for field in USER_FIELDS - {"departments"}})
            record["active"] = bool(record["active"])
            record["departments"] = []
            records[row["email"]] = record
        for row in connection.execute(
            "SELECT user_email, department FROM user_departments ORDER BY user_email, position"
        ):
            records[row["user_email"]]["departments"].append(row["department"])
        return records

    def load_users(self):
        with self.connection() as connection:
            return self._load_users(connection)

    def users_initialized(self):
        with self.connection() as connection:
            return bool(
                connection.execute(
                    "SELECT 1 FROM app_metadata WHERE key = 'users_initialized'"
                ).fetchone()
            )

    def _write_user(self, connection, record):
        columns = (
            "email",
            "display_name",
            "title",
            "role",
            "active",
            "auth_version",
            "password_hash",
        )
        extras = {k: v for k, v in record.items() if k not in USER_FIELDS}
        connection.execute(
            """INSERT INTO users(email, display_name, title, role, active, auth_version,
                    password_hash, extras_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(email) DO UPDATE SET display_name=excluded.display_name,
                    title=excluded.title, role=excluded.role, active=excluded.active,
                    auth_version=excluded.auth_version, password_hash=excluded.password_hash,
                    extras_json=excluded.extras_json""",
            [record[key] for key in columns] + [json.dumps(extras, allow_nan=False)],
        )
        connection.execute("DELETE FROM user_departments WHERE user_email = ?", (record["email"],))
        connection.executemany(
            "INSERT INTO user_departments(user_email, department, position) VALUES (?, ?, ?)",
            [
                (record["email"], department, position)
                for position, department in enumerate(record["departments"])
            ],
        )

    def _sync_users(self, connection, records, before):
        normalized = {}
        for key, value in records.items():
            record = normalize_user(key, value)
            if record["email"] in normalized:
                raise ValueError("Duplicate normalized user email.")
            normalized[record["email"]] = record
        for email in before.keys() - normalized.keys():
            connection.execute("DELETE FROM users WHERE email = ?", (email,))
        for email, record in normalized.items():
            if before.get(email) != record:
                self._write_user(connection, record)
        connection.execute("INSERT OR IGNORE INTO app_metadata VALUES ('users_initialized', '1')")

    @contextmanager
    def edit_users(self):
        with self.connection(write=True) as connection:
            records = self._load_users(connection)
            before = deepcopy(records)
            yield records
            self._sync_users(connection, records, before)

    def replace_users(self, records):
        with self.connection(write=True) as connection:
            self._sync_users(connection, records, self._load_users(connection))

    def seed_users(self, records):
        with self.connection(write=True) as connection:
            if connection.execute(
                "SELECT 1 FROM app_metadata WHERE key='users_initialized'"
            ).fetchone():
                return False
            self._sync_users(connection, records, {})
            return True

    def upgrade_password_hash(self, email, expected_hash, new_hash):
        with self.connection(write=True) as connection:
            return (
                connection.execute(
                    "UPDATE users SET password_hash = ? WHERE email = ? AND password_hash = ? AND active = 1",
                    (new_hash, email, expected_hash),
                ).rowcount
                == 1
            )

    def _insert_log(self, connection, kind, row, *, import_id=None, legacy_row=None):
        fields = LOG_FIELDS[kind]
        payload = {key: "" if value is None else str(value) for key, value in row.items()}
        if kind == "usage" and "mode" not in payload:
            payload["mode"] = "legacy_unknown"
        values = []
        for field in fields:
            value = payload.get(field, "")
            if field in LOG_NUMBERS:
                try:
                    value = float(value) if LOG_NUMBERS[field] == "REAL" else int(value)
                    if not math.isfinite(value):
                        value = None
                except (ValueError, TypeError, OverflowError):
                    value = None
            values.append(value)
        placeholders = ", ".join("?" for _ in range(len(fields) + 3))
        connection.execute(
            f"INSERT INTO {kind}_events ({', '.join(fields)}, payload_json, import_id, legacy_row) VALUES ({placeholders})",
            values
            + [json.dumps(payload, ensure_ascii=True, allow_nan=False), import_id, legacy_row],
        )

    def append_log(self, kind, row):
        if kind not in LOG_FIELDS:
            raise ValueError("Unknown log type.")
        with self.connection(write=True) as connection:
            self._insert_log(connection, kind, row)

    def read_logs(self, kind, limit=None):
        if kind not in LOG_FIELDS:
            raise ValueError("Unknown log type.")
        if limit is not None and (
            not isinstance(limit, int) or isinstance(limit, bool) or limit < 0
        ):
            raise ValueError("Log limit must be a nonnegative integer.")
        with self.connection() as connection:
            if limit is not None:
                rows = connection.execute(
                    f"SELECT payload_json FROM {kind}_events ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()[::-1]
            else:
                rows = connection.execute(
                    f"SELECT payload_json FROM {kind}_events ORDER BY id"
                ).fetchall()
            return [json.loads(row[0]) for row in rows]

    def counts(self):
        with self.connection() as connection:
            return {
                name: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for name, table in [("users", "users")]
                + [(kind, f"{kind}_events") for kind in LOG_FIELDS]
            }

    def backup(self, destination):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        try:
            with (
                closing(sqlite3.connect(self.path)) as source,
                closing(sqlite3.connect(destination)) as target,
            ):
                source.backup(target)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
