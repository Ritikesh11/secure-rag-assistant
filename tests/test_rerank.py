from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.rag import RetrievedSource
from app.rerank import rerank_sources


def sources():
    return [
        RetrievedSource("Wrong topic", "one.md", "company", "internal", "One"),
        RetrievedSource("Correct passage", "two.pdf", "finance", "confidential", "Two", page=2),
    ]


def test_reranker_preserves_metadata_and_stable_ties(monkeypatch):
    monkeypatch.setattr(
        "app.rerank.load_model", lambda: SimpleNamespace(predict=lambda *a, **k: [-4, 8])
    )
    original = sources()
    ranked, status, elapsed = rerank_sources("question", original, "cross_encoder")
    assert status == "applied" and elapsed >= 0
    assert ranked[0] == replace(original[1], rerank_score=8)
    assert ranked[0].page == 2 and ranked[0].department == "finance"
    assert not original[0].rerank_score


@pytest.mark.parametrize("bad", [[float("nan"), 2], [2], [None, 2]])
def test_invalid_scores_fall_back_without_fabricating_scores(monkeypatch, bad):
    monkeypatch.setattr(
        "app.rerank.load_model", lambda: SimpleNamespace(predict=lambda *a, **k: bad)
    )
    original = sources()
    ranked, status, _ = rerank_sources("q", original, "cross_encoder")
    assert status == "unavailable" and ranked == original


def test_missing_weights_do_not_download_or_break_retrieval(monkeypatch):
    def missing():
        raise OSError("not cached")

    monkeypatch.setattr("app.rerank.load_model", missing)
    assert rerank_sources("q", sources(), "cross_encoder")[1] == "unavailable"
    assert rerank_sources("q", sources())[1] == "off"
