import hashlib
import hmac
import secrets
from dataclasses import dataclass

from app.config import get_settings
from app.rbac import UserProfile, load_user_records, records_to_profiles
from app.storage import SQLiteStore

ITERATIONS = 600_000


@dataclass(frozen=True)
class DemoCredential:
    email: str
    demo_password: str


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        if encoded.startswith("pbkdf2_sha256$"):
            _, rounds, salt, expected = encoded.split("$")
            rounds = int(rounds)
            if not 100_000 <= rounds <= 2_000_000:
                return False
            actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), rounds)
            return hmac.compare_digest(actual.hex(), expected)
        # Old SHA-256 records are upgraded immediately after successful login.
        return len(encoded) == 64 and hmac.compare_digest(
            hashlib.sha256(password.encode()).hexdigest(), encoded
        )
    except (ValueError, TypeError):
        return False


def validate_password(password: str) -> None:
    if len(password) < 12 or len(password) > 128:
        raise ValueError("Use a password between 12 and 128 characters.")


def authenticate(email: str, password: str, settings=None) -> UserProfile | None:
    settings = settings or get_settings()
    store = SQLiteStore(settings.db_path)
    if not store.users_initialized():
        from app.migrate import migrate_legacy

        migrate_legacy(settings)
    records = store.load_users()
    key = email.strip().lower()
    record = records.get(key)
    if not record or not record.get("active", True):
        return None
    encoded = str(record.get("password_hash", ""))
    if not verify_password(password, encoded):
        return None
    if not encoded.startswith("pbkdf2_sha256$"):
        if not store.upgrade_password_hash(key, encoded, hash_password(password)):
            return None
    return records_to_profiles(records).get(key)


def list_demo_credentials() -> list[DemoCredential]:
    if not get_settings().demo_mode:
        return []
    from app.demo import DEMO_PASSWORDS

    return [DemoCredential(email, password) for email, password in DEMO_PASSWORDS.items()]


def get_user_by_email(email: str) -> UserProfile | None:
    user = records_to_profiles(load_user_records(get_settings().db_path)).get(email.strip().lower())
    return user if user and user.active else None
