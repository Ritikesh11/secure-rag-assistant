"""Run via docker exec -i CONTAINER python - < scripts/container_smoke.py."""

import io
import json
import os
import platform
import tempfile
import time
import urllib.request
from pathlib import Path

from app.admin import upload_and_index
from app.auth import authenticate
from app.config import get_settings
from app.demo import DEMO_PASSWORDS
from app.ingest import get_collection, ingest, source_key
from app.rag import RagService
from app.rbac import DEMO_USERS
from app.storage import SQLiteStore


def main():
    settings = get_settings()
    assert settings.demo_mode and settings.answer_mode == "extractive"
    assert not settings.groq_api_key
    assert os.getuid() != 0
    for attempt in range(45):
        try:
            assert (
                urllib.request.urlopen("http://127.0.0.1:8501/_stcore/health", timeout=1).status
                == 200
            )
            break
        except (OSError, urllib.error.URLError):
            time.sleep(1)
    else:
        raise RuntimeError("Container did not become ready within 45 seconds.")
    for name in [".env", ".git", ".venv", "docs", "logs", ".local", "data/users.json"]:
        assert not (Path("/app") / name).exists(), name
    service = RagService(settings)
    count = service.collection_count()
    assert count == 38
    ingest(settings.sample_docs_dir)
    assert service.collection_count() == count
    maya = authenticate(
        "maya.marketing@northstar.local", DEMO_PASSWORDS["maya.marketing@northstar.local"]
    )
    assert maya is not None
    company = service.ask("What is the employee learning allowance?", maya)
    assert "USD 600" in company.answer and "page 2" in company.answer
    assert any(s.page == 2 and s.title == "Employee Handbook" for s in company.sources)
    assert company.usage.mode == "extractive" and company.usage.cost_usd == 0
    finance = service.ask(
        "Who approves emergency vendor payments?", DEMO_USERS["priya.finance@northstar.local"]
    )
    assert "two finance managers" in finance.answer and "page 2" in finance.answer
    denied = service.ask("Who approves finance emergency vendor payments?", maya)
    assert not denied.sources
    store = SQLiteStore(settings.db_path)
    assert store.counts() == {"users": 7, "usage": 2, "audit": 3, "feedback": 0}
    assert not settings.user_store_path.exists()
    assert not settings.usage_log_path.exists() and not settings.audit_log_path.exists()
    with store.connection() as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    upload = io.BytesIO(b"# Container upload\nThe marketing sandbox launch code is SUNRISE.")
    upload.name = "container-upload.md"
    with tempfile.TemporaryDirectory() as temporary:
        temp_settings = settings.model_copy(update={"upload_dir": Path(temporary) / "uploads"})
        path, chunks = upload_and_index(
            temp_settings,
            upload,
            "marketing",
            "confidential",
            actor=DEMO_USERS["arjun.admin@northstar.local"],
        )
        assert chunks == 1 and path.exists()
        try:
            upload_and_index(
                temp_settings,
                upload,
                "marketing",
                "confidential",
                actor=DEMO_USERS["arjun.admin@northstar.local"],
            )
            raise AssertionError("Duplicate upload accepted")
        except ValueError as error:
            assert "already present" in str(error)
        get_collection(settings).delete(where={"source": source_key(path)})
    assert service.collection_count() == count
    print(
        json.dumps(
            {
                "architecture": platform.machine(),
                "health": "passed",
                "non_root": True,
                "private_paths_absent": True,
                "chunks": count,
                "idempotent_indexing": "passed",
                "company_pdf_page": 2,
                "finance_pdf_page": 2,
                "denied_access": "passed",
                "upload_index_and_duplicate_detection": "passed",
                "mode": company.usage.mode,
                "sqlite_persistence": "passed",
                "sqlite_counts": store.counts(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
