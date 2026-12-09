from types import SimpleNamespace
import httpx
from groq import AuthenticationError
from app.llm import generate_answer
from app.rbac import DEMO_USERS


def test_extractive_no_tokens_or_api_cost(isolated_runtime):
    result = generate_answer(
        "remote policy",
        "Employees may work remote three days weekly.",
        DEMO_USERS["maya.marketing@northstar.local"],
        isolated_runtime,
    )
    assert result.mode == "extractive" and result.cost_usd == 0
    assert result.prompt_tokens == result.completion_tokens == 0


def test_expired_key_falls_back_with_explicit_mode(isolated_runtime, monkeypatch):
    class Broken:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=self)

        def create(self, **kwargs):
            response = httpx.Response(401, request=httpx.Request("POST", "https://api.groq.com"))
            raise AuthenticationError("expired", response=response, body={})

    monkeypatch.setattr("app.llm.Groq", Broken)
    settings = isolated_runtime.model_copy(
        update={"groq_api_key": "synthetic-test-key", "answer_mode": "auto"}
    )
    result = generate_answer(
        "remote policy",
        "Employees may work remote three days weekly.",
        DEMO_USERS["maya.marketing@northstar.local"],
        settings,
    )
    assert result.mode == "fallback" and result.error_code == "401"
    assert result.cost_usd == 0 and "three days" in result.answer


def test_live_answer_uses_returned_usage_and_redacts(isolated_runtime, monkeypatch):
    class Client:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=self)

        def create(self, **kwargs):
            assert (
                "jane@example.com"
                not in kwargs["messages"][1]["content"].split("Authorized context:")[1]
            )
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(message=SimpleNamespace(content="Contact jane@example.com"))
                ],
                usage=SimpleNamespace(prompt_tokens=100, completion_tokens=10),
            )

    monkeypatch.setattr("app.llm.Groq", Client)
    result = generate_answer(
        "Who?",
        "Contact jane@example.com",
        DEMO_USERS["maya.marketing@northstar.local"],
        isolated_runtime.model_copy(
            update={"groq_api_key": "synthetic-test-key", "answer_mode": "live"}
        ),
    )
    assert result.mode == "live_llm" and result.prompt_tokens == 100
    assert "jane@example.com" not in result.answer


def test_empty_successful_api_response_keeps_consumed_tokens(isolated_runtime, monkeypatch):
    class Client:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=self)

        def create(self, **kwargs):
            assert "maya.marketing@" not in str(kwargs["messages"])
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=""))],
                usage=SimpleNamespace(prompt_tokens=100, completion_tokens=800),
            )

    monkeypatch.setattr("app.llm.Groq", Client)
    result = generate_answer(
        "remote policy",
        "Remote work requires manager approval.",
        DEMO_USERS["maya.marketing@northstar.local"],
        isolated_runtime.model_copy(
            update={"groq_api_key": "synthetic-test-key", "answer_mode": "auto"}
        ),
    )
    assert result.mode == "fallback_after_api" and result.prompt_tokens == 100
    assert result.completion_tokens == 800 and result.cost_usd > 0
