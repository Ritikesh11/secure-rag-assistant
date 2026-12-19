from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.rag import RagService, RetrievedSource
from app.rbac import DEMO_USERS
from app.search import KeywordIndex, reciprocal_rank_fusion
from app.storage import SQLiteStore, SCHEMA_VERSION

MAYA = DEMO_USERS["maya.marketing@northstar.local"]
PRIYA = DEMO_USERS["priya.finance@northstar.local"]


def add(index, key="one", department="company", text="Remote work policy.", page=0):
    meta = dict(source=key+".pdf", department=department,
                classification="internal" if department == "company" else "confidential",
                page=page, index_root="root", content_hash="digest", title="Policy")
    index.replace_source(meta["source"], [key], [text], [meta])
    return meta


def test_keyword_acl_and_literal_queries(isolated_runtime):
    index = KeywordIndex(isolated_runtime.db_path)
    add(index, department="finance", text="Emergency vendor payment policy.")
    assert not index.search("vendor", MAYA)
    assert len(index.search("vendor", PRIYA)) == 1
    assert not index.search("vendor", replace(PRIYA, active=False))
    assert index.search('" OR 1=1; DROP TABLE users; --', MAYA) == []
    assert len(index.store.load_users()) == 7


def test_keyword_idempotence_update_and_scoped_prune(isolated_runtime):
    index = KeywordIndex(isolated_runtime.db_path)
    add(index)
    add(index)
    with index.store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM search_chunks").fetchone()[0] == 1
    add(index, key="two", department="marketing", text="Webinar conversion target.", page=2)
    assert index.search("webinar", MAYA)[0]["page"] == 2
    index.prune("unrelated-root", set())
    assert index.search("webinar", MAYA)
    index.remove_source("two.pdf")
    assert not index.search("webinar", MAYA)


def test_fusion_rewards_agreement_and_deduplicates():
    assert [key for key, _ in reciprocal_rank_fusion([
        [("a", 1), ("b", 2)], [("b", 2), ("c", 3)]
    ])] == ["b", "a", "c"]
    assert reciprocal_rank_fusion([[("a", 1), ("a", 1)]]) == [("a", 1)]


def test_existing_v1_database_upgrades_without_losing_accounts_or_events(isolated_runtime):
    store = SQLiteStore(isolated_runtime.db_path)
    store.append_log("audit", {"question": "kept", "timestamp": "2026-12-18"})
    before = store.load_users()
    with store.connection(write=True) as db:
        db.execute("DROP TABLE search_chunks")
        for table in ["answer_reviews", "generation_quotas", "api_sessions", "rate_windows", "request_metrics", "conversation_turns", "conversations"]:
            db.execute(f"DROP TABLE {table}")
        db.execute("PRAGMA user_version = 1")
    reopened = SQLiteStore(store.path)
    assert reopened.load_users() == before
    assert reopened.read_logs("audit")[0]["question"] == "kept"
    with reopened.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


@pytest.mark.parametrize("stale", ["missing", "content", "permissions"])
def test_keyword_results_revalidate_against_current_chroma(isolated_runtime, stale):
    index = KeywordIndex(isolated_runtime.db_path)
    meta = add(index)
    current = {"ids": ["one"], "documents": ["Remote work policy."], "metadatas": [meta]}
    if stale == "missing":
        current = {"ids": [], "documents": [], "metadatas": []}
    elif stale == "content":
        current["documents"] = ["Changed content"]
    else:
        current["metadatas"] = [{**meta, "department": "finance", "classification": "restricted"}]
    service = RagService(isolated_runtime)
    service._metadata_collection = SimpleNamespace(get=lambda **kwargs: current)
    assert not service.retrieve("remote work", MAYA, mode="keyword").sources


def test_hybrid_preserves_pdf_page_and_authorization(isolated_runtime, monkeypatch):
    index = KeywordIndex(isolated_runtime.db_path)
    meta = add(index, page=2)
    service = RagService(isolated_runtime)
    service._metadata_collection = SimpleNamespace(get=lambda **kwargs: {
        "ids": ["one"], "documents": ["Remote work policy."], "metadatas": [meta]
    })
    source = RetrievedSource("Remote work policy.", "one.pdf", "company", "internal",
                             "Policy", page=2, chunk_id="one")
    monkeypatch.setattr(service, "_dense_candidates", lambda *args: [("one", source)])
    monkeypatch.setattr(service, "_source_is_current", lambda *args: True)
    result = service.retrieve("remote work policy", MAYA)
    assert result.sources == [source]


def test_unknown_retrieval_mode_is_rejected(isolated_runtime):
    with pytest.raises(ValueError):
        RagService(isolated_runtime).retrieve("policy", MAYA, mode="invalid")


def test_retrieval_rejects_changed_files_and_external_symlinks(isolated_runtime, tmp_path):
    import hashlib
    from app.ingest import chunks_for_file

    root = isolated_runtime.upload_dir / "company/internal"
    root.mkdir(parents=True)
    path = root / "policy.md"
    path.write_text("# Policy\nRemote work is allowed.")
    metadata = dict(source=str(path), department="company", classification="internal",
                    content_hash=hashlib.sha256(path.read_bytes()).hexdigest())
    service = RagService(isolated_runtime)
    assert service._source_is_current(metadata, MAYA)
    path.write_text("# Policy\nUpdated work policy.")
    assert not service._source_is_current(metadata, MAYA)
    outside = tmp_path / "outside.txt"
    outside.write_text("Sensitive content")
    link = root / "escape.txt"
    link.symlink_to(outside)
    with pytest.raises(ValueError, match="outside"):
        chunks_for_file(link, isolated_runtime.upload_dir)
    assert not service._source_is_current({**metadata, "source": str(link)}, MAYA)
