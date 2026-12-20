"""Shared UI/API chat limits and atomic per-user/global live-call reservations."""

import hashlib
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.storage import SQLiteStore


class ChatRateLimited(ValueError):
    pass


def reserve_generation(settings, user, *, now=None, purpose="answer"):
    if purpose not in {"answer", "planner"}:
        raise ValueError("Unknown generation purpose.")
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("Quota time must be timezone-aware.")
    day = current.astimezone(ZoneInfo("America/New_York")).date()
    buckets = [
        (hashlib.sha256(user.email.encode()).hexdigest(), settings.live_generations_per_day),
        ("global", settings.live_generations_global_per_day),
    ]
    if purpose == "planner":
        buckets += [
            ("planner:" + buckets[0][0], settings.planner_calls_per_day),
            ("planner:global", settings.planner_calls_global_per_day),
        ]
    with SQLiteStore(settings.db_path).connection(write=True) as db:
        db.execute(
            "DELETE FROM generation_quotas WHERE day < ?", ((day - timedelta(days=7)).isoformat(),)
        )
        for bucket, limit in buckets:
            row = db.execute(
                "SELECT count FROM generation_quotas WHERE bucket=? AND day=?",
                (bucket, day.isoformat()),
            ).fetchone()
            if (row[0] if row else 0) >= limit:
                return False
        for bucket, _ in buckets:
            db.execute(
                """INSERT INTO generation_quotas VALUES (?, ?, 1)
                ON CONFLICT(bucket,day) DO UPDATE SET count=count+1""",
                (bucket, day.isoformat()),
            )
    return True
