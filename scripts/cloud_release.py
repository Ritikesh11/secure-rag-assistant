"""Guard a finite, public-repository check-and-promote workflow. No code generation."""

import argparse
import base64
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

REPOSITORY = "Ritikesh11/secure-rag-assistant"
SOURCE = "codex/portfolio-release"
TARGET = "codex/verified-portfolio"
RELEASE_TAG = "v1.0.0"
RELEASE_SHA = "37947f5d5c29041bc13d3daebd937dfe752b488b"
RELEASE_AT = datetime(2026, 12, 21, 18, tzinfo=ZoneInfo("America/New_York"))
WORKFLOW = "cloud-review.yml"
PLAN_PATH = ".github/release-plan.json"


def read_plan(raw):
    plan = json.loads(raw)
    if not isinstance(plan, dict) or set(plan) != {
        "version", "enabled", "repository", "source_branch", "approved_commit",
        "target_branch", "timezone", "start_date", "business_days",
    }:
        raise ValueError("Invalid release-plan fields.")
    if type(plan["version"]) is not int or plan["version"] != 1 or type(plan["enabled"]) is not bool:
        raise ValueError("Invalid release-plan version or enabled flag.")
    if (plan["repository"], plan["source_branch"], plan["target_branch"], plan["timezone"]) != (
        REPOSITORY, SOURCE, TARGET, "America/New_York"
    ):
        raise ValueError("Repository, branches and timezone must match the reviewed policy.")
    if not isinstance(plan["approved_commit"], str) or not re.fullmatch(r"[a-f0-9]{40}", plan["approved_commit"]):
        raise ValueError("Approve one full commit SHA, not a moving ref.")
    if type(plan["business_days"]) is not int or not 1 <= plan["business_days"] <= 14:
        raise ValueError("The release window must contain 1-14 weekdays.")
    if date.fromisoformat(plan["start_date"]).isoformat() != plan["start_date"]:
        raise ValueError("Use an ISO calendar start date.")
    return plan


def end_date(plan):
    day, remaining = date.fromisoformat(plan["start_date"]), plan["business_days"]
    while True:
        if day.weekday() < 5:
            remaining -= 1
            if not remaining:
                return day
        day += timedelta(days=1)


def window(plan, now=None):
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("Use an aware timestamp.")
    day = now.astimezone(ZoneInfo(plan["timezone"])).date()
    last = end_date(plan)
    return (
        plan["enabled"] and date.fromisoformat(plan["start_date"]) <= day <= last and day.weekday() < 5,
        day > last,
    )


def require_public(metadata):
    if metadata.get("full_name") != REPOSITORY or metadata.get("private") is not False or metadata.get("default_branch") != "main":
        raise ValueError("Cloud checks require this public repository with main as default branch.")


class GitHub:
    def __init__(self, token):
        if not token:
            raise ValueError("A scoped workflow token is required.")
        self.token = token

    def call(self, path="", *, method="GET", data=None, missing_ok=False):
        request = urllib.request.Request(
            "https://api.github.com/repos/"+REPOSITORY+path,
            data=json.dumps(data).encode() if data is not None else None,
            method=method,
            headers={"Authorization": "Bearer "+self.token, "Accept": "application/vnd.github+json",
                     "User-Agent": "secure-rag-cloud-review", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as exc:
            if missing_ok and exc.code == 404:
                return None
            raise ValueError(f"GitHub API request failed with HTTP {exc.code}.") from None


def require_approved_source(api, plan):
    branch = api.call("/git/ref/heads/"+SOURCE)
    if not branch or branch.get("ref") != "refs/heads/"+SOURCE or branch["object"]["sha"] != plan["approved_commit"]:
        raise ValueError("Source head differs from the explicitly approved commit; publication stopped.")


def prepare(raw, api, now=None):
    plan = read_plan(raw)
    require_public(api.call())
    active, expired = window(plan, now)
    if active:
        require_approved_source(api, plan)
    return {
        "active": str(active).lower(), "expired": str(expired).lower(),
        "candidate_sha": plan["approved_commit"], "plan_digest": hashlib.sha256(raw).hexdigest(),
        "end_date": end_date(plan).isoformat(),
    }


def live_plan(api):
    document = api.call("/contents/"+PLAN_PATH+"?ref=main")
    if not document or document.get("encoding") != "base64":
        raise ValueError("Current approval could not be read.")
    raw = base64.b64decode(document["content"], validate=False)
    return raw, read_plan(raw)


def publish(api, expected_sha, expected_digest, *, dry_run=False, now=None):
    require_public(api.call())
    raw, plan = live_plan(api)
    if hashlib.sha256(raw).hexdigest() != expected_digest or plan["approved_commit"] != expected_sha:
        raise ValueError("Approval changed while tests ran; publication stopped.")
    if not window(plan, now)[0]:
        raise ValueError("Publication is outside the enabled weekday window.")
    require_approved_source(api, plan)
    current = api.call("/git/ref/heads/"+TARGET, missing_ok=True)
    if current and current["object"]["sha"] == expected_sha:
        return "Verified branch is already at the approved commit; no write performed."
    if current:
        comparison = api.call("/compare/"+current["object"]["sha"]+"..."+expected_sha)
        if comparison.get("status") != "ahead":
            raise ValueError("Verified branch would not fast-forward; publication stopped.")
    if dry_run:
        return "Dry run passed; no branch was changed."
    if current:
        api.call("/git/refs/heads/"+TARGET, method="PATCH", data={"sha": expected_sha, "force": False})
    else:
        api.call("/git/refs", method="POST", data={"ref": "refs/heads/"+TARGET, "sha": expected_sha})
    observed = api.call("/git/ref/heads/"+TARGET)
    if not observed or observed["object"]["sha"] != expected_sha:
        raise ValueError("Published branch verification failed.")
    return "Published the tested commit to "+TARGET+"; no new commit was created."


def release_once(api, expected_sha, expected_digest, *, now=None):
    """Publish only a verified, pinned commit. Never replace an existing Git tag or release."""
    now = now or datetime.now(UTC)
    require_public(api.call())
    raw, plan = live_plan(api)
    if (expected_sha != RELEASE_SHA or expected_sha != plan["approved_commit"]
            or hashlib.sha256(raw).hexdigest() != expected_digest):
        raise ValueError("Release approval changed.")
    if not window(plan, now)[0] or now < RELEASE_AT:
        raise ValueError("Outside release window.")
    require_approved_source(api, plan)
    verified = api.call("/git/ref/heads/"+TARGET)
    if not verified or verified["object"]["sha"] != expected_sha:
        raise ValueError("Verified branch differs from the release candidate.")
    tag_path = "/git/ref/tags/"+RELEASE_TAG
    tag = api.call(tag_path, missing_ok=True)
    if tag and (tag["object"]["type"] != "commit" or tag["object"]["sha"] != expected_sha):
        raise ValueError("Existing release tag points elsewhere.")
    existing = api.call("/releases/tags/"+RELEASE_TAG, missing_ok=True)
    if existing:
        if not tag or existing.get("draft") or existing.get("prerelease"):
            raise ValueError("Refusing to replace an existing release.")
        return "v1.0.0 already published at the approved commit; no write performed."
    runs = api.call("/actions/workflows/ci.yml/runs?event=push&head_sha="+expected_sha)
    latest = max((r for r in runs["workflow_runs"] if r["head_sha"] == expected_sha
                  and r["head_branch"] == SOURCE), key=lambda r: r["id"], default=None)
    if not latest or latest["conclusion"] != "success":
        raise ValueError("Candidate push CI is missing or not green.")
    if not tag:
        api.call("/git/refs", method="POST", data={"ref":"refs/tags/"+RELEASE_TAG, "sha":expected_sha})
    # A failed release request may leave a correct tag. Reuse it on the next scheduled run.
    observed = api.call(tag_path)
    if observed["object"]["type"] != "commit" or observed["object"]["sha"] != expected_sha:
        raise ValueError("Release tag verification failed.")
    created = api.call("/releases", method="POST", data={
        "tag_name": RELEASE_TAG, "target_commitish": expected_sha,
        "name": "Secure RAG Assistant v1.0.0",
        "body": "Local-first question planning, cited quarterly comparisons, searchable conversations "
                "and role-checked monitoring. Run locally without a model key.\n\n"
                "[Demo, test results and limitations](https://github.com/"+REPOSITORY+"/blob/"
                +expected_sha+"/docs/RELEASE_1.md)",
        "draft": False, "prerelease": False,
    })
    if created.get("tag_name") != RELEASE_TAG or created.get("draft") is not False:
        raise ValueError("Could not verify release creation.")
    return "Published v1.0.0 from "+expected_sha


def stop_expired(api, now=None):
    require_public(api.call())
    _, plan = live_plan(api)
    if not window(plan, now)[1]:
        raise ValueError("The schedule has not expired; disabling was refused.")
    api.call("/actions/workflows/"+WORKFLOW+"/disable", method="PUT")
    return "Weekday window ended; this workflow was disabled."


def emit(message):
    print(message)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as handle:
            handle.write(message+"\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["plan", "publish", "release", "stop"])
    parser.add_argument("--plan", type=Path, default=Path(PLAN_PATH))
    parser.add_argument("--expected-sha")
    parser.add_argument("--plan-digest")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        if os.environ.get("GITHUB_REPOSITORY") != REPOSITORY or os.environ.get("GITHUB_REF") != "refs/heads/main":
            raise ValueError("Only the reviewed main-branch workflow may run this operation.")
        api = GitHub(os.environ.get("GH_TOKEN"))
        if args.operation == "plan":
            result = prepare(args.plan.read_bytes(), api)
            if os.environ.get("GITHUB_OUTPUT"):
                with Path(os.environ["GITHUB_OUTPUT"]).open("a") as handle:
                    for key, value in result.items():
                        handle.write(f"{key}={value}\n")
            emit(json.dumps(result, sort_keys=True))
        elif args.operation == "release":
            if os.environ.get("GITHUB_EVENT_NAME") != "schedule" or args.dry_run:
                raise ValueError("Only the scheduled event can publish a release.")
            emit(release_once(api, args.expected_sha, args.plan_digest))
        elif args.operation == "publish":
            if not args.expected_sha or not args.plan_digest:
                raise ValueError("The tested SHA and original approval digest are required.")
            emit(publish(api, args.expected_sha, args.plan_digest, dry_run=args.dry_run))
        else:
            emit(stop_expired(api))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit("Cloud review stopped: "+str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
