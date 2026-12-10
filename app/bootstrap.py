"""Idempotent runtime initialization. No credentials are seeded outside demo mode."""

import argparse
from pathlib import Path

from app.config import get_settings
from app.rbac import DEFAULT_USER_RECORDS, load_user_records, save_user_records


def initialize_users(settings) -> None:
    if settings.user_store_path.exists():
        # Remove legacy hints without changing profiles, passwords or roles.
        records = load_user_records(settings.user_store_path)
        save_user_records(settings.user_store_path, records)
        return
    if settings.demo_mode:
        from app.auth import hash_password
        from app.demo import DEMO_PASSWORDS

        records = {email: dict(record) for email, record in DEFAULT_USER_RECORDS.items()}
        for email, record in records.items():
            record["password_hash"] = hash_password(DEMO_PASSWORDS[email])
        save_user_records(settings.user_store_path, records)
    elif settings.bootstrap_admin_email and settings.bootstrap_admin_password:
        from app.auth import hash_password, validate_password

        validate_password(settings.bootstrap_admin_password)
        email = settings.bootstrap_admin_email.strip().lower()
        if "@" not in email:
            raise ValueError("Set a valid BOOTSTRAP_ADMIN_EMAIL.")
        save_user_records(
            settings.user_store_path,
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
        if settings.user_store_path.exists():
            raise SystemExit("Target user store exists; migration refused to overwrite it.")
        save_user_records(settings.user_store_path, load_user_records(args.migrate_users))
    initialize_users(settings)
    if args.index:
        from app.ingest import ingest

        print(f"Indexed {ingest(settings.sample_docs_dir)} sample chunks.")
        if settings.upload_dir.exists():
            print(f"Indexed {ingest(settings.upload_dir)} uploaded chunks.")


if __name__ == "__main__":
    main()
