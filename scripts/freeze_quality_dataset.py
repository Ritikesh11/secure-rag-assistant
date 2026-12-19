"""Freeze development fixtures once; changed fixtures require an explicitly new benchmark version."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def snapshot():
    paths = [ROOT / "evals/quality_challenge.json", ROOT / "data/quality_corpus.json"]
    paths += sorted(
        p
        for p in (ROOT / "data/sample_docs").rglob("*")
        if p.is_file()
        and (p.suffix.lower() in {".md", ".txt", ".pdf"} or p.name.endswith(".metadata.json"))
    )
    return {
        "benchmark_version": 1,
        "provenance": "Frozen synthetic development challenge, not independently authored or held out from the coding assistant.",
        "files": {
            p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths
        },
    }


def main():
    destination = ROOT / "evals/quality_manifest.json"
    manifest = snapshot()
    if destination.exists() and json.loads(destination.read_text()) != manifest:
        raise SystemExit(
            "Frozen fixtures changed. Create and review a new benchmark version; do not silently refresh this manifest."
        )
    if not destination.exists():
        with destination.open("x") as handle:
            json.dump(manifest, handle, indent=2)
            handle.write("\n")
    print(f"Frozen benchmark v1: {len(manifest['files'])} files verified.")


if __name__ == "__main__":
    main()
