"""Admin-only review queue. Exported candidates still need a human-authored reference."""

import json
from datetime import UTC, datetime

from app.guardrails import redact_pii
from app.sessions import current_actor
from app.storage import SQLiteStore


class ReviewQueue:
    def __init__(self, settings):
        self.store = SQLiteStore(settings.db_path)

    def _authorize(self, db, actor):
        if not actor.can_manage_users:
            raise PermissionError("Administrator access required.")
        current_actor(db, actor)

    def list(self, actor, status="open"):
        if status not in {"open", "triaged", "resolved", "all"}:
            raise ValueError("Unknown review status.")
        with self.store.connection() as db:
            self._authorize(db, actor)
            rows = db.execute(
                """SELECT r.*, t.question, t.answer, t.sources_json, t.request_id
                FROM answer_reviews r JOIN conversation_turns t ON t.id=r.turn_id
                WHERE (?='all' OR r.status=?) ORDER BY r.updated_at DESC, r.id DESC LIMIT 200""",
                (status, status),
            ).fetchall()
        return [
            {
                **{key: row[key] for key in row.keys() if key != "sources_json"},
                "sources": [
                    {
                        "title": s.get("title", ""),
                        "page": s.get("page"),
                        "version": s.get("version", 0),
                    }
                    for s in json.loads(row["sources_json"])
                ],
            }
            for row in rows
        ]

    def update(self, actor, identifier, status, notes=""):
        if status not in {"open", "triaged", "resolved"} or len(notes) > 2000:
            raise ValueError("Invalid review update.")
        if status == "resolved" and not notes.strip():
            raise ValueError("Record a resolution note before resolving feedback.")
        with self.store.connection(write=True) as db:
            self._authorize(db, actor)
            count = db.execute(
                """UPDATE answer_reviews SET status=?, notes=?, reviewed_by=?, updated_at=?
                WHERE id=?""",
                (status, redact_pii(notes), actor.email, datetime.now(UTC).isoformat(), identifier),
            ).rowcount
            if not count:
                raise LookupError("Review not found.")

    def candidate(self, actor, identifier):
        with self.store.connection() as db:
            self._authorize(db, actor)
            row = db.execute(
                """SELECT t.question,t.answer,r.reason,r.notes FROM answer_reviews r
                JOIN conversation_turns t ON t.id=r.turn_id WHERE r.id=?""",
                (identifier,),
            ).fetchone()
        if row is None:
            raise LookupError("Review not found.")
        return {
            "status": "needs_human_reference",
            "question": row["question"],
            "reported_answer": row["answer"],
            "reported_reason": row["reason"],
            "review_notes": row["notes"],
            "expected_answer": None,
            "expected_sources": [],
            "privacy": "Private review material. Review/redact before adding any public fixture.",
        }
