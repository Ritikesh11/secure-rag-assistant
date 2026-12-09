import json
import os
import tempfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from app.guardrails import normalize_domain_term


class Classification(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


@dataclass(frozen=True)
class UserProfile:
    email: str
    role: str
    departments: tuple[str, ...]
    display_name: str = ""
    title: str = ""
    active: bool = True
    auth_version: int = 0

    @property
    def is_executive(self) -> bool:
        return self.active and self.role in {"admin", "executive"}

    @property
    def can_view_monitoring(self) -> bool:
        return self.active and self.role in {"admin", "executive"}

    @property
    def can_manage_users(self) -> bool:
        return self.active and self.role == "admin"

    @property
    def can_manage_documents(self) -> bool:
        return self.active and self.role == "admin"


DEFAULT_USER_RECORDS = {'priya.finance@northstar.local': {'email': 'priya.finance@northstar.local',
                                   'display_name': 'Priya Shah',
                                   'title': 'Finance Analyst',
                                   'role': 'employee',
                                   'departments': ['finance'],
                                   'active': True,
                                   'password_hash': 'pbkdf2_sha256$600000$461e15b88a2950f7bdfa3b0ade69120e$4cc968c0ad8e32a009fe3aea0908d463b35f609ff8c2cb472939d9351c3fa4e5'},
 'omar.hr@northstar.local': {'email': 'omar.hr@northstar.local',
                             'display_name': 'Omar Khan',
                             'title': 'HR Operations',
                             'role': 'employee',
                             'departments': ['hr'],
                             'active': True,
                             'password_hash': 'pbkdf2_sha256$600000$02c4649dd5568f6294c75c80db3f1426$73f5230822fc89c0e37b9e0436690e49a378170f0cdd5b354e0a3a69eb381713'},
 'maya.marketing@northstar.local': {'email': 'maya.marketing@northstar.local',
                                    'display_name': 'Maya Patel',
                                    'title': 'Marketing Manager',
                                    'role': 'employee',
                                    'departments': ['marketing'],
                                    'active': True,
                                    'password_hash': 'pbkdf2_sha256$600000$9775d9c77f4e7bd8414acb186e18a268$368a696cf16b86eb74660135194a0b4c33c410f99dfa15d03e45dd44a0aa447a'},
 'dev.engineering@northstar.local': {'email': 'dev.engineering@northstar.local',
                                     'display_name': 'Dev Iyer',
                                     'title': 'Platform Engineer',
                                     'role': 'employee',
                                     'departments': ['engineering'],
                                     'active': True,
                                     'password_hash': 'pbkdf2_sha256$600000$571fbc95ebff632e370237c8052e43d0$267150b9cff5c1d5fb8edd469f107749ec333f6860cb53fc5c29ee72b24188da'},
 'leena.legal@northstar.local': {'email': 'leena.legal@northstar.local',
                                 'display_name': 'Leena Desai',
                                 'title': 'Legal Counsel',
                                 'role': 'employee',
                                 'departments': ['legal'],
                                 'active': True,
                                 'password_hash': 'pbkdf2_sha256$600000$53ea17bbb3a0e04d130f008029c60b42$20d18aca5a8f42980e1ba83a9cf3c19b6bec253ddca34b34e7cc92af9e916953'},
 'nisha.ceo@northstar.local': {'email': 'nisha.ceo@northstar.local',
                               'display_name': 'Nisha Rao',
                               'title': 'Chief Executive Officer',
                               'role': 'executive',
                               'departments': ['all'],
                               'active': True,
                               'password_hash': 'pbkdf2_sha256$600000$705ca915e677c149083521074a394c37$d7e563168f5f5790b8ceef7af8db94e234d98647bc388e8a93a4a70168089feb'},
 'arjun.admin@northstar.local': {'email': 'arjun.admin@northstar.local',
                                 'display_name': 'Arjun Mehta',
                                 'title': 'AI Platform Admin',
                                 'role': 'admin',
                                 'departments': ['all'],
                                 'active': True,
                                 'password_hash': 'pbkdf2_sha256$600000$341ee2a4d7bef2fe9548ae8cb6482b85$0184dc05efd94e53651de501b1377f169c4a73e0f3997a3f7934d3d80097d03b'}}

DEMO_USERS: dict[str, UserProfile] = {}

KNOWN_DEPARTMENTS = {"finance", "hr", "marketing", "engineering", "legal", "executive"}


def records_to_profiles(records: dict[str, dict]) -> dict[str, UserProfile]:
    return {
        email: UserProfile(
            email=str(record["email"]),
            role=str(record["role"]),
            departments=tuple(record.get("departments", [])),
            display_name=str(record.get("display_name", "")),
            title=str(record.get("title", "")),
            active=bool(record.get("active", True)),
            auth_version=int(record.get("auth_version", 0)),
        )
        for email, record in records.items()
    }


def load_user_records(path: Path | None = None) -> dict[str, dict]:
    if path and path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {} if path is not None else {key: dict(value) for key, value in DEFAULT_USER_RECORDS.items()}


def save_user_records(path: Path, records: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sanitized = {key: {k: v for k, v in value.items() if k != "password_hint"} for key, value in records.items()}
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".users-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(sanitized, handle, indent=2, sort_keys=True)
        os.chmod(name, 0o600)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def load_users(path: Path | None = None) -> dict[str, UserProfile]:
    return records_to_profiles(load_user_records(path))


DEMO_USERS.update(load_users())


def requested_departments(question: str) -> set[str]:
    normalized = question.lower()
    normalized_terms = {normalize_domain_term(word) for word in normalized.split()}
    found = {department for department in KNOWN_DEPARTMENTS if department in normalized_terms}
    if "payroll" in normalized or "salary" in normalized or "employee data" in normalized:
        found.add("hr")
    if "revenue" in normalized or "financial" in normalized or "budget" in normalized:
        found.add("finance")
    if "campaign" in normalized or "webinar" in normalized:
        found.add("marketing")
    return found


def can_access_document(user: UserProfile, metadata: dict) -> bool:
    if not user.active:
        return False
    department = str(metadata.get("department", "")).lower()
    classification = str(metadata.get("classification", "internal")).lower()
    if department not in KNOWN_DEPARTMENTS | {"company"} or classification not in {c.value for c in Classification}:
        return False

    if user.is_executive:
        return True
    if classification == Classification.PUBLIC.value:
        return True
    if classification == Classification.INTERNAL.value and department == "company":
        return True
    return department in user.departments


def can_access_department(user: UserProfile, department: str) -> bool:
    if not user.active:
        return False
    if user.is_executive:
        return True
    if department == "company":
        return True
    return department in user.departments


def build_chroma_filter(user: UserProfile) -> dict:
    if not user.active:
        return {"department": {"$eq": "__no_access__"}}
    if user.is_executive:
        return {}

    departments = list(user.departments)
    return {
        "$or": [
            {"classification": {"$eq": Classification.PUBLIC.value}},
            {
                "$and": [
                    {"classification": {"$eq": Classification.INTERNAL.value}},
                    {"department": {"$eq": "company"}},
                ]
            },
            {"department": {"$in": departments}},
        ]
    }
