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


def private_path(name):
    path = Path(name)
    return (
        name in BANNED
        or path.name == ".env"
        or (path.name.startswith(".env.") and path.name != ".env.example")
        or name.endswith(".streamlit/secrets.toml")
        or any(part in {".venv", ".local", ".runtime", ".backups", ".aws", ".ssh",
                       "chroma_db", "logs", "__pycache__", "legacy-backups"} for part in path.parts)
        or "resume_updated" in name or path.name.lower().startswith("resume")
        or "termination_project_progress_report" in name
        or path.suffix.lower() in {".sqlite", ".sqlite3", ".db"}
        or name.endswith(("-journal", "-wal", "-shm"))
    )


def main():
    result = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True)
    paths = [p.decode() for p in result.stdout.split(b"\x00") if p]
    problems = []
    for name in paths:
        if private_path(name):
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
