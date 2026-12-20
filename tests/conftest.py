import pytest
from app.config import Settings
from app.rbac import DEFAULT_USER_RECORDS, save_user_records


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        groq_api_key=None,
        answer_mode="extractive",
        answer_format="text",
        rerank_mode="off",
        planner_mode="auto",
        planner_calls_per_day=20,
        planner_calls_global_per_day=60,
        chat_requests_per_minute=60,
        live_generations_per_day=100,
        live_generations_global_per_day=300,
        demo_mode=True,
        user_store_path=tmp_path / "users.json",
        database_path=tmp_path / "assistant.sqlite3",
        chroma_dir=tmp_path / "chroma",
        usage_log_path=tmp_path / "usage.csv",
        audit_log_path=tmp_path / "audit.csv",
        feedback_log_path=tmp_path / "feedback.csv",
        upload_dir=tmp_path / "uploads",
    )
    save_user_records(settings.db_path, DEFAULT_USER_RECORDS)
    monkeypatch.setattr("app.auth.get_settings", lambda: settings)
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    yield settings
