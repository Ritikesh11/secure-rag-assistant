"""Bounded conversational query resolution. History never grants document access."""

import re
from dataclasses import dataclass, field

from app.guardrails import normalize_domain_term
from app.rbac import requested_departments
from app.versions import AS_OF, without_as_of

MAX_QUERY_CHARS = 2400
ORDINALS = {
    "first": 0,
    "1": 0,
    "1st": 0,
    "second": 1,
    "2": 1,
    "2nd": 1,
    "third": 2,
    "3": 2,
    "3rd": 2,
    "fourth": 3,
    "4": 3,
    "4th": 3,
}
QUARTER_WORDS = {
    "first": "1",
    "one": "1",
    "1st": "1",
    "second": "2",
    "two": "2",
    "2nd": "2",
    "third": "3",
    "three": "3",
    "3rd": "3",
    "fourth": "4",
    "four": "4",
    "4th": "4",
}
FILLER = {
    "a",
    "an",
    "the",
    "is",
    "are",
    "was",
    "were",
    "what",
    "which",
    "how",
    "when",
    "where",
    "who",
    "can",
    "could",
    "would",
    "i",
    "we",
    "our",
    "my",
    "me",
    "you",
    "do",
    "does",
    "did",
    "about",
    "for",
    "of",
    "to",
    "in",
    "and",
    "or",
    "please",
    "give",
    "show",
    "tell",
    "get",
    "find",
    "fetch",
    "need",
    "want",
    "know",
    "more",
    "that",
    "it",
    "those",
    "this",
    "only",
    "same",
    "them",
    "one",
    "yes",
    "ok",
    "help",
    "understand",
    "with",
    "on",
    "have",
    "has",
    "s",
    "whats",
    "team",
    "department",
    "dept",
    "information",
    "info",
}
TOPIC_WORDS = {
    "budget": {"budget", "allocation", "spend", "expense", "priorities", "priority"},
    "report": {"report", "results", "financial"},
    "policy": {"policy", "guideline", "rule", "remote", "leave", "vacation"},
}
SUBJECTS = [
    {"remote", "home"},
    {"leave", "vacation", "parental"},
    {"travel", "hotel"},
    {"payroll", "salary", "compensation"},
    {"security", "incident"},
    {"learning", "allowance"},
    {"equipment", "laptop"},
    {"onboarding"},
    {"finance", "financial", "revenue", "margin", "profit"},
]
QUARTER_PATTERN = r"\b(?:q\s*[1-4]|quarter\s+(?:[1-4]|one|two|three|four|first|second|third|fourth|1st|2nd|3rd|4th)|(?:first|second|third|fourth|1st|2nd|3rd|4th)\s+quarter)\b"


def terms(text):
    return {
        normalize_domain_term(word)
        for word in re.findall(r"[a-zA-Z0-9]+", text.lower())
        if word.lower() not in FILLER
    }


def quarter(text):
    normalized = text.lower()
    match = re.search(r"\bq\s*([1-4])\b", normalized)
    if match:
        return "Q" + match[1]
    for word, value in QUARTER_WORDS.items():
        if re.search(r"\b" + word + r"\s+quarter\b|\bquarter\s+" + word + r"\b", normalized):
            return "Q" + value
    match = re.search(r"\bquarter\s+([1-4])\b", normalized)
    return "Q" + match[1] if match else None


def year(text):
    match = re.search(r"\b(?:19|20)\d{2}\b", without_as_of(text))
    return match[0] if match else None


def multiple_periods(text):
    text = without_as_of(text)
    quarters = {quarter(match[0]) for match in re.finditer(QUARTER_PATTERN, text, re.I)}
    years = set(re.findall(r"\b(?:19|20)\d{2}\b", text))
    return len(quarters) > 1 or len(years) > 1


def period_matches(question, source):
    question = without_as_of(question)
    if multiple_periods(question):
        return False
    wanted_quarter, wanted_year = quarter(question), year(question)
    titled_quarter = quarter(source.title)
    titled_year = year(source.title)
    return (not wanted_quarter or (titled_quarter or quarter(source.text)) == wanted_quarter) and (
        not wanted_year or (titled_year or year(source.text)) == wanted_year
    )


def topic_for(text):
    words = terms(text)
    for topic, vocabulary in TOPIC_WORDS.items():
        if words & vocabulary:
            return topic
    return "general"


def last_state(history):
    for message in reversed((history or [])[-12:]):
        if message.get("role") != "assistant":
            continue
        state = message.get("dialogue") or {}
        if state.get("version") == 1:
            if state.get("response_type") not in {"answer", "clarification"}:
                return {}
            return (
                state
                if isinstance(state.get("query"), str) and len(state["query"]) <= MAX_QUERY_CHARS
                else {}
            )
        # Old saved, source-backed turns can still anchor a follow-up.
        if message.get("sources") and message.get("question") and not message.get("listing"):
            return {
                "query": message["question"],
                "topic": topic_for(message["question"]),
                "response_type": "answer",
                "options": [],
            }
        return {}
    return {}


@dataclass(frozen=True)
class QueryPlan:
    query: str
    topic: str
    department: str | None
    followup: bool = False
    overview: bool = False
    focus: str | None = None
    ambiguous_choice: bool = False
    ambiguous_period: bool = False
    planning: dict = field(default_factory=dict)

    def state(self, response_type="answer", options=()):
        state = {
            "version": 1,
            "response_type": response_type,
            "query": self.query,
            "topic": self.topic,
            "department": self.department,
            "overview": self.overview,
            "options": list(options)[:4],
        }
        if self.planning:
            state["planning"] = self.planning
        return state


def option_choice(text, options):
    cleaned = " ".join(re.findall(r"\w+", text.lower()))
    for word, index in ORDINALS.items():
        if cleaned in {word, "the " + word, "the " + word + " one", word + " one"}:
            return options[index] if index < len(options) else None
    if cleaned in {"yes", "that one", "it", "that"}:
        return options[0] if len(options) == 1 else None
    scores = []
    words = terms(text) - {"report", "policy", "document", "file", "budget"}
    for option in options:
        label = option.get("label", "")
        if cleaned == " ".join(re.findall(r"\w+", label.lower())):
            return option
        score = len(words & terms(label))
        if score:
            scores.append((score, option))
    scores.sort(key=lambda pair: pair[0], reverse=True)
    return scores[0][1] if scores and (len(scores) == 1 or scores[0][0] > scores[1][0]) else None


def resolve_question(question, user, history=None):
    raw = question.strip()
    prior = last_state(history)
    current_topic = topic_for(raw)
    explicit = requested_departments(raw)
    prior_query = str(prior.get("query", ""))
    options = [
        o
        for o in prior.get("options", [])[:4]
        if isinstance(o, dict) and isinstance(o.get("query"), str) and len(o["query"]) <= 2000
    ]
    starts_new = bool(
        re.match(
            r"^(?:what is|what are|how do|how much|give(?: me)?|show(?: me)?|tell me about)\b",
            raw.lower(),
        )
    )
    changes_topic = current_topic != "general" and prior.get("topic") not in {None, current_topic}
    changes_department = bool(
        explicit and prior.get("department") and prior["department"] not in explicit
    )
    current_subjects = {i for i, vocabulary in enumerate(SUBJECTS) if terms(raw) & vocabulary}
    prior_subjects = {i for i, vocabulary in enumerate(SUBJECTS) if terms(prior_query) & vocabulary}
    changes_subject = bool(
        current_subjects and prior_subjects and not current_subjects & prior_subjects
    )
    reference = bool(re.search(r"\b(?:that|it|those|same|them)\b", raw.lower()))
    fragment = len(raw.split()) <= 8 and not (starts_new and not reference)
    followup = bool(
        prior_query
        and (fragment or reference)
        and not changes_topic
        and not changes_department
        and not changes_subject
    )
    selected = option_choice(raw, options) if followup else None
    query, focus = raw, None
    overview = bool(
        re.search(r"\b(?:summari[sz]e|summary|overview|tell me more|more detail)\b", raw.lower())
    )
    if followup:
        query = selected["query"] if selected else prior_query
        if AS_OF.search(raw):
            query = without_as_of(query)
        if quarter(raw):
            query = re.sub(QUARTER_PATTERN, "", query, flags=re.I)
        if year(raw):
            dates = AS_OF.findall(query)
            query = re.sub(r"\b(?:19|20)\d{2}\b", "", without_as_of(query))
            query += "".join(" as of " + day for day in dates)
        if selected:
            selection_terms = terms(selected["label"]) | set(ORDINALS) | set(QUARTER_WORDS)
            selection_terms |= {quarter(raw).lower() if quarter(raw) else "", year(raw)}
            detail = terms(raw) - selection_terms
            overview = overview or (bool(selected.get("overview", False)) and not detail)
            if detail:
                focus = raw
        elif terms(raw) and not (quarter(raw) or year(raw)):
            focus = raw
        # Keep the latest message and reserve room for an inferred department prefix.
        history_room = max(0, MAX_QUERY_CHARS - len(raw) - 33)
        query = query[:history_room] + " " + raw
    if re.search(r"\bonly\b", raw.lower()):
        focus = raw
    query = re.sub(r"\bwork(?:ing)? from home\b", "remote work", query, flags=re.I)
    query = " ".join(query.split())[:MAX_QUERY_CHARS]
    topic = topic_for(query)
    departments = requested_departments(query)
    department = next(iter(departments)) if len(departments) == 1 else None
    if (
        not departments
        and topic in {"budget", "report"}
        and not user.is_executive
        and len(user.departments) == 1
    ):
        department = user.departments[0]
        query = department + " " + query
    if topic == "report" and not (
        terms(raw) & {"revenue", "margin", "profit", "target", "forecast"}
    ):
        overview = True
    ambiguous = bool(
        followup
        and options
        and not selected
        and raw.lower() in {"yes", "that", "that one", "it", "the report", "the policy"}
    )
    return QueryPlan(
        query, topic, department, followup, overview, focus, ambiguous, multiple_periods(query)
    )


def budget_options(department):
    prefix = department or "company"
    return [
        {
            "label": "Recorded campaign spending"
            if department == "marketing"
            else "Recorded spending",
            "query": prefix + " recorded campaign spending"
            if department == "marketing"
            else prefix + " expenses spending",
        },
        {"label": "Planned budget priorities", "query": prefix + " next budget priorities"},
        {"label": "Budget approval limits", "query": prefix + " budget approval limits"},
    ]


def document_options(sources, department=None):
    result, seen = [], set()
    for source in sources:
        if source.source not in seen:
            seen.add(source.source)
            result.append(
                {
                    "label": source.title,
                    "query": (department + " " if department else "") + source.title,
                    "overview": True,
                }
            )
    return result[:4]


def natural_fragment(text):
    words = re.findall(r"[a-zA-Z]+", text.lower())
    return bool(
        set(words)
        & {
            "what",
            "which",
            "how",
            "tell",
            "give",
            "show",
            "help",
            "more",
            "yes",
            "no",
            "summarize",
            "summarise",
            "explain",
            "overview",
            "is", "are", "am", "may", "should", "would",
            "who", "when", "where", "why", "can", "could", "does", "do", "did",
        }
    )


def contextual_fragment(text, history):
    state = last_state(history)
    return bool(
        state
        and (
            option_choice(text, state.get("options", []))
            or quarter(text)
            or year(text)
            or re.fullmatch(
                r"(?:it|that|that one|those|them|summary|summari[sz]e|overview)", text.strip(), re.I
            )
            or natural_fragment(text)
        )
    )
