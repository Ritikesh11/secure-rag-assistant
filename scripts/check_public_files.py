"""Scan candidate tracked files without printing secret values."""

import re
import subprocess
from pathlib import Path

PATTERNS = [
    re.compile(rb"gsk_[A-Za-z0-9]{20,}"),
    re.compile(rb"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(rb"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(rb"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{24,}"),
    re.compile(rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(rb"AIza[A-Za-z0-9_-]{30,}"),
    re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----"),
    re.compile(rb"\bB\d{8}\b"),
]
BANNED = {".env", "data/users.json"}


def main():
    result = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True)
    paths = [p.decode() for p in result.stdout.split(b"\x00") if p]
    problems = []
    for name in paths:
        if (
            name in BANNED
            or Path(name).name == ".env"
            or (Path(name).name.startswith(".env.") and Path(name).name != ".env.example")
            or name.endswith(".streamlit/secrets.toml")
            or any(
                part in {".venv", ".local", ".runtime", "chroma_db", "logs", "__pycache__", "legacy-backups"}
                for part in Path(name).parts
            )
            or "resume_updated" in name
            or "termination_project_progress_report" in name
            or Path(name).suffix.lower() in {".sqlite", ".sqlite3", ".db"}
            or name.endswith(("-journal", "-wal", "-shm"))
        ):
            problems.append((name, "private/generated path"))
            continue
        path = Path(name)
        if path.is_file() and any(pattern.search(path.read_bytes()) for pattern in PATTERNS):
            problems.append((name, "possible secret/personal identifier"))
    for path, reason in problems:
        print(f"FAIL {path}: {reason}")
    print(f"Public-file scan: {len(paths)} candidates; {len(problems)} problems.")
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
