"""Local request correlation and timing, without storing prompts or bearer tokens."""

import logging
import math
import statistics
from contextvars import ContextVar
from datetime import UTC, datetime
from uuid import uuid4

from app.storage import SQLiteStore

request_id = ContextVar("request_id", default=None)


def new_request_id():
    return request_id.get() or uuid4().hex


def record_request(settings, identifier, actor, operation, status, total_ms, timings=None):
    timings = timings or {}
    try:
        with SQLiteStore(settings.db_path).connection(write=True) as connection:
            connection.execute(
                """INSERT INTO request_metrics(timestamp, request_id, user_email, operation,
                    status, total_ms, retrieval_ms, generation_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (datetime.now(UTC).isoformat(), identifier, actor.email if actor else None,
                 operation, str(status), total_ms, timings.get("retrieval_ms", 0),
                 timings.get("generation_ms", 0)),
            )
    except Exception:
        logging.getLogger(__name__).warning("Request timing could not be saved.")


def performance_summary(settings):
    with SQLiteStore(settings.db_path).connection() as connection:
        rows = connection.execute(
            "SELECT operation, status, total_ms FROM request_metrics ORDER BY id DESC LIMIT 10000"
        ).fetchall()
    grouped = {}
    for row in rows:
        grouped.setdefault(row["operation"], []).append(row)
    result = []
    for operation, events in sorted(grouped.items()):
        values = sorted(row["total_ms"] for row in events)
        failures = sum(row["status"] == "error" or row["status"].startswith("5") for row in events)
        result.append({
            "operation": operation, "requests": len(events),
            "p50_ms": statistics.median(values),
            "p95_ms": values[max(0, math.ceil(len(values)*0.95)-1)],
            "failures": failures, "failure_rate": failures / len(events),
        })
    return result
