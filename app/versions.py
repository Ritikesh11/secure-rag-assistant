"""Version metadata is separate from content and cannot override directory ACLs."""

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

AS_OF = re.compile(r"\bas of\s+(\d{4}-\d{2}-\d{2})\b", re.I)
AS_OF_MARKER = re.compile(r"\bas of\b", re.I)


class DocumentPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_key: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,99}$")
    version: int = Field(ge=1, le=100000, strict=True)
    owner: str = Field(min_length=1, max_length=120)
    effective_from: date
    effective_until: date | None = None
    status: Literal["active", "archived", "draft"] = "active"

    @model_validator(mode="after")
    def validate_window(self):
        if self.effective_until and self.effective_until <= self.effective_from:
            raise ValueError("Effective-until must be after effective-from (exclusive end).")
        if self.status == "archived" and not self.effective_until:
            raise ValueError("Archived versions require an effective-until date.")
        return self


def policy_path(path):
    return Path(str(path) + ".metadata.json")


def policy_metadata(path):
    sidecar = policy_path(path)
    if sidecar.is_symlink():
        raise ValueError("Invalid document metadata file.")
    if not sidecar.exists():
        return {}
    if sidecar.stat().st_size > 16384:
        raise ValueError("Invalid document metadata file.")
    try:
        policy = DocumentPolicy.model_validate(json.loads(sidecar.read_text(encoding="utf-8")))
    except (ValueError, OSError) as exc:
        raise ValueError("Invalid document version metadata.") from exc
    values = policy.model_dump(mode="json")
    digest = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
    return {**values, "effective_until": values["effective_until"] or "", "metadata_hash": digest}


def query_as_of(question):
    values = AS_OF.findall(question)
    if len(values) != len(AS_OF_MARKER.findall(question)):
        raise ValueError("Use one valid as-of date in YYYY-MM-DD format.")
    if len(set(values)) > 1:
        raise ValueError("Choose one as-of date.")
    return date.fromisoformat(values[0]) if values else None


def without_as_of(question):
    return AS_OF.sub("", question)


def requested_version(question):
    match = re.search(r"\b(?:version\s+|v)([1-9][0-9]*)\b", question, re.I)
    return int(match[1]) if match else None


def version_selection(settings, as_of=None):
    """Select globally before RBAC, so an inaccessible new version never revives an old one."""
    from app.ingest import parse_metadata, SUPPORTED_SUFFIXES

    day = as_of or datetime.now(ZoneInfo("America/New_York")).date()
    groups, identities = {}, set()
    for root in (settings.sample_docs_dir, settings.upload_dir):
        if not root.is_dir():
            continue
        for sidecar in sorted(root.rglob("*.metadata.json")):
            path = Path(str(sidecar)[: -len(".metadata.json")])
            if path.suffix.lower() not in SUPPORTED_SUFFIXES or not path.is_file():
                continue
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("Document resolves outside the allowed directory.")
            meta = parse_metadata(path)
            identity = (meta["department"], meta["document_key"], meta["version"])
            if identity in identities:
                raise ValueError("Duplicate document family/version. Use a new version number.")
            identities.add(identity)
            if meta["status"] == "draft" or (meta["status"] == "archived" and as_of is None):
                continue
            start = date.fromisoformat(meta["effective_from"])
            end = date.fromisoformat(meta["effective_until"]) if meta["effective_until"] else None
            if start > day or (end and day >= end):
                continue
            key = (meta["department"], meta["document_key"])
            candidate = (meta["version"], str(path.resolve()))
            if key not in groups or candidate[0] > groups[key][0]:
                groups[key] = candidate
    return {path for _, path in groups.values()}


def source_is_selected(source, selection):
    return not source.version or str(Path(source.source).resolve()) in selection
