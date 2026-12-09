from pathlib import Path

from app.ingest import chunks_for_file, read_document_pages, index_file, source_key
from app.rag import RetrievedSource, build_llm_context
from app.rbac import DEMO_USERS, can_access_document


class MemoryCollection:
    def __init__(self):
        self.rows = {}

    def get(self, where, include):
        ids = [k for k, v in self.rows.items() if v[1]["source"] == where["source"]]
        return {"ids": ids}

    def upsert(self, ids, documents, metadatas):
        self.rows.update({key: (text, meta) for key, text, meta in zip(ids, documents, metadatas)})

    def delete(self, ids):
        for key in ids:
            del self.rows[key]


def test_stable_index_ids_updated_and_shortened(tmp_path):
    root = tmp_path / "finance/confidential"
    root.mkdir(parents=True)
    path = root / "policy.md"
    path.write_text("# Policy\n" + "Finance policy budget. " * 130)
    collection = MemoryCollection()
    count = index_file(path, tmp_path, collection)
    ids = set(collection.rows)
    assert count > 1
    index_file(path, tmp_path, collection)
    assert set(collection.rows) == ids
    (root / "aaa.md").write_text("Other document.")
    index_file(root / "aaa.md", tmp_path, collection)
    assert set(collection.get(where={"source": source_key(path)}, include=[])["ids"]) == ids
    path.write_text("# Policy\nShort updated finance policy.")
    assert index_file(path, tmp_path, collection) == 1
    assert len(collection.get(where={"source": source_key(path)}, include=[])["ids"]) == 1


def test_pdf_pages_are_not_concatenated_and_citations_match():
    path = Path("data/sample_docs/company/internal/employee-handbook.pdf")
    pages = read_document_pages(path)
    assert len(pages) == 2
    assert "meeting rooms" in pages[0][0].lower()
    assert "USD 600" in pages[1][0]
    ids, texts, metas = chunks_for_file(path, Path("data/sample_docs"))
    assert [meta["page"] for meta in metas] == [1, 2]
    assert "USD 600" not in texts[0]
    context = build_llm_context(
        "What is the learning allowance?",
        [
            RetrievedSource(
                texts[1], metas[1]["source"], "company", "internal", "Employee Handbook", page=2
            )
        ],
    )
    assert "Employee Handbook, page 2" in context


def test_pdf_rbac_uses_same_metadata():
    path = Path("data/sample_docs/finance/confidential/vendor-payment-guide.pdf")
    _, texts, metas = chunks_for_file(path, Path("data/sample_docs"))
    maya = DEMO_USERS["maya.marketing@northstar.local"]
    priya = DEMO_USERS["priya.finance@northstar.local"]
    assert len(texts) == 2
    assert all(not can_access_document(maya, meta) for meta in metas)
    assert all(can_access_document(priya, meta) for meta in metas)
