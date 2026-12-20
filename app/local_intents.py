"""Small, auditable offline vocabulary. Rules suggest search terms, never facts or ACLs."""

import re
from dataclasses import dataclass

from app.dialogue import multiple_periods, quarter, year
from app.guardrails import redact_pii
from app.quantities import numeric_constraints
from app.rbac import requested_departments
from app.versions import AS_OF, requested_version, without_as_of


@dataclass(frozen=True)
class Intent:
    subject: str
    cue: str
    title: str
    focus: str

    def matches(self, question):
        return all(
            re.search(r"\b(?:" + pattern + r")\b", question, re.I)
            for pattern in (self.subject, self.cue)
        )


INTENTS = (
    Intent(
        "apartment|home|wfh|telecommut(?:e|ing)",
        "job|work(?:ing)?|days?|wfh|telecommut(?:e|ing)",
        "remote work",
        "work remotely manager approval",
    ),
    Intent(
        "customer|client",
        "send|share|sharing|pass along|transfer|export",
        "customer data export procedure",
        "approve customer data export",
    ),
    Intent(
        "pay ?slip|paycheck|pay cheque|pay check",
        "error|mistake|incorrect|wrong|fix(?:ed)?|correct(?:ed)?|discrepancy",
        "payroll policy",
        "payroll correction requests submitted",
    ),
    Intent(
        "paid time off|pto|vacation",
        "days|annual|year|allowance",
        "benefits and leave",
        "days paid time off",
    ),
    Intent(
        "stay|lodging|hotel|accommodation",
        "night|reimburse|maximum|limit|how much",
        "travel policy",
        "hotels reimbursable per night",
    ),
    Intent(
        "computer|laptop",
        "broken|dead|died|stopped working|won't turn on",
        "equipment support",
        "report broken laptops service desk",
    ),
    Intent(
        "guest|visitor",
        "register|office|visiting|arriv(?:e|ing)",
        "office visitor",
        "sponsor register office visitors",
    ),
    Intent(
        "non.?disclosure|nda", "sign|signature", "nda signature", "sign approved company template"
    ),
    Intent(
        "prospects?|leads?", "sales|handoff|hand over", "lead handoff", "score leads handed sales"
    ),
    Intent(
        "backups?|database copies",
        "how long|keep|retention",
        "backup retention",
        "database backups retained",
    ),
)


def offline_intent(question, user):
    """Only handle a single recognized intent. Do not infer a metric, date or amount."""
    if multiple_periods(question) or requested_version(question):
        return None
    cleaned = without_as_of(question)
    if (
        re.search(r"\b(?:customer|client)\b", cleaned, re.I)
        and re.search(r"\bexports?\b", cleaned, re.I)
        and re.search(r"\b(?:how long|delete|retain|retention)\b", cleaned, re.I)
        and not numeric_constraints(cleaned)
        and not quarter(cleaned)
    ):
        return Intent("", "", "customer data export procedure", "delete exported copy after days")
    if (
        re.search(r"\b(?:customer|client)\b", cleaned, re.I)
        and re.search(r"\bexports?\b", cleaned, re.I)
        and re.search(r"\brows?\b", cleaned, re.I)
        and re.search(r"\b(?:limit|maximum|how many|cap)\b", cleaned, re.I)
        and not numeric_constraints(cleaned)
        and not quarter(cleaned)
    ):
        return Intent("", "", "customer data export procedure", "request rows maximum")
    if re.search(
        r"\b(?:budget|remaining|total|profit|margin|revenue|except|not|compare|versus|instead|tax|bonus|penalty|price)\b",
        cleaned,
        re.I,
    ):
        return None
    if quarter(cleaned) and re.search(
        r"\b(?:how did we do|how did we perform|how were our results)\b", cleaned, re.I
    ):
        if user.departments == ("finance",) or requested_departments(cleaned) == {"finance"}:
            if numeric_constraints(cleaned) - {year(cleaned)}:
                return None
            return Intent("", "", "financial report", "finance revenue operating margin")
    if numeric_constraints(cleaned) or quarter(cleaned):
        return None
    hits = [intent for intent in INTENTS if intent.matches(cleaned)]
    if len(hits) != 1:
        return None
    intent = hits[0]
    if intent.title == "customer data export procedure" and not (
        re.search(r"\b(?:records?|data|details|information|list)\b", cleaned, re.I)
        and re.search(
            r"\b(?:approve|approves|approval|permission|sign off|authori[zs]e)\b", cleaned, re.I
        )
    ):
        return None
    return intent


def intent_query(question, intent):
    date = AS_OF.search(question)
    terms = " ".join(dict.fromkeys((intent.title + " " + intent.focus).split()))
    parts = [terms, quarter(question), year(question), date[0] if date else ""]
    return redact_pii(" ".join(p for p in parts if p))


def supports_intent(source, question, intent):
    from app.planner import query_words

    explicit = requested_departments(question)
    return (
        (not explicit or source.department in explicit)
        and query_words(intent.title) <= query_words(source.title)
        and len(query_words(intent.focus) & query_words(source.text)) >= 2
    )
