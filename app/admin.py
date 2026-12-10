import re
import hashlib
import io
from pathlib import Path

from app.auth import hash_password, validate_password
from app.rbac import UserProfile, KNOWN_DEPARTMENTS, load_user_records, save_user_records


ALLOWED_UPLOAD_SUFFIXES = {".md", ".pdf", ".txt"}


def require_admin(actor: UserProfile) -> None:
    if not actor.can_manage_users:
        raise PermissionError("Administrator access required.")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def parse_departments(value: str) -> list[str]:
    return [item.strip().lower() for item in value.split(",") if item.strip()]


def upsert_user(
    store_path: Path,
    email: str,
    display_name: str,
    title: str,
    role: str,
    departments: list[str],
    active: bool,
    password: str | None = None,
    *,
    actor: UserProfile,
) -> None:
    require_admin(actor)
    records = load_user_records(store_path)
    normalized_email = normalize_email(email)
    existing = records.get(normalized_email, {})
    password_hash = existing.get("password_hash")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized_email):
        raise ValueError("Enter a valid email address.")
    if role not in {"employee", "admin", "executive"}:
        raise ValueError("Unknown role.")
    if not departments or set(departments) - (KNOWN_DEPARTMENTS | {"all"}):
        raise ValueError("Choose valid departments.")
    if role == "employee" and "all" in departments:
        raise ValueError("Employees must have specific departments.")
    if existing.get("role") == "admin" and (not active or role != "admin"):
        if sum(r.get("role") == "admin" and r.get("active", True) for r in records.values()) <= 1:
            raise ValueError("Keep at least one active administrator.")

    if password:
        validate_password(password)
        password_hash = hash_password(password)

    if not password_hash:
        raise ValueError("Password is required for new users.")

    records[normalized_email] = {
        "email": normalized_email,
        "display_name": display_name.strip() or normalized_email,
        "title": title.strip(),
        "role": role.strip().lower(),
        "departments": departments,
        "active": active,
        "password_hash": password_hash,
        "auth_version": int(existing.get("auth_version", 0)) + int(bool(existing)),
    }
    save_user_records(store_path, records)


def deactivate_user(store_path: Path, email: str, *, actor: UserProfile) -> None:
    require_admin(actor)
    records = load_user_records(store_path)
    normalized_email = normalize_email(email)
    if normalized_email in records:
        if (
            records[normalized_email].get("role") == "admin"
            and sum(r.get("role") == "admin" and r.get("active", True) for r in records.values())
            <= 1
        ):
            raise ValueError("Keep at least one active administrator.")
        records[normalized_email]["active"] = False
        save_user_records(store_path, records)


def reset_password(store_path: Path, email: str, new_password: str, *, actor: UserProfile) -> None:
    require_admin(actor)
    validate_password(new_password)
    records = load_user_records(store_path)
    key = normalize_email(email)
    if key not in records:
        raise ValueError("User not found.")
    records[key]["password_hash"] = hash_password(new_password)
    records[key]["auth_version"] = int(records[key].get("auth_version", 0)) + 1
    save_user_records(store_path, records)


def save_uploaded_document(
    upload_dir: Path,
    uploaded_file,
    department: str,
    classification: str,
    *,
    actor: UserProfile,
    sample_dir: Path | None = None,
) -> Path:
    require_admin(actor)
    from app.ingest import KNOWN_DEPARTMENTS, KNOWN_CLASSIFICATIONS

    if department not in KNOWN_DEPARTMENTS or classification not in KNOWN_CLASSIFICATIONS:
        raise ValueError("Choose a valid department and classification.")
    suffix = Path(uploaded_file.name).suffix.lower()
    if suffix not in ALLOWED_UPLOAD_SUFFIXES:
        raise ValueError("Only .txt, .md, and .pdf files are supported.")

    content = bytes(uploaded_file.getbuffer())
    if not content or len(content) > 10 * 1024 * 1024:
        raise ValueError("Upload a nonempty file no larger than 10 MB.")
    if suffix == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(content))
            if reader.is_encrypted or len(reader.pages) > 100:
                raise ValueError("Upload an unencrypted PDF with at most 100 pages.")
            if not any((page.extract_text() or "").strip() for page in reader.pages):
                raise ValueError("This PDF has no extractable text; OCR is required.")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("The PDF could not be read.") from exc
    else:
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Text documents must use UTF-8 encoding.") from exc
        if not text.strip() or "\x00" in text:
            raise ValueError("Upload a valid text document.")
    fingerprint = hashlib.sha256(content).hexdigest()
    for directory in [upload_dir, sample_dir]:
        if directory and directory.exists():
            for existing in directory.rglob("*"):
                if (
                    existing.is_file()
                    and hashlib.sha256(existing.read_bytes()).hexdigest() == fingerprint
                ):
                    raise ValueError(
                        "This content is already present. Nothing was overwritten or indexed."
                    )

    target_dir = upload_dir / department / classification
    target_dir.mkdir(parents=True, exist_ok=True)
    original = Path(uploaded_file.name)
    safe_stem = re.sub(r"[^a-zA-Z0-9]+", "-", original.stem).strip("-").lower()
    if not safe_stem or len(safe_stem) > 100:
        raise ValueError("Use a descriptive filename of at most 100 characters.")
    target = target_dir / f"{safe_stem}{suffix}"
    try:
        with target.open("xb") as handle:
            handle.write(content)
    except FileExistsError as exc:
        raise ValueError(
            "That filename already exists. Rename the new document; no file was overwritten."
        ) from exc
    return target


def upload_and_index(
    settings, uploaded_file, department: str, classification: str, *, actor: UserProfile
):
    from app.ingest import index_file, get_collection, source_key

    path = save_uploaded_document(
        settings.upload_dir,
        uploaded_file,
        department,
        classification,
        actor=actor,
        sample_dir=settings.sample_docs_dir,
    )
    try:
        collection = get_collection(settings)
        count = index_file(path, settings.upload_dir, collection)
        return path, count
    except Exception as exc:
        # Roll back only the newly created file/chunks, never existing documents.
        try:
            get_collection(settings).delete(where={"source": source_key(path)})
        except Exception:
            pass
        path.unlink(missing_ok=True)
        raise RuntimeError(
            "Indexing failed; the new upload was rolled back. Retry after checking the index."
        ) from exc
