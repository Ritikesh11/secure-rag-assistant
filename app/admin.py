import re
import hashlib
import io
from contextlib import contextmanager
from pathlib import Path

from app.auth import hash_password, validate_password
from app.rbac import UserProfile, KNOWN_DEPARTMENTS
from app.storage import SQLiteStore


ALLOWED_UPLOAD_SUFFIXES = {".md", ".pdf", ".txt"}


def require_admin(actor: UserProfile) -> None:
    if not actor.can_manage_users:
        raise PermissionError("Administrator access required.")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def parse_departments(value: str) -> list[str]:
    return [item.strip().lower() for item in value.split(",") if item.strip()]


@contextmanager
def _edit_users(store_path: Path, actor: UserProfile):
    require_admin(actor)
    with SQLiteStore(store_path).edit_users() as records:
        current = records.get(actor.email)
        if (
            not current
            or current.get("role") != "admin"
            or not current.get("active", True)
            or current.get("auth_version", 0) != actor.auth_version
        ):
            raise PermissionError("Administrator session expired. Sign in again.")
        yield records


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
    normalized_email = normalize_email(email)
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized_email):
        raise ValueError("Enter a valid email address.")
    if role not in {"employee", "admin", "executive"}:
        raise ValueError("Unknown role.")
    if not departments or set(departments) - (KNOWN_DEPARTMENTS | {"all"}):
        raise ValueError("Choose valid departments.")
    if role == "employee" and "all" in departments:
        raise ValueError("Employees must have specific departments.")
    replacement_hash = None
    if password:
        validate_password(password)
        replacement_hash = hash_password(password)
    with _edit_users(store_path, actor) as records:
        existing = records.get(normalized_email, {})
        password_hash = replacement_hash or existing.get("password_hash")
        if existing.get("role") == "admin" and (not active or role != "admin"):
            if (
                sum(r.get("role") == "admin" and r.get("active", True) for r in records.values())
                <= 1
            ):
                raise ValueError("Keep at least one active administrator.")
        if not password_hash:
            raise ValueError("Password is required for new users.")
        records[normalized_email] = {
            **existing,
            "email": normalized_email,
            "display_name": display_name.strip() or normalized_email,
            "title": title.strip(),
            "role": role.strip().lower(),
            "departments": departments,
            "active": active,
            "password_hash": password_hash,
            "auth_version": int(existing.get("auth_version", 0)) + int(bool(existing)),
        }


def deactivate_user(store_path: Path, email: str, *, actor: UserProfile) -> None:
    normalized_email = normalize_email(email)
    with _edit_users(store_path, actor) as records:
        if normalized_email in records:
            if (
                records[normalized_email].get("role") == "admin"
                and records[normalized_email].get("active", True)
                and sum(
                    r.get("role") == "admin" and r.get("active", True) for r in records.values()
                )
                <= 1
            ):
                raise ValueError("Keep at least one active administrator.")
            records[normalized_email]["active"] = False
            records[normalized_email]["auth_version"] = (
                int(records[normalized_email].get("auth_version", 0)) + 1
            )


def reset_password(store_path: Path, email: str, new_password: str, *, actor: UserProfile) -> None:
    require_admin(actor)
    validate_password(new_password)
    key = normalize_email(email)
    replacement_hash = hash_password(new_password)
    with _edit_users(store_path, actor) as records:
        if key not in records:
            raise ValueError("User not found.")
        records[key]["password_hash"] = replacement_hash
        records[key]["auth_version"] = int(records[key].get("auth_version", 0)) + 1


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
    settings, uploaded_file, department: str, classification: str, *, actor: UserProfile,
    version_metadata: dict | None = None,
):
    from app.ingest import index_file, get_collection, source_key
    from app.versions import DocumentPolicy, policy_path, version_selection
    import json

    require_admin(actor)
    policy = None
    if version_metadata is not None:
        try:
            policy = DocumentPolicy.model_validate(version_metadata)
        except ValueError as exc:
            raise ValueError("Invalid document version metadata.") from exc

    path = save_uploaded_document(
        settings.upload_dir,
        uploaded_file,
        department,
        classification,
        actor=actor,
        sample_dir=settings.sample_docs_dir,
    )
    sidecar_created = False
    try:
        if policy_path(path).exists() or policy_path(path).is_symlink():
            raise ValueError("Metadata already exists for that filename. Use a new filename.")
        if policy is not None:
            with policy_path(path).open("x", encoding="utf-8") as handle:
                sidecar_created = True
                json.dump(policy.model_dump(mode="json"), handle, indent=2)
        version_selection(settings)
        collection = get_collection(settings)
        count = index_file(path, settings.upload_dir, collection, settings=settings)
        return path, count
    except Exception as exc:
        # Roll back only the newly created file/chunks, never existing documents.
        try:
            get_collection(settings).delete(where={"source": source_key(path)})
        except Exception:
            pass
        from app.search import KeywordIndex

        try:
            KeywordIndex(settings.db_path).remove_source(source_key(path))
        except Exception:
            pass
        path.unlink(missing_ok=True)
        if sidecar_created:
            policy_path(path).unlink(missing_ok=True)
        raise RuntimeError(
            "Indexing failed; the new upload was rolled back. Retry after checking the index."
        ) from exc
