import re
import hashlib
from dataclasses import dataclass, field, replace
from time import perf_counter
from threading import Lock
from pathlib import Path

import chromadb

from app.audit import append_audit_event, make_audit_event
from app.config import Settings, get_settings
from app.guardrails import check_question_scope, normalize_domain_term, redact_pii
from app.ingest import SUPPORTED_SUFFIXES, parse_metadata, read_document_text, get_collection
from app.llm import LlmAnswer, generate_answer
from app.rbac import (
    UserProfile,
    build_chroma_filter,
    can_access_department,
    can_access_document,
    requested_departments,
)


@dataclass(frozen=True)
class RetrievedSource:
    text: str
    source: str
    department: str
    classification: str
    title: str = ""
    distance: float | None = None
    page: int | None = None
    chunk_id: str = ""
    content_hash: str = ""


@dataclass(frozen=True)
class RagResponse:
    answer: str
    sources: list[RetrievedSource]
    blocked_reason: str | None
    usage: LlmAnswer | None
    denied_source_count: int = 0
    request_id: str = ""
    timings: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalResult:
    sources: list[RetrievedSource]
    denied_source_count: int


DOCUMENT_LIST_TERMS = r"(?:documents?|files?|pdfs?|sources?)"
DOCUMENT_LIST_ACTIONS = r"(?:fetch|find|get|list|show|open)"


STOPWORDS = {
    "a",
    "about",
    "an",
    "and",
    "are",
    "northstar",
    "can",
    "do",
    "does",
    "for",
    "give",
    "i",
    "in",
    "is",
    "it",
    "me",
    "of",
    "on",
    "please",
    "show",
    "tell",
    "the",
    "to",
    "what",
    "whats",
    "with",
}


def is_document_listing_request(question: str) -> bool:
    normalized = " ".join(re.findall(r"[a-zA-Z0-9]+", question.lower()))
    if not normalized:
        return False

    explicit_patterns = [
        rf"\b{DOCUMENT_LIST_ACTIONS}\b.*\b{DOCUMENT_LIST_TERMS}\b",
        rf"\b{DOCUMENT_LIST_TERMS}\b.*\b{DOCUMENT_LIST_ACTIONS}\b",
        rf"\bwhat\b.*\b{DOCUMENT_LIST_TERMS}\b.*\b(?:can i access|do i have|are available)\b",
        rf"\bwhich\b.*\b{DOCUMENT_LIST_TERMS}\b.*\b(?:can i access|do i have|are available)\b",
        rf"\b{DOCUMENT_LIST_TERMS}\b.*\b(?:can i access|do i have|are available)\b",
    ]
    if not any(re.search(pattern, normalized) for pattern in explicit_patterns):
        return False

    content_question_patterns = [
        rf"\bwhat\b.*\b(?:in|inside|from)\b.*\b{DOCUMENT_LIST_TERMS}\b",
        rf"\b(?:summarize|explain|answer)\b.*\b{DOCUMENT_LIST_TERMS}\b",
        rf"\b{DOCUMENT_LIST_TERMS}\b.*\b(?:say|says|contain|contains|mentions?)\b",
    ]
    return not any(re.search(pattern, normalized) for pattern in content_question_patterns)


def _terms(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9]+", text.lower())
    terms = set()
    for word in words:
        if len(word) < 3 or word in STOPWORDS:
            continue
        terms.add(normalize_domain_term(word))
    return terms


def _relevance_score(question: str, source: RetrievedSource) -> int:
    question_terms = _terms(question)
    source_terms = _terms(f"{source.title} {source.text}")
    return len(question_terms & source_terms)


def _split_context_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"(?m)^\s*#{1,6}\s+.+$", "", text)
    return [
        sentence.strip() for sentence in re.split(r"(?<=[.!?])\s+|\n+", cleaned) if sentence.strip()
    ]


def _compress_source_text(question: str, text: str, max_sentences: int = 2) -> str:
    question_terms = _terms(question)
    if not question_terms:
        return text

    ranked: list[tuple[int, str]] = []
    for sentence in _split_context_sentences(text):
        score = len(question_terms & _terms(sentence))
        if score:
            ranked.append((score, sentence))

    if not ranked:
        return text

    ranked.sort(key=lambda item: item[0], reverse=True)
    return " ".join(sentence for _, sentence in ranked[:max_sentences])


def build_llm_context(question: str, sources: list[RetrievedSource]) -> str:
    return "\n\n".join(
        "\n".join(
            [
                f"Source: {source.source}",
                f"Title: {source.title}",
                f"Department: {source.department}",
                f"Citation: {source.title}" + (f", page {source.page}" if source.page else ""),
                _compress_source_text(question, source.text),
            ]
        )
        for source in sources
    )


def _is_catalog_source(source: RetrievedSource) -> bool:
    title = source.title.lower()
    path = Path(source.source)
    return "document catalog" in title or path.stem == "document-catalog"


def _asks_for_catalog(question: str) -> bool:
    terms = _terms(question)
    return "catalog" in terms or "document" in terms or is_document_listing_request(question)


def filter_relevant_sources(question: str, sources: list[RetrievedSource]) -> list[RetrievedSource]:
    if not sources:
        return []

    if not _asks_for_catalog(question):
        non_catalog_sources = [source for source in sources if not _is_catalog_source(source)]
        if non_catalog_sources:
            sources = non_catalog_sources

    scored = [(source, _relevance_score(question, source)) for source in sources]
    minimum = 2 if len(_terms(question)) >= 3 else 1
    positive = [(source, score) for source, score in scored if score >= minimum]
    if not positive:
        return []

    best_score = max(score for _, score in positive)
    return [source for source, score in positive if score >= best_score]


def format_document_list(sources: list[RetrievedSource]) -> str:
    if not sources:
        return "I could not find any authorized documents matching that request."

    lines = ["I found these authorized documents. Use the download buttons below to open them:"]
    for source in sources:
        title = source.title or Path(source.source).stem.replace("-", " ").replace("_", " ").title()
        lines.append(f"- {title} ({source.department} / {source.classification})")
    return "\n".join(lines)


def _dedupe_sources(sources: list[RetrievedSource]) -> list[RetrievedSource]:
    deduped: dict[str, RetrievedSource] = {}
    for source in sources:
        deduped.setdefault(source.source, source)
    return sorted(deduped.values(), key=lambda source: source.source)


class RagService:
    max_retrieval_distance = 1.2

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._collection = None
        self._metadata_collection = None
        self._collection_lock = Lock()

    @property
    def collection(self):
        if self._collection is not None:
            return self._collection

        with self._collection_lock:
            if self._collection is None:
                self._collection = get_collection(self.settings)
        return self._collection

    @property
    def metadata_collection(self):
        if self._metadata_collection is not None:
            return self._metadata_collection

        client = chromadb.PersistentClient(path=str(self.settings.chroma_dir))
        self._metadata_collection = client.get_collection(
            name=self.settings.collection_name,
            embedding_function=None,
        )
        return self._metadata_collection

    def collection_count(self) -> int | None:
        try:
            return int(self.metadata_collection.count())
        except Exception:
            return None

    def retrieve(
        self, question: str, user: UserProfile, k: int = 4, *, mode=None, filter_sources=True
    ) -> RetrievalResult:
        from app.search import KeywordIndex, reciprocal_rank_fusion

        mode = mode or self.settings.retrieval_mode
        if mode not in {"vector", "keyword", "hybrid"}:
            raise ValueError("Unknown retrieval mode.")
        chroma_filter = build_chroma_filter(user)
        denied_departments = {
            department
            for department in requested_departments(question)
            if not can_access_department(user, department)
        }
        if denied_departments and not (requested_departments(question) - denied_departments):
            return RetrievalResult([], len(denied_departments))
        count = max(k, 20) if mode == "hybrid" else k
        dense = self._dense_candidates(question, user, count, chroma_filter) if mode != "keyword" else []
        lexical = []
        if mode != "vector":
            rows = KeywordIndex(self.settings.db_path).search(question, user, count)
            if rows:
                current = self.metadata_collection.get(
                    ids=[row["chunk_id"] for row in rows], include=["documents", "metadatas"]
                )
                by_id = {
                    key: (text, meta) for key, text, meta in zip(
                        current["ids"], current["documents"], current["metadatas"], strict=True
                    )
                }
                for row in rows:
                    value = by_id.get(row["chunk_id"])
                    if not value:
                        continue
                    text, meta = value
                    # Chroma is authoritative: ignore stale lexical text or ACL metadata.
                    if (
                        not can_access_document(user, meta)
                        or meta.get("content_hash", "") != row["content_hash"]
                        or text != row["text"]
                        or not self._source_is_current(meta, user)
                    ):
                        continue
                    lexical.append((row["chunk_id"], self._retrieved_source(text, meta, row["chunk_id"])))
        if mode == "hybrid":
            ranked = reciprocal_rank_fusion([dense, lexical], limit=count)
        else:
            ranked = dense if mode == "vector" else lexical
        sources = [source for _, source in ranked]
        if filter_sources:
            sources = filter_relevant_sources(question, sources)
        return RetrievalResult(sources[:k], len(denied_departments))

    @staticmethod
    def _retrieved_source(document, metadata, chunk_id, distance=None):
        return RetrievedSource(
            text=redact_pii(document), source=str(metadata.get("source", "unknown")),
            department=str(metadata.get("department", "unknown")),
            classification=str(metadata.get("classification", "internal")),
            title=str(metadata.get("title", "")), distance=distance,
            page=int(metadata["page"]) if metadata.get("page") else None,
            chunk_id=chunk_id,
            content_hash=str(metadata.get("content_hash", "")),
        )

    def _source_is_current(self, metadata, user):
        path = Path(str(metadata.get("source", ""))).resolve()
        roots = [self.settings.sample_docs_dir.resolve(), self.settings.upload_dir.resolve()]
        if not any(path.is_relative_to(root) for root in roots) or not path.is_file():
            return False
        try:
            if not can_access_document(user, parse_metadata(path)):
                return False
            expected = metadata.get("content_hash")
            return not expected or hashlib.sha256(path.read_bytes()).hexdigest() == expected
        except (OSError, ValueError):
            return False

    def _dense_candidates(self, question, user, k, chroma_filter):
        query_args = {
            "query_texts": [question],
            "n_results": k,
            "include": ["documents", "metadatas", "distances"],
        }
        if chroma_filter:
            query_args["where"] = chroma_filter

        results = self.collection.query(**query_args)
        documents = results.get("documents", [[]])[0]
        metadatas = results.get("metadatas", [[]])[0]
        distances = results.get("distances", [[]])[0]
        ids = results.get("ids", [[]])[0]

        sources: list[tuple[str, RetrievedSource]] = []
        for position, (document, metadata, distance) in enumerate(zip(documents, metadatas, distances, strict=False)):
            if not can_access_document(user, metadata):
                continue
            if not self._source_is_current(metadata, user):
                continue
            if distance is not None and float(distance) > self.max_retrieval_distance:
                continue
            key = ids[position] if position < len(ids) else hashlib.sha256(
                (str(metadata.get("source")) + document).encode()
            ).hexdigest()
            sources.append((key, self._retrieved_source(
                document, metadata, key, float(distance) if distance is not None else None
            )))
        return sources

    def list_documents(self, question: str, user: UserProfile) -> RetrievalResult:
        requested = requested_departments(question)
        allowed_requested = {
            department for department in requested if can_access_department(user, department)
        }
        denied_source_count = len(requested - allowed_requested)

        sources = self._list_filesystem_documents(user, allowed_requested, requested)
        if not sources:
            sources = self._list_indexed_documents(user, allowed_requested, requested)

        return RetrievalResult(
            sources=_dedupe_sources(sources),
            denied_source_count=denied_source_count,
        )

    def _list_indexed_documents(
        self,
        user: UserProfile,
        allowed_requested: set[str],
        requested: set[str],
    ) -> list[RetrievedSource]:
        try:
            results = self.metadata_collection.get(include=["documents", "metadatas"])
        except Exception:
            return []

        sources_by_path: dict[str, RetrievedSource] = {}
        for document, metadata in zip(
            results.get("documents", []),
            results.get("metadatas", []),
            strict=False,
        ):
            if not self._source_is_current(metadata, user):
                continue
            source = self._source_from_metadata(
                user, document, metadata, allowed_requested, requested
            )
            if not source:
                continue
            sources_by_path.setdefault(source.source, source)
        return sorted(sources_by_path.values(), key=lambda source: source.source)

    def _list_filesystem_documents(
        self,
        user: UserProfile,
        allowed_requested: set[str],
        requested: set[str],
    ) -> list[RetrievedSource]:
        sources: list[RetrievedSource] = []
        for directory in [self.settings.sample_docs_dir, self.settings.upload_dir]:
            if not directory.exists():
                continue
            for path in sorted(directory.rglob("*")):
                if path.suffix.lower() not in SUPPORTED_SUFFIXES:
                    continue
                if not path.resolve().is_relative_to(directory.resolve()) or not path.is_file():
                    continue
                metadata = parse_metadata(path)
                try:
                    document = read_document_text(path)
                    metadata["content_hash"] = hashlib.sha256(path.read_bytes()).hexdigest()
                except Exception:
                    document = path.name
                source = self._source_from_metadata(
                    user,
                    document,
                    metadata,
                    allowed_requested,
                    requested,
                )
                if source:
                    sources.append(source)
        return sources

    def _source_from_metadata(
        self,
        user: UserProfile,
        document: str,
        metadata: dict,
        allowed_requested: set[str],
        requested: set[str],
    ) -> RetrievedSource | None:
        if not can_access_document(user, metadata):
            return None

        department = str(metadata.get("department", "unknown"))
        if allowed_requested and department not in allowed_requested:
            return None
        if requested and not allowed_requested:
            return None

        return RetrievedSource(
            text=redact_pii(document),
            source=str(metadata.get("source", "unknown")),
            department=department,
            classification=str(metadata.get("classification", "internal")),
            title=str(metadata.get("title", "")),
            content_hash=str(metadata.get("content_hash", "")),
        )

    def ask(self, question: str, user: UserProfile) -> RagResponse:
        from app.telemetry import new_request_id, record_request

        identifier, timings = new_request_id(), {}
        start = perf_counter()
        status = "error"
        try:
            response = self._answer(question, user, timings)
            status = "blocked" if response.blocked_reason else "ok"
            return replace(response, request_id=identifier, timings=timings)
        finally:
            timings["total_ms"] = (perf_counter() - start) * 1000
            record_request(self.settings, identifier, user, "rag.ask", status, timings["total_ms"], timings)

    def _answer(self, question: str, user: UserProfile, timings) -> RagResponse:
        if not user.active:
            return RagResponse("Please sign in again.", [], "inactive_user", None)
        scope = check_question_scope(question)
        if scope.intent == "smalltalk":
            append_audit_event(
                self.settings.db_path,
                make_audit_event(
                    user=user,
                    question=question,
                    status="smalltalk",
                    source_count=0,
                ),
            )
            return RagResponse(
                answer=scope.response or "How can I help with Northstar Analytics company data?",
                sources=[],
                blocked_reason=None,
                usage=None,
            )

        if not scope.allowed:
            append_audit_event(
                self.settings.db_path,
                make_audit_event(
                    user=user,
                    question=question,
                    status="blocked",
                    source_count=0,
                    blocked_reason=scope.reason,
                ),
            )
            return RagResponse(
                answer=scope.reason or "Question blocked by guardrails.",
                sources=[],
                blocked_reason=scope.reason,
                usage=None,
            )

        if is_document_listing_request(question):
            retrieval = self.list_documents(question, user)
            answer = format_document_list(retrieval.sources)
            append_audit_event(
                self.settings.db_path,
                make_audit_event(
                    user=user,
                    question=question,
                    status="document_list",
                    source_count=len(retrieval.sources),
                    denied_source_count=retrieval.denied_source_count,
                    sources=[source.source for source in retrieval.sources],
                ),
            )
            return RagResponse(
                answer=answer,
                sources=retrieval.sources,
                blocked_reason=None,
                usage=None,
                denied_source_count=retrieval.denied_source_count,
            )

        start = perf_counter()
        retrieval = self.retrieve(question, user)
        timings["retrieval_ms"] = (perf_counter() - start) * 1000
        sources = retrieval.sources
        if not sources:
            answer = "I do not have enough authorized company information to answer that."
            append_audit_event(
                self.settings.db_path,
                make_audit_event(
                    user=user,
                    question=question,
                    status="no_authorized_context",
                    source_count=0,
                    denied_source_count=retrieval.denied_source_count,
                ),
            )
            return RagResponse(
                answer=answer,
                sources=[],
                blocked_reason=None,
                usage=None,
                denied_source_count=retrieval.denied_source_count,
            )
        context = build_llm_context(question, sources)
        start = perf_counter()
        llm_answer = generate_answer(question, context, user, self.settings)
        timings["generation_ms"] = (perf_counter() - start) * 1000
        citations = sorted(
            {f"{source.title} (page {source.page})" for source in sources if source.page}
        )
        answer = llm_answer.answer
        if citations:
            answer += "\n\nSources: " + "; ".join(citations)
        append_audit_event(
            self.settings.db_path,
            make_audit_event(
                user=user,
                question=question,
                status="answered",
                source_count=len(sources),
                denied_source_count=retrieval.denied_source_count,
                sources=[source.source for source in sources],
            ),
        )
        return RagResponse(
            answer=answer,
            sources=sources,
            blocked_reason=None,
            usage=llm_answer,
            denied_source_count=retrieval.denied_source_count,
        )
