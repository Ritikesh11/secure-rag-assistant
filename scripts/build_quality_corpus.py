"""Materialize reviewed synthetic fixtures; never overwrite a changed document."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.versions import DocumentPolicy, policy_path


def build(output):
    records = json.loads((ROOT / "data/quality_corpus.json").read_text())
    pending = []
    for record in records:
        relative = Path(record["path"])
        if relative.is_absolute() or ".." in relative.parts or relative.suffix != ".md":
            raise ValueError("Invalid synthetic document path.")
        path = output / relative
        if not path.resolve().is_relative_to(output.resolve()):
            raise ValueError("Output resolves outside the selected directory.")
        text = f"# {record['title']}\n\n{record['body']}\n"
        pending.append((path, text))
        if record.get("policy"):
            policy = DocumentPolicy.model_validate(record["policy"])
            pending.append(
                (policy_path(path), json.dumps(policy.model_dump(mode="json"), indent=2) + "\n")
            )
    for path, content in pending:
        if path.exists() and path.read_text() != content:
            raise ValueError(f"Refusing to overwrite changed document: {path.name}")
    for path, content in pending:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with path.open("x", encoding="utf-8") as handle:
                handle.write(content)
    return len(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/quality-corpus")
    args = parser.parse_args()
    print(f"Materialized {build(args.output)} synthetic documents.")


if __name__ == "__main__":
    main()
