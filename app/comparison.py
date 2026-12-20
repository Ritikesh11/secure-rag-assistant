"""Two explicit quarters, one year, and source-literal finance figures only."""

import re
from dataclasses import replace
from decimal import Decimal

from app.dialogue import QUARTER_PATTERN, quarter, year
from app.llm import LlmAnswer
from app.rbac import can_access_department, requested_departments
from app.versions import query_as_of, requested_version

FIGURES = re.compile(
    r"\b(Q[1-4])\s+(\d{4})\s+revenue of USD (\d+(?:\.\d+)?)M and operating margin of (\d+(?:\.\d+)?)%(?=[.\s]|$)",
    re.I,
)


def compare_reports(question, user, retrieve):
    text = question.lower()
    if not re.search(r"\b(compare|comparison|vs|versus|change|difference)\b", text):
        return None
    if not can_access_department(user, "finance") or requested_departments(text) - {"finance"}:
        return None
    if query_as_of(text) or requested_version(text):
        return None
    periods = [quarter(m[0]) for m in re.finditer(QUARTER_PATTERN, text)]
    if (
        len(periods) != 2
        or len(set(periods)) != 2
        or len(set(re.findall(r"\b(?:19|20)\d{2}\b", text))) != 1
    ):
        return None
    # Never substitute the available metrics for a request about an unsupported one.
    remaining = re.sub(QUARTER_PATTERN, "", text)
    vocabulary = set(
        "compare comparison vs versus change difference show give me please what was is did how do we perform our the of in for from to between and with finance financial results report reports revenue operating margin margins performance".split()
    )
    if set(re.findall(r"\w+", remaining)) - vocabulary - {year(text)}:
        return None
    sources, observations, evidence = [], [], []
    for i, period in enumerate(periods, 1):
        lookup = f"{period} {year(text)} financial report revenue operating margin"
        results = retrieve(lookup, user, k=20, filter_sources=False)
        matches = []
        for s in results.sources:
            if (
                s.department != "finance"
                or s.title.lower() != f"{period} {year(text)} financial report".lower()
            ):
                continue
            for m in FIGURES.finditer(s.text):
                if (m[1].upper(), m[2]) == (period, year(text)):
                    matches.append((s, m))
        if len(matches) != 1:
            return None
        source, match = matches[0]
        ident = f"E{i}"
        sources.append(replace(source, evidence_id=ident))
        observations.append((Decimal(match[3]), Decimal(match[4])))
        evidence.append(
            dict(
                source_id=ident,
                title=source.title,
                page=source.page,
                version=source.version,
                claim=match[0],
                quote=match[0],
            )
        )
    first, second = observations
    lines = [f"{periods[0]} to {periods[1]} {year(text)} [E1, E2]"]
    if "revenue" in text or "margin" not in text:
        lines.append(
            f"Revenue: USD {first[0]}M to USD {second[0]}M ({second[0] - first[0]:+}M USD)."
        )
    if "margin" in text or "revenue" not in text:
        lines.append(
            f"Operating margin: {first[1]}% to {second[1]}% ({second[1] - first[1]:+} percentage points)."
        )
    return LlmAnswer(
        "\n\n".join(lines),
        0,
        0,
        0,
        "local_calculation",
        evidence=evidence,
        evidence_status="calculated",
    ), sources
