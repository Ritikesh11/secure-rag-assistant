"""Validate source identity and quoted support, not semantic entailment or factual truth."""

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.guardrails import redact_pii


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(pattern=r"^E[1-9][0-9]*$")
    quote: str = Field(min_length=5, max_length=1200)


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=1200)
    references: list[Reference] = Field(min_length=1, max_length=4)


class EvidenceAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["answer", "clarification"]
    claims: list[Claim] = Field(max_length=6)
    follow_up: str = Field(max_length=1000)

    @model_validator(mode="after")
    def consistent(self):
        if self.status == "answer" and (not self.claims or self.follow_up.strip()):
            raise ValueError("An answer requires supported claims and no follow-up.")
        if self.status == "clarification" and (self.claims or not self.follow_up.strip()):
            raise ValueError("A clarification requires a follow-up and no asserted claims.")
        return self


def normalize(text):
    return " ".join(text.split())


def response_format():
    schema = EvidenceAnswer.model_json_schema()

    def simplify(value):
        if isinstance(value, dict):
            return {
                key: simplify(item)
                for key, item in value.items()
                if key not in {"minLength", "maxLength", "minItems", "maxItems", "pattern", "title"}
            }
        if isinstance(value, list):
            return [simplify(item) for item in value]
        return value

    return {
        "type": "json_schema",
        "json_schema": {"name": "grounded_answer", "strict": True, "schema": simplify(schema)},
    }


def validate_answer(content, passages):
    if len(content) > 20000:
        raise ValueError("Oversized evidence response.")
    result = EvidenceAnswer.model_validate(json.loads(content))
    by_id = {p["source_id"]: p for p in passages}
    evidence, sentences = [], []
    for claim in result.claims:
        identifiers = []
        for reference in claim.references:
            source = by_id.get(reference.source_id)
            quote = normalize(reference.quote)
            if not source or len(quote) < 5 or quote not in normalize(source["text"]):
                raise ValueError("The claimed supporting quote is not in supplied context.")
            identifiers.append(reference.source_id)
            evidence.append(
                {
                    "claim": redact_pii(claim.text),
                    "source_id": reference.source_id,
                    "quote": redact_pii(reference.quote),
                    "title": source["title"],
                    "page": source.get("page"),
                    "version": source.get("version", 0),
                }
            )
        sentences.append(
            redact_pii(claim.text) + " [" + ", ".join(dict.fromkeys(identifiers)) + "]"
        )
    if result.status == "clarification":
        return redact_pii(result.follow_up), [], "clarification"
    return " ".join(sentences), evidence, "answer"


def extractive_evidence(answer, passages):
    evidence = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", answer):
        if len(sentence.strip()) < 5:
            continue
        for source in passages:
            if normalize(sentence) in normalize(source["text"]):
                evidence.append(
                    {
                        "claim": sentence,
                        "source_id": source["source_id"],
                        "quote": sentence,
                        "title": source["title"],
                        "page": source.get("page"),
                        "version": source.get("version", 0),
                    }
                )
                break
    return evidence[:6]
