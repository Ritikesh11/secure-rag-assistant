import hashlib
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.admin import deactivate_user
from app.api import create_app
from app.demo import DEMO_PASSWORDS
from app.dialogue import period_matches, resolve_question, year
from app.history import ChatHistory, ConversationNotFound
from app.ingest import chunks_for_file, parse_metadata
from app.rag import RagResponse, RagService
from app.rbac import DEMO_USERS, can_access_document
from app.versions import (
    DocumentPolicy,
    policy_path,
    query_as_of,
    source_is_selected,
    version_selection,
)

MAYA = DEMO_USERS["maya.marketing@northstar.local"]


@pytest.fixture(autouse=True)
def empty_catalog(isolated_runtime):
    isolated_runtime.sample_docs_dir = isolated_runtime.upload_dir.parent / "empty-samples"


def document(
    settings, name, version, start, *, status="active", until=None, classification="internal"
):
    path = settings.upload_dir / "company" / classification / (name + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Recording Policy\nRecording requires consent from every participant.")
    policy_path(path).write_text(
        json.dumps(
            dict(
                document_key="recording-consent",
                version=version,
                owner="Workplace Operations",
                effective_from=start,
                effective_until=until,
                status=status,
            )
        )
    )
    return path


def test_version_selection_respects_dates_and_archives(isolated_runtime):
    old = document(isolated_runtime, "old", 1, "2020-01-01", status="archived", until="2026-01-01")
    new = document(isolated_runtime, "new", 2, "2026-01-01")
    document(isolated_runtime, "future", 3, "2099-01-01")
    assert version_selection(isolated_runtime, date(2025, 12, 1)) == {str(old.resolve())}
    assert version_selection(isolated_runtime, date(2026, 1, 1)) == {str(new.resolve())}
    assert version_selection(isolated_runtime) == {str(new.resolve())}


def test_latest_inaccessible_version_does_not_revive_old_public_policy(isolated_runtime):
    old = document(isolated_runtime, "public", 1, "2020-01-01", classification="public")
    new = document(isolated_runtime, "private", 2, "2021-01-01", classification="restricted")
    selected = version_selection(isolated_runtime)
    service = RagService(isolated_runtime)
    old_source = service._retrieved_source(old.read_text(), parse_metadata(old), "old")
    new_source = service._retrieved_source(new.read_text(), parse_metadata(new), "new")
    assert not source_is_selected(old_source, selected)
    assert source_is_selected(new_source, selected)
    assert not can_access_document(MAYA, parse_metadata(new))


def test_drafts_never_become_answer_sources(isolated_runtime):
    document(isolated_runtime, "draft", 1, "2020-01-01", status="draft")
    assert not version_selection(isolated_runtime, date(2026, 1, 1))


def test_duplicate_family_version_is_rejected(isolated_runtime):
    document(isolated_runtime, "one", 1, "2020-01-01")
    document(isolated_runtime, "two", 1, "2021-01-01")
    with pytest.raises(ValueError, match="Duplicate"):
        version_selection(isolated_runtime)


def test_metadata_cannot_override_acl_or_use_invalid_dates():
    values = dict(document_key="policy", version=1, owner="Operations", effective_from="2026-01-01")
    for extra in [
        dict(department="finance"),
        dict(status="archived"),
        dict(effective_until="2025-01-01"),
        dict(version=True),
        dict(document_key="../escape"),
    ]:
        with pytest.raises(ValueError):
            DocumentPolicy.model_validate({**values, **extra})


def test_metadata_changes_invalidate_index_and_saved_grants(isolated_runtime):
    path = document(isolated_runtime, "one", 1, "2020-01-01")
    _, texts, metas = chunks_for_file(path, isolated_runtime.upload_dir)
    meta = metas[0]
    service = RagService(isolated_runtime)
    source = service._retrieved_source(texts[0], meta, "one")
    history = ChatHistory(isolated_runtime)
    identifier, _ = history.save_turn(
        MAYA, "Recording policy?", RagResponse("Consent is required.", [source], None, None)
    )
    assert service._source_is_current(meta, MAYA)
    policy = json.loads(policy_path(path).read_text())
    policy["owner"] = "Updated Operations"
    policy_path(path).write_text(json.dumps(policy))
    assert not service._source_is_current(meta, MAYA)
    with pytest.raises(ConversationNotFound):
        history.load(identifier, MAYA)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == meta["content_hash"]


def test_as_of_dates_are_explicit_and_validated():
    assert query_as_of("policy as of 2025-06-01") == date(2025, 6, 1)
    assert query_as_of("Q1 2026 report") is None
    with pytest.raises(ValueError):
        query_as_of("policy as of 2025-99-01")
    with pytest.raises(ValueError):
        query_as_of("as of 2025-01-01 and as of 2026-01-01")


def test_sidecar_symlinks_are_rejected(isolated_runtime, tmp_path):
    path = document(isolated_runtime, "one", 1, "2020-01-01")
    outside = tmp_path / "outside.json"
    outside.write_bytes(policy_path(path).read_bytes())
    policy_path(path).unlink()
    policy_path(path).symlink_to(outside)
    with pytest.raises(ValueError, match="metadata"):
        parse_metadata(path)


def test_broken_sidecar_symlinks_fail_closed(isolated_runtime, tmp_path):
    path = document(isolated_runtime, "one", 1, "2020-01-01")
    policy_path(path).unlink()
    policy_path(path).symlink_to(tmp_path / "missing-metadata.json")
    with pytest.raises(ValueError, match="metadata"):
        parse_metadata(path)


@pytest.mark.parametrize("phrase", ["as of 2025-6-1", "as of December 2025"])
def test_unsupported_as_of_format_does_not_silently_use_current_version(phrase):
    with pytest.raises(ValueError):
        query_as_of("Recording policy " + phrase)


@pytest.mark.parametrize("value", ["2025-99-01", "2025-6-1"])
def test_document_listing_clarifies_invalid_as_of_date(isolated_runtime, value):
    response = RagService(isolated_runtime).ask("Show company documents as of " + value, MAYA)
    assert response.dialogue["response_type"] == "clarification"
    assert not response.sources and not response.usage and "YYYY-MM-DD" in response.answer


def test_as_of_day_is_not_a_second_reporting_year():
    query = "Q2 2026 revenue as of 2025-12-01"
    plan = resolve_question(query, DEMO_USERS["priya.finance@northstar.local"])
    source = type(
        "Source", (), {"title": "Q2 2026 Financial Report", "text": "Revenue was USD 19.1M."}
    )()
    assert year("customer export as of 2025-06-01") is None
    assert not plan.ambiguous_period and period_matches(query, source)


def test_followup_as_of_date_replaces_previous_date():
    state = resolve_question("customer export as of 2025-06-01", MAYA).state()
    plan = resolve_question("as of 2026-06-01", MAYA, [{"role": "assistant", "dialogue": state}])
    assert plan.followup and query_as_of(plan.query) == date(2026, 6, 1)
    assert "2025-06-01" not in plan.query


def test_historical_api_downloads_preserve_version_and_current_authorization(isolated_runtime):
    old = document(isolated_runtime, "old", 1, "2020-01-01", status="archived", until="2026-01-01")
    private = document(isolated_runtime, "private", 2, "2026-01-01", classification="restricted")
    draft = document(isolated_runtime, "draft", 3, "2020-01-01", status="draft")
    future = document(isolated_runtime, "future", 4, "2099-01-01")
    with TestClient(create_app(isolated_runtime)) as client:
        result = client.post(
            "/auth/login", json={"email": MAYA.email, "password": DEMO_PASSWORDS[MAYA.email]}
        )
        headers = {"Authorization": "Bearer " + result.json()["access_token"]}
        params = {"as_of": "2025-06-01"}
        assert client.get("/documents", headers=headers).json() == []
        documents = client.get("/documents", headers=headers, params=params).json()
        assert len(documents) == 1 and documents[0]["version"] == 1
        url = "/documents/" + documents[0]["id"]
        assert client.get(url, headers=headers).status_code == 404
        assert client.get(url, headers=headers, params=params).content == old.read_bytes()
        assert client.get(url, headers=headers, params={"as_of": "2025-99-01"}).status_code == 422
        for path in (private, draft, future):
            identifier = hashlib.sha256(str(path.resolve()).encode()).hexdigest()
            assert (
                client.get("/documents/" + identifier, headers=headers, params=params).status_code
                == 404
            )
        deactivate_user(
            isolated_runtime.db_path, MAYA.email, actor=DEMO_USERS["arjun.admin@northstar.local"]
        )
        assert client.get(url, headers=headers, params=params).status_code == 401
