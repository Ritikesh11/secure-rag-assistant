"""Idempotent runtime initialization. No credentials are seeded outside demo mode."""

import argparse
from pathlib import Path

from app.config import get_settings
from app.rbac import DEFAULT_USER_RECORDS
from app.migrate import migrate_legacy
from app.storage import SQLiteStore


def initialize_users(settings) -> None:
    migrate_legacy(settings)
    store = SQLiteStore(settings.db_path)
    if store.users_initialized():
        return
    if settings.demo_mode:
        from app.auth import hash_password
        from app.demo import DEMO_PASSWORDS

        records = {email: dict(record) for email, record in DEFAULT_USER_RECORDS.items()}
        for email, record in records.items():
            record["password_hash"] = hash_password(DEMO_PASSWORDS[email])
        store.seed_users(records)
    elif settings.bootstrap_admin_email and settings.bootstrap_admin_password:
        from app.auth import hash_password, validate_password

        validate_password(settings.bootstrap_admin_password)
        email = settings.bootstrap_admin_email.strip().lower()
        if "@" not in email:
            raise ValueError("Set a valid BOOTSTRAP_ADMIN_EMAIL.")
        store.seed_users(
            {
                email: {
                    "email": email,
                    "display_name": "Administrator",
                    "title": "Administrator",
                    "role": "admin",
                    "departments": ["all"],
                    "active": True,
                    "password_hash": hash_password(settings.bootstrap_admin_password),
                    "auth_version": 0,
                }
            },
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", action="store_true")
    parser.add_argument("--migrate-users", type=Path)
    args = parser.parse_args()
    settings = get_settings()
    if args.migrate_users:
        if SQLiteStore(settings.db_path).users_initialized():
            raise SystemExit("Target user store exists; migration refused to overwrite it.")
        settings = settings.model_copy(
            update={"user_store_path": args.migrate_users, "database_path": settings.db_path}
        )
    initialize_users(settings)
    if args.index:
        from app.ingest import ingest

        print(f"Indexed {ingest(settings.sample_docs_dir)} sample chunks.")
        if settings.upload_dir.exists():
            print(f"Indexed {ingest(settings.upload_dir)} uploaded chunks.")


if __name__ == "__main__":
    main()
