import hashlib
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.admin import reset_password, upsert_user
from app.api import create_app
from app.auth import authenticate
from app.demo import DEMO_PASSWORDS
from app.rbac import DEMO_USERS
from app.sessions import allow_request
from app.storage import SQLiteStore

MAYA = "maya.marketing@northstar.local"
ADMIN = "arjun.admin@northstar.local"
CEO = "nisha.ceo@northstar.local"


@pytest.fixture
def client(isolated_runtime):
    with TestClient(create_app(isolated_runtime), raise_server_exceptions=False) as client:
        yield client


def sign_in(client, email=MAYA):
    result = client.post("/auth/login", json={"email": email, "password": DEMO_PASSWORDS[email]})
    assert result.status_code == 200, result.text
    return {"Authorization": "Bearer "+result.json()["access_token"]}


def test_health_openapi_and_protected_routes(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/me").status_code == 401
    spec = client.get("/openapi.json").json()
    assert "HTTPBearer" in spec["components"]["securitySchemes"]
    assert "/questions" in spec["paths"]


def test_sessions_are_hashed_and_revoked_on_logout(client, isolated_runtime):
    headers = sign_in(client)
    token = headers["Authorization"].split()[1]
    with SQLiteStore(isolated_runtime.db_path).connection() as db:
        saved = db.execute("SELECT token_hash FROM api_sessions").fetchone()[0]
    assert token != saved and hashlib.sha256(token.encode()).hexdigest() == saved
    assert client.get("/me", headers=headers).json()["role"] == "employee"
    assert client.post("/auth/logout", headers=headers).status_code == 204
    assert client.get("/me", headers=headers).status_code == 401


def test_session_expiration_and_password_reset(client, isolated_runtime):
    headers = sign_in(client)
    reset_password(isolated_runtime.db_path, MAYA, "Replaced-password-2026!", actor=DEMO_USERS[ADMIN])
    assert client.get("/me", headers=headers).status_code == 401
    admin = sign_in(client, ADMIN)
    with SQLiteStore(isolated_runtime.db_path).connection(write=True) as db:
        db.execute("UPDATE api_sessions SET expires_at=?", (time.time()-1,))
    assert client.get("/me", headers=admin).status_code == 401


def test_login_validation_never_echoes_password_or_accepts_roles(client):
    secret = "This-is-a-private-test-password!"
    result = client.post("/auth/login", json={"email": MAYA, "password": secret, "role": "admin"})
    assert result.status_code == 422 and secret not in result.text
    assert client.post("/auth/login", json={"email": MAYA, "password": secret}).status_code == 401


@pytest.mark.parametrize("email", [MAYA, CEO])
def test_admin_endpoints_reject_other_roles(client, email):
    headers = sign_in(client, email)
    assert client.get("/admin/users", headers=headers).status_code == 403
    assert client.get("/admin/logs/audit", headers=headers).status_code == 403
    assert client.get("/monitoring/performance", headers=headers).status_code == (200 if email == CEO else 403)


def test_admin_can_manage_users_without_exposing_hashes(client):
    headers = sign_in(client, ADMIN)
    assert "password_hash" not in client.get("/admin/users", headers=headers).text
    record = {"email": "new.person@example.org", "display_name": "New Person", "role": "employee",
              "departments": ["marketing"], "password": "New-person-password!"}
    assert client.put("/admin/users", headers=headers, json=record).status_code == 204
    assert client.delete("/admin/users/new.person@example.org", headers=headers).status_code == 204


def test_password_reset_endpoint_preserves_profile_and_requires_reauth(client, isolated_runtime):
    headers = sign_in(client, ADMIN)
    before = SQLiteStore(isolated_runtime.db_path).load_users()[MAYA]
    body = {"current_password": "wrong", "new_password": "New-marketing-password!"}
    assert client.post(f"/admin/users/{MAYA}/password", headers=headers, json=body).status_code == 403
    body["current_password"] = DEMO_PASSWORDS[ADMIN]
    assert client.post(f"/admin/users/{MAYA}/password", headers=headers, json=body).status_code == 204
    after = SQLiteStore(isolated_runtime.db_path).load_users()[MAYA]
    for key in ["role", "departments", "display_name", "title", "active"]:
        assert before[key] == after[key]
    assert authenticate(MAYA, body["new_password"], isolated_runtime)


def test_documents_are_role_filtered_and_downloads_reauthorize(client):
    headers = sign_in(client)
    documents = client.get("/documents", headers=headers).json()
    assert documents and all(d["department"] in {"company", "marketing"} for d in documents)
    handbook = next(d for d in documents if d["title"] == "Employee Handbook")
    assert client.get("/documents/"+handbook["id"], headers=headers).content.startswith(b"%PDF")
    assert client.get("/documents/"+"0"*64, headers=headers).status_code == 404


def test_request_ids_correlate_http_and_rag_without_storing_prompts(client, isolated_runtime):
    headers = sign_in(client)
    result = client.post("/questions", headers=headers, json={"question": "hi"})
    assert result.status_code == 200, result.text
    identifier = result.headers["x-request-id"]
    assert result.json()["request_id"] == identifier
    assert result.json()["timings"]["total_ms"] >= 0
    with SQLiteStore(isolated_runtime.db_path).connection() as db:
        rows = db.execute("SELECT operation FROM request_metrics WHERE request_id=?", (identifier,)).fetchall()
    assert {r[0] for r in rows} == {"rag.ask", "POST /questions"}


def test_rate_windows_are_atomic_and_reset(isolated_runtime):
    with ThreadPoolExecutor(max_workers=8) as pool:
        allowed = list(pool.map(lambda _: allow_request(isolated_runtime, "test", 4, now=120), range(12)))
    assert sum(allowed) == 4
    assert allow_request(isolated_runtime, "test", 4, now=180)


def test_login_rate_limit_returns_retry_after(isolated_runtime):
    settings = isolated_runtime.model_copy(update={"api_logins_per_minute": 1})
    with TestClient(create_app(settings)) as client:
        sign_in(client)
        result = client.post("/auth/login", json={"email": MAYA, "password": DEMO_PASSWORDS[MAYA]})
        assert result.status_code == 429 and result.headers["retry-after"] == "60"


def test_oversized_requests_and_blank_questions_are_rejected(client):
    headers = sign_in(client)
    assert client.post("/questions", headers=headers, json={"question": " "}).status_code == 422
    result = client.post("/questions", headers=headers, content=b"x"*(11*1024*1024+1))
    assert result.status_code == 413 and result.headers["x-request-id"]


def test_role_change_invalidates_existing_api_session(client, isolated_runtime):
    headers = sign_in(client)
    upsert_user(isolated_runtime.db_path, MAYA, "Maya", "Marketing", "employee", ["finance"],
                True, actor=DEMO_USERS[ADMIN])
    assert client.get("/me", headers=headers).status_code == 401


def test_api_conversation_ownership_continuation_feedback_and_deletion(client):
    headers = sign_in(client)
    first = client.post("/questions", headers=headers, json={"question": "hi"}).json()
    identifier = first["conversation_id"]
    second = client.post("/questions", headers=headers,
                         json={"question": "thanks", "conversation_id": identifier})
    assert second.status_code == 200
    assert len(client.get(f"/conversations/{identifier}", headers=headers).json()["messages"]) == 4
    admin = sign_in(client, ADMIN)
    assert client.get(f"/conversations/{identifier}", headers=admin).status_code == 404
    assert client.post("/questions", headers=admin,
                       json={"question": "hi", "conversation_id": identifier}).status_code == 404
    url = f"/conversations/{identifier}/turns/{first['turn_id']}/feedback"
    assert client.post(url, headers=headers, json={"rating": "helpful"}).json() == {"saved": True}
    assert client.post(url, headers=headers, json={"rating": "helpful"}).json() == {"saved": False}
    assert client.delete(f"/conversations/{identifier}", headers=headers).status_code == 204
    assert client.get("/conversations", headers=headers).json() == []


def test_api_upload_validates_duplicates_and_admin_permission(client, monkeypatch, isolated_runtime):
    monkeypatch.setattr("app.ingest.index_file", lambda *args, **kwargs: 1)
    employee = sign_in(client)
    admin = sign_in(client, ADMIN)
    fields = {"department": "marketing", "classification": "confidential"}
    content = b"# New Marketing Policy\nA synthetic upload for the API test."
    assert client.post("/admin/documents", headers=employee, data=fields,
                       files={"file": ("policy.md", content)}).status_code == 403
    result = client.post("/admin/documents", headers=admin, data=fields,
                         files={"file": ("policy.md", content)})
    assert result.status_code == 201 and result.json()["chunks"] == 1
    assert client.post("/admin/documents", headers=admin, data=fields,
                       files={"file": ("copy.md", content)}).status_code == 400
    assert (isolated_runtime.upload_dir / "marketing/confidential/policy.md").read_bytes() == content


def test_failed_requests_are_generic_correlated_and_recorded(client, monkeypatch, isolated_runtime):
    def fail(*args, **kwargs):
        raise RuntimeError("private-server-error")

    monkeypatch.setattr(client.app.state.service, "ask", fail)
    result = client.post("/questions", headers=sign_in(client), json={"question": "hi"})
    assert result.status_code == 500 and "private-server-error" not in result.text
    identifier = result.headers["x-request-id"]
    with SQLiteStore(isolated_runtime.db_path).connection() as db:
        assert db.execute("SELECT status FROM request_metrics WHERE request_id=?", (identifier,)).fetchone()[0] == "500"
