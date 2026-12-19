import json
from types import SimpleNamespace

import pytest

from app.evidence import extractive_evidence, response_format, validate_answer
from app.llm import generate_answer
from app.rbac import DEMO_USERS
from app.storage import SQLiteStore

PASSAGES = [
    dict(
        source_id="E1",
        title="Remote Work Policy",
        page=2,
        version=1,
        text="Employees may work remotely up to three days per week with manager approval.",
    )
]


def payload(quote=None, source_id="E1"):
    return json.dumps(
        dict(
            status="answer",
            follow_up="",
            claims=[
                dict(
                    text="Remote work is allowed up to three days weekly with manager approval.",
                    references=[dict(source_id=source_id, quote=quote or PASSAGES[0]["text"])],
                )
            ],
        )
    )


def test_quotes_and_source_identifiers_are_checked():
    answer, evidence, kind = validate_answer(payload(), PASSAGES)
    assert kind == "answer" and "[E1]" in answer
    assert evidence[0]["page"] == 2 and evidence[0]["version"] == 1
    for content in [payload("Employees can work from home every day."), payload(source_id="E999")]:
        with pytest.raises(ValueError):
            validate_answer(content, PASSAGES)


def test_clarification_is_not_rendered_as_supported_fact():
    value = json.dumps(
        dict(status="clarification", claims=[], follow_up="Which policy year do you mean?")
    )
    answer, evidence, kind = validate_answer(value, PASSAGES)
    assert kind == "clarification" and not evidence and answer.endswith("?")
    with pytest.raises(ValueError):
        validate_answer(json.dumps(dict(status="answer", claims=[], follow_up="")), PASSAGES)


@pytest.mark.parametrize("field", ["quote", "claim"])
def test_blank_support_or_claim_cannot_be_labeled_source_validated(field):
    value = json.loads(payload())
    if field == "quote":
        value["claims"][0]["references"][0]["quote"] = " \t\n  "
    else:
        value["claims"][0]["text"] = " \t\n  "
    with pytest.raises(ValueError):
        validate_answer(json.dumps(value), PASSAGES)


def test_extractive_quotes_are_literal_and_do_not_fabricate_evidence():
    assert extractive_evidence(PASSAGES[0]["text"], PASSAGES)[0]["source_id"] == "E1"
    assert not extractive_evidence("Salary was USD 99999.", PASSAGES)


def test_schema_uses_strict_objects_and_required_fields():
    schema = response_format()["json_schema"]
    assert schema["strict"] is True
    assert schema["schema"]["additionalProperties"] is False
    assert set(schema["schema"]["required"]) == {"status", "claims", "follow_up"}


@pytest.mark.parametrize("valid", [True, False])
def test_live_evidence_validation_preserves_real_usage(isolated_runtime, monkeypatch, valid):
    class Client:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=self)

        def create(self, **kwargs):
            assert kwargs["response_format"]["json_schema"]["strict"]
            assert kwargs["reasoning_effort"] == "low"
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=payload(None if valid else "A made up supporting quote.")
                        )
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=300, completion_tokens=200),
            )

    monkeypatch.setattr("app.llm.Groq", Client)
    settings = isolated_runtime.model_copy(
        update={
            "groq_api_key": "synthetic-test-key",
            "answer_mode": "auto",
            "answer_format": "evidence",
        }
    )
    result = generate_answer(
        "remote work policy",
        PASSAGES[0]["text"],
        DEMO_USERS["maya.marketing@northstar.local"],
        settings,
        evidence_sources=PASSAGES,
    )
    assert result.prompt_tokens == 300 and result.completion_tokens == 200
    assert result.evidence
    assert result.mode == ("live_llm" if valid else "fallback_after_api")
    assert result.evidence_status == ("source_validated" if valid else "rejected")
    if not valid:
        assert result.error_code == "invalid_evidence"
        assert (
            SQLiteStore(settings.db_path).read_logs("usage")[0]["error_code"] == "invalid_evidence"
        )
