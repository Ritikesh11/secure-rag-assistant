import argparse
import hashlib
from pathlib import Path

import chromadb
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.config import get_settings

SUPPORTED_SUFFIXES = {".md", ".pdf", ".txt"}
KNOWN_CLASSIFICATIONS = {"public", "internal", "confidential", "restricted"}
KNOWN_DEPARTMENTS = {"company", "engineering", "executive", "finance", "hr", "legal", "marketing"}
ROOT = Path(__file__).resolve().parents[1]


def source_key(path: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(ROOT).as_posix()
    except ValueError:
        return resolved.as_posix()


def document_title(path: Path) -> str:
    if path.suffix.lower() in {".md", ".txt"} and path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("# "):
                return stripped[2:].strip()
            if stripped:
                break
    return path.stem.replace("-", " ").replace("_", " ").title()


def parse_metadata(path: Path) -> dict:
    metadata = {
        "department": "company",
        "classification": "internal",
        "source": source_key(path),
        "title": document_title(path),
    }
    # Only the immediate department/classification directories determine access.
    if path.parent.name.lower() in KNOWN_CLASSIFICATIONS:
        metadata["classification"] = path.parent.name.lower()
        metadata["department"] = path.parent.parent.name.lower()
    if metadata["department"] not in KNOWN_DEPARTMENTS:
        raise ValueError("Unknown document department.")
    from app.versions import policy_metadata

    metadata.update(policy_metadata(path))
    return metadata


def read_document_pages(path: Path) -> list[tuple[str, int]]:
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise ValueError("Encrypted PDFs are not supported.")
        if len(reader.pages) > 100:
            raise ValueError("PDFs must contain at most 100 pages.")
        pages = [(page.extract_text() or "", number) for number, page in enumerate(reader.pages, 1)]
    else:
        pages = [(path.read_text(encoding="utf-8"), 0)]
    if not any(text.strip() for text, _ in pages):
        raise ValueError("No extractable text. Scanned PDFs need OCR before upload.")
    return pages


def read_document_text(path: Path) -> str:
    return "\n".join(text for text, _ in read_document_pages(path))


def load_documents(source_dir: Path) -> list[tuple[str, dict]]:
    docs = []
    for path in sorted(source_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES:
            if not path.resolve().is_relative_to(source_dir.resolve()):
                raise ValueError("Document resolves outside the selected index directory.")
            metadata = parse_metadata(path)
            for text, page in read_document_pages(path):
                if text.strip():
                    docs.append((text, {**metadata, "page": page}))
    return docs


def get_collection(settings=None):
    settings = settings or get_settings()
    client = chromadb.PersistentClient(path=str(settings.chroma_dir))
    return client.get_or_create_collection(
        name=settings.collection_name,
        embedding_function=SentenceTransformerEmbeddingFunction(
            model_name=settings.embedding_model
        ),
        metadata={"hnsw:space": "cosine"},
    )


def chunks_for_file(path: Path, root: Path) -> tuple[list[str], list[str], list[dict]]:
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Document resolves outside the selected index directory.")
    metadata = parse_metadata(path)
    document_id = hashlib.sha256(metadata["source"].encode()).hexdigest()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    splitter = RecursiveCharacterTextSplitter(chunk_size=900, chunk_overlap=120)
    ids, chunks, metas = [], [], []
    for text, page in read_document_pages(path):
        for number, chunk in enumerate(splitter.split_text(text)):
            chunk_hash = hashlib.sha256(chunk.encode()).hexdigest()[:16]
            ids.append(f"{document_id}:{page}:{number}:{chunk_hash}")
            chunks.append(chunk)
            metas.append(
                {
                    **metadata,
                    "document_id": document_id,
                    "content_hash": digest,
                    "index_root": source_key(root),
                    "page": page,
                    "chunk": number,
                }
            )
    return ids, chunks, metas


def index_file(path: Path, root: Path, collection=None, *, settings=None) -> int:
    collection = collection if collection is not None else get_collection()
    ids, chunks, metas = chunks_for_file(path, root)
    old_ids = collection.get(where={"source": source_key(path)}, include=[])["ids"]
    if chunks:
        collection.upsert(ids=ids, documents=chunks, metadatas=metas)
    stale = sorted(set(old_ids) - set(ids))
    if stale:
        collection.delete(ids=stale)
    if settings is not None:
        from app.search import KeywordIndex

        KeywordIndex(settings.db_path).replace_source(source_key(path), ids, chunks, metas)
    return len(chunks)


def ingest(source_dir: Path, reset: bool = False, *, settings=None) -> int:
    if not source_dir.is_dir():
        raise ValueError(f"Document folder does not exist: {source_dir}")
    files = sorted(
        p for p in source_dir.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES
    )
    # Parse every file before modifying the index, so malformed input preserves the old index.
    for path in files:
        chunks_for_file(path, source_dir)
    settings = settings or get_settings()
    from app.versions import version_selection

    version_selection(settings)
    collection = get_collection(settings)
    if reset:
        existing = collection.get(include=[])["ids"]
        if existing:
            collection.delete(ids=existing)
    count = sum(index_file(path, source_dir, collection, settings=settings) for path in files)
    old = collection.get(where={"index_root": source_key(source_dir)}, include=["metadatas"])
    present = {source_key(p) for p in files}
    stale = [
        id_ for id_, meta in zip(old["ids"], old["metadatas"]) if meta["source"] not in present
    ]
    if stale:
        collection.delete(ids=stale)
    from app.search import KeywordIndex, rebuild_keyword_index

    if reset:
        rebuild_keyword_index(settings)
    else:
        KeywordIndex(settings.db_path).prune(source_key(source_dir), present)
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Index synthetic company documents into Chroma.")
    parser.add_argument("--source", type=Path, default=Path("data/sample_docs"))
    parser.add_argument(
        "--reset", action="store_true", help="Clear the collection; rebuild uploads afterward too."
    )
    args = parser.parse_args()
    print(f"Indexed {ingest(args.source, args.reset)} chunks from {args.source}")


if __name__ == "__main__":
    main()
