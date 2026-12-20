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


def quality_summary(settings, actor):
    """Aggregate saved outcomes only. Do not return prompts, plans, names, or source text."""
    from app.sessions import current_actor

    with SQLiteStore(settings.db_path).connection() as db:
        current_actor(db, actor)
        if not actor.can_view_monitoring:
            raise PermissionError("Monitoring access required.")
        row = db.execute("""
            WITH turns AS (
                SELECT json_extract(dialogue_json,'$.response_type') AS kind,
                       json_extract(dialogue_json,'$.planning.action') AS action,
                       json_extract(usage_json,'$.mode') AS mode,
                       json_extract(usage_json,'$.evidence_status') AS evidence
                FROM conversation_turns
            )
            SELECT count(*) AS saved_turns,
                   count(*) FILTER (WHERE kind='answer') AS answers,
                   count(*) FILTER (WHERE kind='clarification') AS clarifications,
                   count(*) FILTER (WHERE kind='documents') AS file_requests,
                   count(*) FILTER (WHERE kind='blocked') AS blocked,
                   count(*) FILTER (WHERE action='compare') AS comparisons,
                   count(*) FILTER (WHERE action='local_search') AS local_plans,
                   count(*) FILTER (WHERE mode='live_llm' AND evidence='source_validated') AS validated_live,
                   count(*) FILTER (WHERE mode IN ('fallback','fallback_after_api','quota_fallback')) AS answer_fallbacks
            FROM turns""").fetchone()
        usage = db.execute("""
            SELECT count(*) AS planner_calls,
                   count(*) FILTER (WHERE mode='planner_rejected') AS rejected_plans,
                   count(*) FILTER (WHERE mode='planner_unavailable') AS planner_errors,
                   coalesce(sum(prompt_tokens + completion_tokens),0) AS planner_tokens
            FROM usage_events WHERE mode IN ('planner_live','planner_rejected','planner_unavailable')
        """).fetchone()
    return {**dict(row), **dict(usage)}
