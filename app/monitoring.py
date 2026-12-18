from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from app.guardrails import redact_pii
from app.storage import SQLiteStore


MODEL_PRICES_PER_1K_TOKENS = {
    # Published list prices checked December 9, 2026; not charges to a Free account.
    "openai/gpt-oss-20b": {"input": 0.00017, "output": 0.00036},
    "openai/gpt-oss-120b": {"input": 0.00033, "output": 0.00071},
    "llama-3.1-8b-instant": {"input": 0.00005, "output": 0.00008},
    "llama-3.3-70b-versatile": {"input": 0.00059, "output": 0.00079},
}


@dataclass(frozen=True)
class UsageEvent:
    user_email: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_cost_usd: float
    question: str
    mode: str = "live_llm"
    error_code: str = ""


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    prices = MODEL_PRICES_PER_1K_TOKENS.get(
        model,
        {"input": 0.0001, "output": 0.0001},
    )
    return round(
        (prompt_tokens / 1000 * prices["input"]) + (completion_tokens / 1000 * prices["output"]),
        6,
    )


def append_usage_event(path: Path, event: UsageEvent) -> None:
    SQLiteStore(path).append_log(
        "usage",
        {
            "timestamp": datetime.now(UTC).isoformat(),
            "user_email": event.user_email,
            "model": event.model,
            "prompt_tokens": event.prompt_tokens,
            "completion_tokens": event.completion_tokens,
            "total_cost_usd": event.total_cost_usd,
            "question": redact_pii(event.question[:500]),
            "mode": event.mode,
            "error_code": event.error_code,
        },
    )
