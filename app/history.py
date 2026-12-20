"""Owner-scoped conversation persistence with current file and role checks."""

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.guardrails import redact_pii
from app.ingest import parse_metadata
from app.rbac import can_access_document
from app.sessions import current_actor
from app.storage import SQLiteStore


class ConversationNotFound(LookupError):
    def __init__(self):
        super().__init__("Conversation not found.")


def acl_digest(actor):
    return hashlib.sha256(json.dumps([actor.role, sorted(actor.departments)]).encode()).hexdigest()


class ChatHistory:
    def __init__(self, settings):
        self.settings = settings
        self.store = SQLiteStore(settings.db_path)

    def _file_grant(self, source, actor):
        path = Path(source["source"]).resolve()
        roots = [self.settings.sample_docs_dir.resolve(), self.settings.upload_dir.resolve()]
        if not (
            any(path.is_relative_to(root) for root in roots)
            and path.is_file()
            and can_access_document(actor, source)
        ):
            raise ConversationNotFound()
        current = parse_metadata(path)
        if not can_access_document(actor, current):
            raise ConversationNotFound()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if source.get("content_hash") and source["content_hash"] != digest:
            raise ConversationNotFound()
        if source.get("metadata_hash", "") != current.get("metadata_hash", ""):
            raise ConversationNotFound()
        grant = {"source": str(path), "sha256": digest}
        if current.get("metadata_hash"):
            grant["metadata_hash"] = current["metadata_hash"]
        return grant

    def _validate_turns(self, turns, actor):
        cache = {}
        for turn in turns:
            sources = json.loads(turn["sources_json"])
            expected = json.loads(turn["grants_json"])
            if len(sources) != len(expected):
                raise ConversationNotFound()
            for source, grant in zip(sources, expected, strict=True):
                key = source["source"]
                if key not in cache:
                    try:
                        cache[key] = self._file_grant(source, actor)
                    except (ValueError, OSError):
                        raise ConversationNotFound() from None
                if cache[key] != grant or not can_access_document(actor, source):
                    raise ConversationNotFound()

    def _conversation(self, connection, identifier, actor):
        current_actor(connection, actor)
        row = connection.execute(
            "SELECT * FROM conversations WHERE id=? AND owner_email=? AND acl_digest=?",
            (identifier, actor.email, acl_digest(actor)),
        ).fetchone()
        if not row:
            raise ConversationNotFound()
        turns = connection.execute(
            "SELECT * FROM conversation_turns WHERE conversation_id=? ORDER BY id", (identifier,)
        ).fetchall()
        self._validate_turns(turns, actor)
        return row, turns

    def list(self, actor, search=""):
        term = search.strip()
        if len(term) > 200:
            raise ValueError("Search must be at most 200 characters.")
        with self.store.connection() as connection:
            current_actor(connection, actor)
            rows = connection.execute(
                """SELECT id FROM conversations AS c WHERE owner_email=? AND acl_digest=?
                   AND (?='' OR instr(lower(title),lower(?)) OR EXISTS (
                       SELECT 1 FROM conversation_turns AS t WHERE t.conversation_id=c.id
                       AND (instr(lower(t.question),lower(?)) OR instr(lower(t.answer),lower(?)))))
                   ORDER BY updated_at DESC LIMIT 100""",
                (actor.email, acl_digest(actor), term, term, term, term),
            ).fetchall()
            result = []
            for entry in rows:
                try:
                    row, _ = self._conversation(connection, entry["id"], actor)
                except ConversationNotFound:
                    continue
                result.append({key: row[key] for key in ["id", "title", "updated_at"]})
            return result

    def transcript(self, identifier, actor):
        saved = self.load(identifier, actor)
        lines = []
        for message in saved["messages"]:
            role = "You" if message["role"] == "user" else "Assistant"
            lines.append(f"{role}: {message['content']}")
            for source in message.get("sources", []):
                label = source.get("title") or "Document"
                if source.get("page"):
                    label += f", page {source['page']}"
                if source.get("version"):
                    label += f", version {source['version']}"
                lines.append(f"  - {label}")
            lines.append("")
        return redact_pii("\n".join(lines))

    def load(self, identifier, actor):
        with self.store.connection() as connection:
            row, turns = self._conversation(connection, identifier, actor)
            reviews = {r["turn_id"]: dict(r) for r in connection.execute(
                "SELECT turn_id,reason,status FROM answer_reviews WHERE conversation_id=?", (identifier,))}
        messages = []
        for turn in turns:
            usage = json.loads(turn["usage_json"])
            messages.extend([
                {"role": "user", "content": turn["question"]},
                {"role": "assistant", "content": turn["answer"], "question": turn["question"],
                 "sources": json.loads(turn["sources_json"]), "usage": usage,
                 "mode": usage.get("mode") if usage else None,
                 "error_code": usage.get("error_code") if usage else None,
                 "listing": bool(turn["listing"]), "rated": bool(turn["rated"]),
                 "turn_id": turn["id"], "request_id": turn["request_id"],
                 "review": reviews.get(turn["id"]),
                 "dialogue": json.loads(turn["dialogue_json"])},
            ])
        return {"id": row["id"], "title": row["title"], "messages": messages}

    def save_turn(self, actor, question, response, *, identifier=None, listing=False):
        if not question.strip() or len(question) > 2000:
            raise ValueError("Question must contain 1-2000 characters.")
        sources = [asdict(source) for source in response.sources]
        grants = [self._file_grant(source, actor) for source in sources]
        question, answer = redact_pii(question), redact_pii(response.answer)
        usage = asdict(response.usage) if response.usage else None
        now = datetime.now(UTC).isoformat()
        with self.store.connection(write=True) as connection:
            current_actor(connection, actor)
            if identifier:
                self._conversation(connection, identifier, actor)
            else:
                identifier = uuid4().hex
                connection.execute("INSERT INTO conversations VALUES (?, ?, ?, ?, ?, ?)",
                                   (identifier, actor.email, acl_digest(actor), question[:80], now, now))
            cursor = connection.execute(
                """INSERT INTO conversation_turns(conversation_id, question, answer, sources_json,
                    grants_json, usage_json, listing, created_at, request_id, dialogue_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (identifier, question, answer, json.dumps(sources), json.dumps(grants),
                 json.dumps(usage), int(listing or response.dialogue.get("response_type") == "documents"), now, response.request_id,
                 redact_pii(json.dumps(response.dialogue, ensure_ascii=False))),
            )
            connection.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, identifier))
        return identifier, cursor.lastrowid

    def delete(self, identifier, actor):
        with self.store.connection(write=True) as connection:
            current_actor(connection, actor)
            deleted = connection.execute(
                "DELETE FROM conversations WHERE id=? AND owner_email=?", (identifier, actor.email)
            ).rowcount
            if not deleted:
                raise ConversationNotFound()

    def feedback(self, identifier, turn_id, actor, rating, reason=""):
        if rating not in {"helpful", "needs_work"}:
            raise ValueError("Invalid feedback rating.")
        if not isinstance(reason, str) or len(reason) > 1000:
            raise ValueError("Feedback details must contain at most 1000 characters.")
        with self.store.connection(write=True) as connection:
            _, turns = self._conversation(connection, identifier, actor)
            turn = next((row for row in turns if row["id"] == turn_id), None)
            if not turn:
                raise ConversationNotFound()
            if turn["rated"]:
                return False
            self.store._insert_log(connection, "feedback", {
                "timestamp": datetime.now(UTC).isoformat(), "user_email": actor.email,
                "question": turn["question"][:500], "answer": turn["answer"][:1000], "rating": rating,
            })
            connection.execute("UPDATE conversation_turns SET rated=1 WHERE id=?", (turn_id,))
            if rating == "needs_work":
                now = datetime.now(UTC).isoformat()
                connection.execute("""INSERT INTO answer_reviews
                    (conversation_id,turn_id,user_email,reason,created_at,updated_at) VALUES (?,?,?,?,?,?)""",
                    (identifier, turn_id, actor.email, redact_pii(reason), now, now))
        return True

    def feedback_reason(self, identifier, turn_id, actor, reason):
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
            raise ValueError("Enter feedback details of 1-1000 characters.")
        with self.store.connection(write=True) as db:
            self._conversation(db, identifier, actor)
            count = db.execute("""UPDATE answer_reviews SET reason=?, updated_at=?
                WHERE conversation_id=? AND turn_id=? AND user_email=?""",
                (redact_pii(reason), datetime.now(UTC).isoformat(), identifier, turn_id, actor.email)).rowcount
            if not count:
                raise ConversationNotFound()
