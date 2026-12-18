"""Scan reachable commit/tree content, including deleted files, without secret output."""

import argparse
import io
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.check_public_files import PATTERNS, private_path

LEGACY_BASELINE = "edd5c6f87a8df7df9dd52a31b0a9b7d2964eb744"
LEGACY_DEMO_BLOB = "e97f870b2a3f8a3d0207b98ae16f38ffe44c508c"


def git(repo, *arguments):
    return subprocess.check_output(["git", "-C", str(repo), *arguments], stderr=subprocess.PIPE)


def safe_name(value):
    raw = value.encode()
    for pattern in PATTERNS:
        raw = pattern.sub(b"[REDACTED]", raw)
    return raw.decode(errors="replace")


def historical_demo(repo, commit, name, oid):
    if name != "data/users.json" or oid.decode() != LEGACY_DEMO_BLOB:
        return False
    # Audited bytes equal that baseline's seven hardcoded synthetic defaults.
    # The exception cannot apply to later commits, new stores, or changed bytes.
    result = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", commit, LEGACY_BASELINE],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    return result.returncode == 0


def scan(repo, ref="HEAD", *, decode_pdfs=True):
    commits = git(repo, "rev-list", "--end-of-options", ref).decode().splitlines()
    seen, problems, exemptions, decoded_pdfs = set(), set(), set(), set()
    for commit in commits:
        message = git(repo, "cat-file", "commit", commit)
        if any(pattern.search(message) for pattern in PATTERNS):
            problems.add((commit[:12], "commit message", "possible secret/personal identifier"))
        for entry in git(repo, "ls-tree", "-rz", "--full-tree", commit).split(b"\x00"):
            if not entry:
                continue
            descriptor, raw_path = entry.split(b"\t", 1)
            _, kind, oid = descriptor.split()
            name = raw_path.decode(errors="replace")
            if private_path(name):
                if historical_demo(repo, commit, name, oid):
                    exemptions.add((commit[:12], name))
                else:
                    problems.add((commit[:12], safe_name(name), "private/generated path in history"))
            pdf = decode_pdfs and name.lower().endswith(".pdf")
            if kind != b"blob" or (oid in seen and not (pdf and oid not in decoded_pdfs)):
                continue
            seen.add(oid)
            if int(git(repo, "cat-file", "-s", oid.decode())) > 20*1024*1024:
                problems.add((commit[:12], safe_name(name), "blob exceeds audit size limit"))
                continue
            content = git(repo, "cat-file", "blob", oid.decode())
            if pdf:
                decoded_pdfs.add(oid)
                try:
                    from pypdf import PdfReader
                    content += b"\n"+"\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(content)).pages).encode()
                except Exception:
                    problems.add((commit[:12], safe_name(name), "PDF text could not be audited"))
            if any(pattern.search(content) for pattern in PATTERNS):
                problems.add((commit[:12], safe_name(name), "possible secret/personal identifier"))
    return {"commits": len(commits), "blobs": len(seen), "problems": sorted(problems),
            "historical_demo_entries": len(exemptions)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--ref", default="HEAD")
    args = parser.parse_args()
    try:
        report = scan(args.repo, args.ref)
    except subprocess.CalledProcessError:
        print("History could not be fully audited; publication must stop.")
        return 1
    for commit, name, reason in report["problems"]:
        print(f"FAIL {commit} {name}: {reason}")
    print(f"History scan: {report['commits']} commits; {report['blobs']} blobs; {len(report['problems'])} problems.")
    print(f"Exact pre-baseline synthetic demo entries: {report['historical_demo_entries']} (not private runtime accounts).")
    return int(bool(report["problems"]))


if __name__ == "__main__":
    raise SystemExit(main())
