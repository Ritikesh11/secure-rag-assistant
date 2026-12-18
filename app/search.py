"""SQLite FTS5/BM25 candidates and deterministic reciprocal-rank fusion."""

import re

from app.guardrails import normalize_domain_term
from app.rbac import Classification, KNOWN_DEPARTMENTS, can_access_document
from app.storage import SQLiteStore


class KeywordIndex:
    def __init__(self, path):
        self.store = SQLiteStore(path)

    def replace_source(self, source, ids, texts, metadata):
        with self.store.connection(write=True) as connection:
            existing = connection.execute(
                "SELECT chunk_id FROM search_chunks WHERE source = ?", (source,)
            ).fetchall()
            if {row[0] for row in existing} == set(ids):
                return
            connection.execute("DELETE FROM search_chunks WHERE source = ?", (source,))
            connection.executemany(
                "INSERT INTO search_chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        key, meta["source"], meta["department"], meta["classification"],
                        meta.get("page", 0), meta["index_root"], meta["content_hash"],
                        meta["title"], text,
                    )
                    for key, text, meta in zip(ids, texts, metadata, strict=True)
                ],
            )

    def remove_source(self, source):
        with self.store.connection(write=True) as connection:
            connection.execute("DELETE FROM search_chunks WHERE source = ?", (source,))

    def prune(self, root, present):
        with self.store.connection(write=True) as connection:
            sources = connection.execute(
                "SELECT DISTINCT source FROM search_chunks WHERE index_root = ?", (root,)
            ).fetchall()
            for row in sources:
                if row[0] not in present:
                    connection.execute("DELETE FROM search_chunks WHERE source = ?", (row[0],))

    def search(self, question, user, limit=20):
        if not user.active:
            return []
        # Quote literal tokens rather than accepting user-supplied FTS syntax.
        terms = list(dict.fromkeys(
            normalize_domain_term(term.lower())
            for term in re.findall(r"\w+", question, flags=re.UNICODE)
            if len(term) > 1
        ))[:32]
        if not terms:
            return []
        query = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
        departments = sorted(KNOWN_DEPARTMENTS | {"company"})
        classifications = [item.value for item in Classification]
        predicates = [
            "search_chunks MATCH ?",
            "department IN (" + ",".join("?" for _ in departments) + ")",
            "classification IN (" + ",".join("?" for _ in classifications) + ")",
        ]
        values = [query, *departments, *classifications]
        if not user.is_executive:
            membership = ",".join("?" for _ in user.departments) or "NULL"
            predicates.append(
                "(classification='public' OR (department='company' AND classification='internal')"
                f" OR department IN ({membership}))"
            )
            values.extend(user.departments)
        with self.store.connection() as connection:
            rows = connection.execute(
                "SELECT *, bm25(search_chunks) AS score FROM search_chunks WHERE "
                + " AND ".join(predicates) + " ORDER BY score, chunk_id LIMIT ?",
                [*values, max(1, min(limit, 100))],
            ).fetchall()
        return [dict(row) for row in rows if can_access_document(user, dict(row))]


def reciprocal_rank_fusion(rankings, limit=20, constant=60):
    scores, documents = {}, {}
    for ranking in rankings:
        seen = set()
        for rank, (key, document) in enumerate(ranking, 1):
            if key in seen:
                continue
            seen.add(key)
            scores[key] = scores.get(key, 0) + 1 / (constant + rank)
            documents.setdefault(key, document)
    return [
        (key, documents[key])
        for key in sorted(scores, key=lambda key: (-scores[key], key))[:limit]
    ]


def rebuild_keyword_index(settings):
    """Rebuild only lexical candidates from the current Chroma snapshot."""
    from app.ingest import get_collection

    collection = get_collection(settings)
    snapshot = collection.get(include=["documents", "metadatas"])
    grouped = {}
    for key, text, meta in zip(
        snapshot["ids"], snapshot["documents"], snapshot["metadatas"], strict=True
    ):
        grouped.setdefault(meta["source"], []).append((key, text, meta))
    index = KeywordIndex(settings.db_path)
    with index.store.connection(write=True) as connection:
        connection.execute("DELETE FROM search_chunks")
        for rows in grouped.values():
            connection.executemany(
                "INSERT INTO search_chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (key, meta["source"], meta["department"], meta["classification"],
                     meta.get("page", 0), meta.get("index_root", ""),
                     meta.get("content_hash", ""), meta.get("title", ""), text)
                    for key, text, meta in rows
                ],
            )
    return len(snapshot["ids"])


def ensure_keyword_index(settings):
    with SQLiteStore(settings.db_path).connection() as connection:
        ready = connection.execute("SELECT 1 FROM search_chunks LIMIT 1").fetchone()
    if not ready:
        return rebuild_keyword_index(settings)
    return None
