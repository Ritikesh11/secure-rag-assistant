from dataclasses import dataclass
import sqlite3

from app.config import Settings
from app.storage import SQLiteStore


@dataclass(frozen=True)
class HealthCheck:
    name: str
    ok: bool
    detail: str


def collect_health_checks(settings: Settings, collection_count: int | None) -> list[HealthCheck]:
    try:
        with SQLiteStore(settings.db_path).connection() as connection:
            storage_ok = connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except (sqlite3.Error, ValueError, OSError):
        storage_ok = False
    return [
        HealthCheck(
            "Vector index",
            bool(collection_count),
            f"{collection_count or 0} chunks indexed",
        ),
        HealthCheck(
            "LLM credentials",
            bool(settings.groq_api_key),
            "Groq API key configured" if settings.groq_api_key else "Using local fallback answers",
        ),
        HealthCheck(
            "SQLite storage",
            storage_ok,
            str(settings.db_path) if storage_ok else "Database needs attention",
        ),
    ]
