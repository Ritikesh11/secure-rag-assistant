"""Opaque, revocable bearer sessions; only token hashes are persisted."""

import hashlib
import secrets
import time

from app.rbac import records_to_profiles
from app.storage import SQLiteStore


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def current_actor(connection, actor):
    row = connection.execute("SELECT * FROM users WHERE email=?", (actor.email,)).fetchone()
    if not row or not row["active"] or row["auth_version"] != actor.auth_version or row["role"] != actor.role:
        raise PermissionError("Session expired. Sign in again.")
    departments = tuple(r[0] for r in connection.execute(
        "SELECT department FROM user_departments WHERE user_email=? ORDER BY position", (actor.email,)
    ))
    if departments != actor.departments:
        raise PermissionError("Session expired. Sign in again.")


def issue_session(settings, actor):
    token = secrets.token_urlsafe(32)
    with SQLiteStore(settings.db_path).connection(write=True) as connection:
        current_actor(connection, actor)
        connection.execute("DELETE FROM api_sessions WHERE expires_at <= ?", (time.time(),))
        connection.execute("INSERT INTO api_sessions VALUES (?, ?, ?, ?)", (
            token_digest(token), actor.email, actor.auth_version, time.time()+settings.api_session_seconds
        ))
    return token


def resolve_session(settings, token):
    store = SQLiteStore(settings.db_path)
    with store.connection() as connection:
        session = connection.execute(
            "SELECT * FROM api_sessions WHERE token_hash=? AND expires_at>?",
            (token_digest(token), time.time()),
        ).fetchone()
        if not session:
            return None
        actor = records_to_profiles(store._load_users(connection)).get(session["user_email"])
        if actor and actor.active and actor.auth_version == session["auth_version"]:
            return actor
    return None


def revoke_session(settings, token):
    with SQLiteStore(settings.db_path).connection(write=True) as connection:
        connection.execute("DELETE FROM api_sessions WHERE token_hash=?", (token_digest(token),))


def allow_request(settings, bucket, limit, now=None):
    window = int((time.time() if now is None else now) // 60)
    bucket = token_digest(bucket)
    with SQLiteStore(settings.db_path).connection(write=True) as connection:
        connection.execute("DELETE FROM rate_windows WHERE window < ?", (window-1,))
        count = connection.execute(
            "SELECT count FROM rate_windows WHERE bucket=? AND window=?", (bucket, window)
        ).fetchone()
        if count and count[0] >= limit:
            return False
        connection.execute(
            "INSERT INTO rate_windows VALUES (?, ?, 1) ON CONFLICT(bucket, window) DO UPDATE SET count=count+1",
            (bucket, window),
        )
    return True
