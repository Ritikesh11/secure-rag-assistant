import os
from app.bootstrap import initialize_users
from app.config import get_settings
from app.ingest import ingest
from app.storage import SQLiteStore


def main():
    settings = get_settings()
    initialize_users(settings)
    if not SQLiteStore(settings.db_path).load_users():
        raise SystemExit(
            "No users configured. Enable DEMO_MODE only for a synthetic local demo, or bootstrap an administrator."
        )
    ingest(settings.sample_docs_dir)
    if settings.upload_dir.exists():
        ingest(settings.upload_dir)
    os.execvp("streamlit", ["streamlit", "run", "streamlit_app.py", "--server.headless=true"])


if __name__ == "__main__":
    main()
