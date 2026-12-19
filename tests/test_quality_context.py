import io
import json
from pathlib import Path

import pytest

from app.admin import upload_and_index
from app.guardrails import redact_pii
from app.llm import _fallback_answer
from app.rag import RetrievedSource, build_llm_context, RagService
from app.rbac import DEMO_USERS
from app.versions import policy_path

ADMIN = DEMO_USERS["arjun.admin@northstar.local"]
MAYA = DEMO_USERS["maya.marketing@northstar.local"]


def test_numeric_question_keeps_antecedent_not_only_reference_sentence():
    text = (
        "Obtain consent before recording a company meeting. "
        "Store recordings for at most 30 days. Meeting transcripts follow the same retention window."
    )
    source = RetrievedSource(
        text, "recording.md", "company", "internal", "Meeting Recording Standard"
    )
    question = "What is the retention window for meeting recordings?"
    context = build_llm_context(question, [source])
    assert "30 days" in context
    assert "30 days" in _fallback_answer(question, context)


def test_accidentally_pasted_credentials_are_redacted():
    secret = "gsk_" + "A" * 40
    assert secret not in redact_pii("Contact person@example.org. Key " + secret)
    assert "[REDACTED_API_KEY]" in redact_pii(secret)


def test_versioned_upload_and_rollback(isolated_runtime, monkeypatch):
    class Collection:
        def delete(self, **kwargs):
            pass

    monkeypatch.setattr("app.ingest.get_collection", lambda *args: Collection())
    monkeypatch.setattr("app.ingest.index_file", lambda *args, **kwargs: 1)
    content = io.BytesIO(b"# Consent Standard\nAll participants must consent.")
    content.name = "consent-standard.md"
    policy = dict(
        document_key="consent", version=1, owner="Operations", effective_from="2020-01-01"
    )
    path, count = upload_and_index(
        isolated_runtime, content, "company", "internal", actor=ADMIN, version_metadata=policy
    )
    assert count == 1 and json.loads(policy_path(path).read_text())["version"] == 1
    bad = io.BytesIO(b"# Another Standard\nA different document.")
    bad.name = "another-standard.md"

    def fail(*args, **kwargs):
        raise RuntimeError("index unavailable")

    monkeypatch.setattr("app.ingest.index_file", fail)
    with pytest.raises(RuntimeError, match="rolled back"):
        upload_and_index(
            isolated_runtime,
            bad,
            "company",
            "internal",
            actor=ADMIN,
            version_metadata={**policy, "document_key": "another"},
        )
    assert not (path.parent / "another-standard.md").exists()
    assert not policy_path(path.parent / "another-standard.md").exists()
    assert path.is_file()


def test_topic_discovery_uses_only_authorized_titles(isolated_runtime, monkeypatch):
    service = RagService(isolated_runtime)
    # An employee without Legal never receives this title in the real catalog.
    monkeypatch.setattr(service, "list_documents", lambda *a: type("Result", (), {"sources": []})())
    result = service.ask("nda", MAYA)
    assert result.blocked_reason and not result.sources


@pytest.mark.parametrize("managed", [True, False])
def test_upload_collision_preserves_preexisting_metadata(isolated_runtime, managed):
    path = isolated_runtime.upload_dir / "company/internal/consent-standard.md"
    path.parent.mkdir(parents=True)
    sidecar = policy_path(path)
    original = b'{"note": "existing private metadata"}'
    sidecar.write_bytes(original)
    upload = io.BytesIO(b"# Consent Standard\nAll participants must consent.")
    upload.name = path.name
    with pytest.raises(RuntimeError, match="rolled back"):
        upload_and_index(
            isolated_runtime,
            upload,
            "company",
            "internal",
            actor=ADMIN,
            version_metadata=dict(
                document_key="consent", version=1, owner="Operations", effective_from="2020-01-01"
            )
            if managed
            else None,
        )
    assert not path.exists() and sidecar.read_bytes() == original


@pytest.mark.parametrize("score, retained", [(3.0, True), (-1.0, False)])
def test_reranking_retains_positive_managed_procedure_not_weak_context(
    isolated_runtime, monkeypatch, score, retained
):
    settings = isolated_runtime.model_copy(update={"rerank_mode": "cross_encoder"})
    service = RagService(settings)
    catalog = RetrievedSource(
        "Customer data export.",
        "catalog.md",
        "company",
        "internal",
        "Company Document Catalog",
        rerank_score=20.0,
    )
    faq = RetrievedSource(
        "Customer data export FAQ.",
        "faq.md",
        "company",
        "internal",
        "Customer Data Export FAQ",
        rerank_score=6.0,
    )
    procedure = RetrievedSource(
        "Customer data export procedure.",
        "procedure.md",
        "company",
        "internal",
        "Customer Data Export Procedure",
        version=2,
        rerank_score=score,
    )
    monkeypatch.setattr(
        service, "_dense_candidates", lambda *a: [("a", catalog), ("b", faq), ("c", procedure)]
    )
    monkeypatch.setattr(
        "app.rag.version_selection", lambda *a: {str(Path("procedure.md").resolve())}
    )

    def ranked(question, sources, mode):
        assert catalog not in sources
        return sources, "applied", 1.0

    monkeypatch.setattr("app.rerank.rerank_sources", ranked)
    result = service.retrieve("customer data export limit", MAYA, mode="vector")
    assert faq in result.sources and (procedure in result.sources) is retained
