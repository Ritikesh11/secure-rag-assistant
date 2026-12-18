from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


load_dotenv()


class Settings(BaseSettings):
    app_env: str = "local"
    groq_api_key: str | None = None
    groq_model: str = "openai/gpt-oss-20b"
    demo_mode: bool = False
    answer_mode: str = "auto"
    retrieval_mode: Literal["vector", "keyword", "hybrid"] = "hybrid"
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = Field(default=None, repr=False)
    embedding_model: str = "all-MiniLM-L6-v2"
    chroma_dir: Path = Path("./chroma_db")
    collection_name: str = "northstar_internal_docs"
    sample_docs_dir: Path = Path("./data/sample_docs")
    user_store_path: Path = Path("./.runtime/users.json")
    database_path: Path | None = None
    upload_dir: Path = Path("./data/uploads")
    usage_log_path: Path = Path("./logs/usage.csv")
    audit_log_path: Path = Path("./logs/audit.csv")
    feedback_log_path: Path = Path("./logs/feedback.csv")
    cost_alert_daily_usd: float = Field(default=5.0, ge=0)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def db_path(self) -> Path:
        return self.database_path or self.user_store_path.with_name("assistant.sqlite3")


@lru_cache
def get_settings() -> Settings:
    return Settings()
