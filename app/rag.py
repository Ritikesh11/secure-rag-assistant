import re
import hashlib
from dataclasses import dataclass, field, replace
from time import perf_counter
from threading import Lock
from pathlib import Path

import chromadb

from app.audit import append_audit_event, make_audit_event
from app.config import Settings, get_settings
from app.dialogue import (
    budget_options, contextual_fragment, document_options, natural_fragment, period_matches,
    quarter, resolve_question, terms as dialogue_terms, year,
)
from app.guardrails import check_question_scope, normalize_domain_term, redact_pii
from app.ingest import SUPPORTED_SUFFIXES, parse_metadata, read_document_text, get_collection
from app.llm import LlmAnswer, generate_answer, expects_quantity
from app.versions import query_as_of, requested_version, source_is_selected, version_selection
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
    metadata_hash: str = ""
    document_key: str = ""
    version: int = 0
    owner: str = ""
    effective_from: str = ""
    effective_until: str = ""
    status: str = "active"
    rerank_score: float | None = None
    evidence_id: str = ""


@dataclass(frozen=True)
class RagResponse:
    answer: str
    sources: list[RetrievedSource]
    blocked_reason: str | None
    usage: LlmAnswer | None
    denied_source_count: int = 0
    request_id: str = ""
    timings: dict = field(default_factory=dict)
    dialogue: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalResult:
    sources: list[RetrievedSource]
    denied_source_count: int
    rerank_status: str = "off"
    rerank_ms: float = 0.0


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
        if (len(word) < 3 and not re.fullmatch(r"q[1-4]", word)) or word in STOPWORDS:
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
    if expects_quantity(question):
        numeric = [item for item in ranked if re.search(r"\d", item[1])]
        if numeric:
            chosen = numeric[0]
            ranked = [chosen] + [item for item in ranked if item != chosen]
    return " ".join(sentence for _, sentence in ranked[:max_sentences])


def build_llm_context(question: str, sources: list[RetrievedSource], *, overview=False) -> str:
    return "\n\n".join(
        "\n".join(
            [
                f"Source: {source.evidence_id or 'document'}",
                f"Title: {source.title}",
                f"Department: {source.department}",
                f"Citation: {source.title}" + (f", page {source.page}" if source.page else ""),
                source.text if overview else _compress_source_text(question, source.text),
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


def filter_relevant_sources(question: str, sources: list[RetrievedSource], *, keep_all=False) -> list[RetrievedSource]:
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
    if keep_all:
        return [source for source, _ in positive]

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
        count = max(k, 20) if mode == "hybrid" or self.settings.rerank_mode != "off" else k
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
        selected = version_selection(self.settings, query_as_of(question))
        sources = [source for _, source in ranked if source_is_selected(source, selected)]
        wanted_version = requested_version(question)
        if wanted_version:
            sources = [s for s in sources if s.version == wanted_version]
        if filter_sources and not _asks_for_catalog(question):
            non_catalog = [s for s in sources if not _is_catalog_source(s)]
            if non_catalog:
                sources = non_catalog
        from app.rerank import rerank_sources

        sources, rerank_status, rerank_ms = rerank_sources(question, sources, self.settings.rerank_mode)
        if filter_sources:
            sources = [s for s in sources if period_matches(question, s)]
            if rerank_status == "applied" and sources:
                floor = max(self.settings.rerank_min_score,
                            sources[0].rerank_score - self.settings.rerank_score_margin)
                # Keep positively ranked managed procedures even when a summary/FAQ scores higher.
                sources = [s for s in sources if s.rerank_score >= floor or
                           (s.version and s.rerank_score >= self.settings.rerank_min_score)]
        if filter_sources:
            sources = filter_relevant_sources(question, sources, keep_all=rerank_status == "applied")
        return RetrievalResult(sources[:k], len(denied_departments), rerank_status, rerank_ms)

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
            **{key: metadata[key] for key in ("metadata_hash", "document_key", "version", "owner",
                "effective_from", "effective_until", "status") if key in metadata},
        )

    def _source_is_current(self, metadata, user):
        path = Path(str(metadata.get("source", ""))).resolve()
        roots = [self.settings.sample_docs_dir.resolve(), self.settings.upload_dir.resolve()]
        if not any(path.is_relative_to(root) for root in roots) or not path.is_file():
            return False
        try:
            current = parse_metadata(path)
            if not can_access_document(user, current):
                return False
            if metadata.get("metadata_hash", "") != current.get("metadata_hash", ""):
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

        selected = version_selection(self.settings, query_as_of(question))
        version = requested_version(question)
        return RetrievalResult(
            sources=[s for s in _dedupe_sources(sources) if source_is_selected(s, selected)
                     and (not version or s.version == version)],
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
            **{key: metadata[key] for key in ("metadata_hash", "document_key", "version", "owner",
                "effective_from", "effective_until", "status") if key in metadata},
        )

    def ask(self, question: str, user: UserProfile, *, history=None) -> RagResponse:
        from app.telemetry import new_request_id, record_request

        identifier, timings = new_request_id(), {}
        start = perf_counter()
        status = "error"
        try:
            from app.quota import ChatRateLimited
            from app.sessions import allow_request

            if user.active and not allow_request(self.settings, "chat:"+user.email,
                                                 self.settings.chat_requests_per_minute):
                status = "rate_limited"
                raise ChatRateLimited("Too many chat requests. Please retry shortly.")
            response = self._answer(question, user, timings, history=history)
            status = "blocked" if response.blocked_reason else "ok"
            if not response.dialogue:
                response = replace(response, dialogue={
                    "version": 1,
                    "response_type": "blocked" if response.blocked_reason else (
                        "documents" if is_document_listing_request(question) else "smalltalk"
                    ),
                })
            return replace(response, request_id=identifier, timings=timings)
        finally:
            timings["total_ms"] = (perf_counter() - start) * 1000
            record_request(self.settings, identifier, user, "rag.ask", status, timings["total_ms"], timings)

    def _clarify(self, question, user, plan, answer, sources=(), options=(), denied=0):
        append_audit_event(
            self.settings.db_path,
            make_audit_event(user=user, question=question, status="clarification",
                             source_count=len(sources), denied_source_count=denied,
                             sources=[s.source for s in sources]),
        )
        if options:
            answer += "\n\n" + "\n".join(f"- {o['label']}" for o in options)
        return RagResponse(answer, list(sources), None, None, denied,
                           dialogue=plan.state("clarification", options))

    def _available_topics(self, plan, user):
        available = [s for s in self.list_documents(plan.department or "", user).sources
                     if not _is_catalog_source(s)]
        if plan.topic == "report":
            available = [s for s in available if re.search(r"report|forecast", s.title, re.I)]
        elif plan.topic == "policy":
            available = [s for s in available if re.search(r"policy|handbook", s.title, re.I)]
        options = document_options(available, plan.department)
        return [s for s in available if s.title in {o["label"] for o in options}], options

    def _document_response(self, question, user, plan, retrieval):
        from app.planner import query_words
        from app.versions import without_as_of

        sources = [s for s in retrieval.sources if period_matches(question, s)]
        if re.search(r"\bpdfs?\b", question, re.I):
            sources = [s for s in sources if Path(s.source).suffix.lower() == ".pdf"]
        topic = re.sub(r"\b(?:version\s+|v)\d+\b", "", without_as_of(question), flags=re.I)
        subjects = query_words(topic) - requested_departments(question) - {
            "company", "document", "file", "pdf", "copy", "copie", "get", "send", "download",
            "pull", "locate", "attach", "share", "bring", "need", "want", "all", "access", "together",
            "available", "authorized", "accessible", "open", "list", "source", "from", "see",
            "belonging", "related", "any", "every", "departmental", "internal", "entire"}
        departments = requested_departments(question)
        subjects = {w for w in subjects if normalize_domain_term(w) not in departments}
        scored = [(s, len(subjects & query_words(s.title))) for s in sources]
        best = max((score for _, score in scored), default=0)
        if best:
            sources = [s for s, score in scored if score == best]
        elif subjects:
            sources = []
        if not sources and not retrieval.denied_source_count:
            return self._clarify(question, user, plan, "I couldn't match that file. What title or department should I look for?")
        append_audit_event(self.settings.db_path, make_audit_event(
            user=user, question=question, status="document_list", source_count=len(sources),
            denied_source_count=retrieval.denied_source_count, sources=[s.source for s in sources]))
        return RagResponse(format_document_list(sources), sources, None, None,
                           retrieval.denied_source_count, dialogue=plan.state("documents"))

    def _semantic_search(self, query, user, timings):
        from app.planner import plan_question, candidates_for_plan

        start = perf_counter()
        candidates = self.retrieve(query, user, k=8, filter_sources=False).sources
        result = plan_question(query, candidates, user, self.settings)
        timings["planning_ms"] = (perf_counter() - start) * 1000
        from app.sessions import current_actor
        from app.storage import SQLiteStore

        # Reauthorize after waiting for the planner; a plan never grants access.
        with SQLiteStore(self.settings.db_path).connection() as db:
            current_actor(db, user)
        if not result.plan or result.plan.action == "clarify":
            return result, None
        chosen = candidates_for_plan(candidates, query, user)
        def identity(s):
            return s.source, s.page, s.content_hash, s.metadata_hash

        identities = {identity(chosen[i]) for i in result.plan.source_ids}
        current = self.retrieve(result.plan.query, user, k=8,
                                filter_sources=result.plan.action != "documents")
        sources = [s for s in current.sources if identity(s) in identities
                   and period_matches(query, s)]
        return result, RetrievalResult(sources, current.denied_source_count,
                                      current.rerank_status, current.rerank_ms)

    def _answer(self, question: str, user: UserProfile, timings, *, history=None) -> RagResponse:
        if not user.active:
            return RagResponse("Please sign in again.", [], "inactive_user", None)
        scope = check_question_scope(question)
        plan = resolve_question(question, user, history)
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

        # History can resolve an ordinary fragment, never override an explicit security block.
        conversational = scope.reason_code == "unknown" and (
            (plan.followup and contextual_fragment(question, history)) or natural_fragment(question)
        )
        if scope.reason_code == "unknown" and not conversational:
            # New company topics are discoverable without maintaining a question/keyword bank.
            words = _terms(question)
            conversational = any(words & _terms(s.title) for s in self.list_documents("", user).sources)
        if not scope.allowed and not conversational:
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

        query = plan.query
        try:
            query_as_of(query)
        except ValueError:
            return self._clarify(question, user, plan, "Which as-of date do you mean? Use one valid YYYY-MM-DD date.")

        from app.planner import document_intent

        if is_document_listing_request(question) or document_intent(question):
            retrieval = self.list_documents(question, user)
            return self._document_response(question, user, plan, retrieval)

        if plan.ambiguous_period:
            from app.comparison import compare_reports

            result = compare_reports(query, user, self.retrieve)
            if result:
                usage, sources = result
                append_audit_event(self.settings.db_path, make_audit_event(
                    user=user, question=question, status="answered", source_count=2,
                    sources=[s.source for s in sources]))
                return RagResponse(usage.answer, sources, None, usage,
                                   dialogue=replace(plan, planning={"status": "local", "action": "compare"}).state())
            return self._clarify(question, user, plan,
                                 "Which single quarter and year should I use? Please choose one reporting period at a time.")
        start = perf_counter()
        retrieval = self.retrieve(query, user)
        timings["retrieval_ms"] = (perf_counter() - start) * 1000
        timings["rerank_ms"] = getattr(retrieval, "rerank_ms", 0.0)
        sources = [s for s in retrieval.sources if period_matches(query, s)]
        denied = retrieval.denied_source_count
        words = dialogue_terms(question) - {"company", "marketing", "finance", "hr", "engineering", "legal"}
        broad_budget = plan.topic == "budget" and (
            (bool(words) and words <= {"budget", "allocation"})
            or (not words and plan.followup and bool(requested_departments(question)))
        )
        broad_report = plan.topic == "report" and bool(words) and words <= {"report", "financial", "results"}
        broad_policy = plan.topic == "policy" and bool(words) and words <= {"policy", "guideline", "rule"}
        broad_department = plan.department and not words and plan.topic == "general"
        if not denied and (broad_report or broad_policy or broad_department):
            related, options = self._available_topics(plan, user)
            return self._clarify(question, user, plan, "Which topic or document would you like help with?", related, options)
        if not denied and (broad_budget or plan.ambiguous_choice):
            options = budget_options(plan.department) if broad_budget else []
            if plan.ambiguous_choice:
                from app.dialogue import last_state

                options = last_state(history).get("options", [])
            if broad_budget and not plan.department:
                return self._clarify(question, user, plan, "Which department and reporting period is the budget for?")
            return self._clarify(
                question, user, plan,
                "Which of these did you mean?" if plan.ambiguous_choice else "What would you like to know about the budget?",
                sources=sources, options=options,
            )
        context_query, semantic_answer = plan.focus or query, False
        from app.planner import needs_semantic_plan, PlanningResult
        from app.local_intents import offline_intent, intent_query, supports_intent

        weak_sources = needs_semantic_plan(query, sources)
        live = self.settings.planner_mode == "auto" and self.settings.answer_mode != "extractive" and self.settings.groq_api_key
        local = offline_intent(query, user) if self.settings.planner_mode != "off" else None
        if (weak_sources or local) and not denied and self.settings.planner_mode != "off":
            if live and not local:
                result, planned = self._semantic_search(query, user, timings)
            else:
                result, planned = PlanningResult("local"), None
            plan = replace(plan, planning=result.summary())
            if result.plan and result.plan.action == "clarify":
                return self._clarify(question, user, plan, result.plan.clarification)
            if planned and planned.sources:
                if result.plan.action == "documents":
                    return self._document_response(question, user, plan,
                        replace(planned, sources=_dedupe_sources(planned.sources)))
                retrieval = planned
                sources = planned.sources
                context_query, semantic_answer = result.plan.query, True
            else:
                sources = []
                if local:
                    context_query = intent_query(query, local)
                    start = perf_counter()
                    retrieval = self.retrieve(context_query, user, k=8, filter_sources=False)
                    timings["planning_ms"] = timings.get("planning_ms", 0) + (perf_counter() - start) * 1000
                    matches = [s for s in retrieval.sources if supports_intent(s, query, local)
                               and period_matches(query, s)]
                    if len(matches) == 1:
                        sources, semantic_answer = matches, True
                        plan = replace(plan, planning={**result.summary(), "action": "local_search",
                                                       "retrieval_query": context_query})
                        context_query = local.focus
        if not sources and not denied:
            if quarter(query) or year(query) or plan.topic in {"report", "policy"}:
                related, options = self._available_topics(plan, user) if plan.topic in {"report", "policy"} else ([], [])
                period = " ".join(p for p in (quarter(query), year(query)) if p)
                missing = f"I couldn't find a matching {period + ' ' if period else ''}{'report' if plan.topic == 'report' else 'document'} in the available information."
                followup = " Which year do you mean?" if period and not year(query) else " Which document or topic do you mean?"
                if options:
                    followup += " I can also help with one of these:"
                return self._clarify(question, user, plan, missing + followup, related, options)
            # Semantic similarity suggests a topic, not proof of an answer. Confirm it first.
            candidates = self.retrieve(query, user, filter_sources=False).sources
            close = [s for s in candidates if s.distance is not None and s.distance <= 0.72
                     and not _is_catalog_source(s) and period_matches(query, s)]
            if close:
                options = document_options(close, plan.department)
                return self._clarify(question, user, plan, "Are you asking about one of these topics?", close, options)
        if not sources:
            answer = "I couldn't find that in the information available to me. Which topic, document, or reporting period do you mean?"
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
                dialogue=plan.state("clarification"),
            )
        sources = [replace(s, evidence_id=f"E{i+1}") for i, s in enumerate(sources)]
        context = build_llm_context(context_query, sources, overview=plan.overview)
        passages = [dict(source_id=s.evidence_id, title=s.title, page=s.page, version=s.version,
                         text=s.text if plan.overview else _compress_source_text(context_query, s.text))
                    for i, s in enumerate(sources)]
        answer_settings = self.settings.model_copy(update={"answer_format": "evidence"}) if semantic_answer else self.settings
        if answer_settings.answer_format == "evidence":
            context = "\n\n".join(
                f"Evidence ID: {p['source_id']}\nTitle: {p['title']}\n"
                f"Citation: {p['title']}" + (f", page {p['page']}" if p['page'] else "") +
                (f"\nVersion: {p['version']}" if p['version'] else "") + "\n" + p['text'] for p in passages)
        start = perf_counter()
        llm_answer = generate_answer(
            query, context, user, answer_settings,
            **({"extractive_query": context_query} if semantic_answer else {}),
            history=history if plan.followup else None, overview=plan.overview,
            evidence_sources=passages,
        )
        timings["generation_ms"] = (perf_counter() - start) * 1000
        if llm_answer.evidence:
            used = {e["source_id"] for e in llm_answer.evidence}
            sources = [s for s in sources if s.evidence_id in used]
        citations = sorted(
            {f"{source.title} (page {source.page})" for source in sources if source.page}
        )
        answer = llm_answer.answer
        if citations and llm_answer.response_type == "answer":
            answer += "\n\nSources: " + "; ".join(citations)
        append_audit_event(
            self.settings.db_path,
            make_audit_event(
                user=user,
                question=question,
                status="clarification" if llm_answer.response_type == "clarification" else "answered",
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
            dialogue=plan.state(llm_answer.response_type),
        )
