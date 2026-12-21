"""Release-control tests also run with stdlib unittest before dependency install."""

import base64
import hashlib
import json
import subprocess
import tempfile
import unittest
import urllib.error
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from scripts import cloud_release as release
from scripts.check_git_history import scan, historical_demo, LEGACY_DEMO_BLOB

PLAN = Path(__file__).resolve().parents[1] / ".github/release-plan.json"
NOW = datetime(2026, 12, 18, 23, 0, tzinfo=UTC)


class FakeGitHub:
    def __init__(self, raw=None):
        self.raw = raw or PLAN.read_bytes()
        self.source = json.loads(self.raw)["approved_commit"]
        self.target = None
        self.visibility = False
        self.comparison = "ahead"
        self.writes = []
        self.tag, self.release = None, None
        self.runs = [dict(head_branch=release.SOURCE, head_sha=self.source, conclusion="success", id=1)]

    def call(self, path="", *, method="GET", data=None, missing_ok=False):
        if method != "GET":
            self.writes.append((method, path, data))
            if path == "/releases":
                self.release = data
                return data
            if data and data.get("ref", "").startswith("refs/tags/"):
                self.tag = data["sha"]
                return None
            if path.startswith("/git/refs"):
                self.target = data["sha"]
            return None
        if path == "":
            return {"full_name": release.REPOSITORY, "private": self.visibility, "default_branch": "main"}
        if path.startswith("/contents/"):
            return {"encoding": "base64", "content": base64.b64encode(self.raw).decode()}
        if path == "/git/ref/heads/"+release.SOURCE:
            return {"ref": "refs/heads/"+release.SOURCE, "object": {"sha": self.source}}
        if path == "/git/ref/heads/"+release.TARGET:
            return {"object": {"sha": self.target}} if self.target else None
        if path.startswith("/compare/"):
            return {"status": self.comparison}
        if path == "/git/ref/tags/v1.0.0":
            return {"object": {"type": "commit", "sha": self.tag}} if self.tag else None
        if path == "/releases/tags/v1.0.0":
            return self.release
        if path == "/actions/workflows/ci.yml/runs?event=push&head_sha="+release.RELEASE_SHA:
            return {"workflow_runs": self.runs}
        raise AssertionError("Unexpected API endpoint.")


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        fixture = json.loads(PLAN.read_bytes())
        fixture.update(start_date="2026-12-18", business_days=14, enabled=True)
        self.raw = json.dumps(fixture).encode()
        self.plan = release.read_plan(self.raw)
        self.digest = hashlib.sha256(self.raw).hexdigest()
        self.api = FakeGitHub(self.raw)

    def test_actual_plan_matches_the_reviewed_schema(self):
        self.assertEqual(release.read_plan(PLAN.read_bytes())["approved_commit"], release.RELEASE_SHA)

    def release_v1(self, now=release.RELEASE_AT):
        return release.release_once(self.api, self.plan["approved_commit"], self.digest, now=now)

    def test_release_exact_tag_once_and_never_rewrite(self):
        self.api.target = release.RELEASE_SHA
        self.release_v1()
        self.assertEqual(self.api.tag, release.RELEASE_SHA)
        self.assertEqual(self.api.release["target_commitish"], release.RELEASE_SHA)
        self.assertFalse(self.api.release["draft"])
        self.assertIn("no write", self.release_v1())
        self.assertEqual([w[1] for w in self.api.writes], ["/git/refs", "/releases"])

    def test_release_reuses_verified_tag_after_partial_failure(self):
        self.api.target = self.api.tag = release.RELEASE_SHA
        self.release_v1()
        self.assertEqual([w[1] for w in self.api.writes], ["/releases"])

    def test_release_refuses_unverified_early_expired_or_conflicting_target(self):
        with self.assertRaises(ValueError):
            self.release_v1()
        self.api.target = release.RELEASE_SHA
        for day in (NOW, datetime(2026, 12, 21, 22, 59, tzinfo=UTC), datetime(2027,1,7,23,tzinfo=UTC)):
            with self.assertRaises(ValueError):
                self.release_v1(day)
        self.api.tag = "a"*40
        with self.assertRaises(ValueError):
            self.release_v1()
        self.assertFalse(self.api.writes)

    def test_release_requires_latest_matching_success_and_live_approval(self):
        self.api.target = release.RELEASE_SHA
        success = self.api.runs[0]
        for runs in ([], [{**success, "head_branch":"main"}], [success, {**success,"id":2,"conclusion":None}],
                     [{**success, "conclusion":"failure"}]):
            self.api.runs = runs
            with self.assertRaises(ValueError):
                self.release_v1()
        self.api.runs = [success]
        self.api.raw += b"\n"
        with self.assertRaises(ValueError):
            self.release_v1()
        self.assertFalse(self.api.writes)

    def promote(self, **kwargs):
        return release.publish(self.api, self.plan["approved_commit"], self.digest, now=NOW, **kwargs)

    def test_only_fixed_repository_and_non_main_refs_are_accepted(self):
        for key, value in [("repository", "another/repo"), ("source_branch", "main"),
                           ("target_branch", "main"), ("approved_commit", "main"),
                           ("timezone", "UTC"), ("business_days", 0),
                           ("business_days", 15), ("business_days", True),
                           ("enabled", "true")]:
            with self.subTest(key=key, value=value), self.assertRaises((ValueError, TypeError)):
                release.read_plan(json.dumps({**self.plan, key: value}).encode())

    def test_fourteen_weekdays_end_on_january_six(self):
        self.assertEqual(release.end_date(self.plan).isoformat(), "2027-01-06")
        self.assertEqual(release.window(self.plan, NOW), (True, False))
        # Saturday UTC can still be Friday evening in New York.
        self.assertEqual(release.window(self.plan, datetime(2026, 12, 19, 1, tzinfo=UTC)), (True, False))
        self.assertEqual(release.window(self.plan, datetime(2026, 12, 19, 17, tzinfo=UTC)), (False, False))
        self.assertEqual(release.window(self.plan, datetime(2027, 1, 7, 5, tzinfo=UTC)), (False, True))

    def test_prepare_checks_exact_approval(self):
        result = release.prepare(self.raw, self.api, NOW)
        self.assertEqual(result["active"], "true")
        self.assertEqual(result["candidate_sha"], self.plan["approved_commit"])
        self.api.source = "b"*40
        with self.assertRaisesRegex(ValueError, "approved"):
            release.prepare(self.raw, self.api, NOW)

    def test_private_repository_fails_closed(self):
        self.api.visibility = True
        with self.assertRaisesRegex(ValueError, "public"):
            release.prepare(self.raw, self.api, NOW)
        with self.assertRaisesRegex(ValueError, "public"):
            self.promote()
        self.assertEqual(self.api.writes, [])

    def test_disabled_or_expired_plan_does_not_schedule_heavy_checks(self):
        raw = json.dumps({**self.plan, "enabled": False}).encode()
        self.assertEqual(release.prepare(raw, self.api, NOW)["active"], "false")
        result = release.prepare(self.raw, self.api, datetime(2027, 1, 7, 23, tzinfo=UTC))
        self.assertEqual((result["active"], result["expired"]), ("false", "true"))

    def test_create_verified_branch_without_creating_a_commit(self):
        self.promote()
        self.assertEqual(self.api.writes, [("POST", "/git/refs", {
            "ref": "refs/heads/"+release.TARGET, "sha": self.plan["approved_commit"]
        })])
        self.assertEqual(self.api.target, self.plan["approved_commit"])

    def test_unchanged_commit_is_a_noop(self):
        self.api.target = self.plan["approved_commit"]
        self.assertIn("no write", self.promote())
        self.assertEqual(self.api.writes, [])

    def test_only_non_forced_fast_forward_is_allowed(self):
        self.api.target = "b"*40
        self.promote()
        self.assertEqual(self.api.writes[0][0], "PATCH")
        self.assertEqual(self.api.writes[0][2], {"sha": self.plan["approved_commit"], "force": False})

    def test_divergence_or_rewind_cannot_overwrite_verified_history(self):
        self.api.target = "b"*40
        for status in ["behind", "diverged"]:
            self.api.comparison = status
            with self.assertRaisesRegex(ValueError, "fast-forward"):
                self.promote()
        self.assertEqual(self.api.writes, [])

    def test_dry_run_never_writes(self):
        self.assertIn("Dry run", self.promote(dry_run=True))
        self.assertEqual(self.api.writes, [])

    def test_approval_or_source_change_during_checks_blocks_publication(self):
        self.api.raw += b"\n"
        with self.assertRaisesRegex(ValueError, "Approval changed"):
            self.promote()
        self.api.raw = self.raw
        self.api.source = "b"*40
        with self.assertRaisesRegex(ValueError, "approved"):
            self.promote()
        self.assertEqual(self.api.writes, [])

    def test_outside_window_cannot_publish(self):
        with self.assertRaisesRegex(ValueError, "window"):
            release.publish(self.api, self.plan["approved_commit"], self.digest,
                            now=datetime(2027, 1, 7, 23, tzinfo=UTC))
        self.assertEqual(self.api.writes, [])

    def test_stop_can_disable_only_this_workflow_after_expiration(self):
        with self.assertRaises(ValueError):
            release.stop_expired(self.api, NOW)
        release.stop_expired(self.api, datetime(2027, 1, 7, 23, tzinfo=UTC))
        self.assertEqual(self.api.writes, [("PUT", "/actions/workflows/cloud-review.yml/disable", None)])

    def test_api_errors_do_not_print_credentials(self):
        secret = "temporary-test-credential"
        error = urllib.error.HTTPError("https://api.github.com", 403, "Forbidden", {}, None)
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(ValueError) as caught:
                release.GitHub(secret).call()
        self.assertNotIn(secret, str(caught.exception))


class HistoryAuditTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.repo = Path(self.directory.name)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Audit Test")
        self.git("config", "user.email", "audit@example.test")

    def tearDown(self):
        self.directory.cleanup()

    def git(self, *arguments):
        return subprocess.check_output(["git", "-C", str(self.repo), *arguments], stderr=subprocess.PIPE)

    def commit(self, message="Fixture"):
        self.git("add", "-A")
        self.git("commit", "-m", message)

    def test_deleted_secrets_remain_detectable_without_printing_values(self):
        fake = "gsk_"+"A"*32
        path = self.repo / "fixture.txt"
        path.write_text(fake)
        self.commit()
        path.unlink()
        self.commit("Remove fixture")
        report = scan(self.repo)
        self.assertTrue(report["problems"])
        self.assertNotIn(fake, str(report))

    def test_private_path_is_detected_even_when_blob_is_shared_and_deleted(self):
        (self.repo / "README.md").write_text("Same harmless bytes")
        (self.repo / ".env").write_text("Same harmless bytes")
        self.commit()
        (self.repo / ".env").unlink()
        self.commit("Remove private file")
        self.assertTrue(any("private/generated" in row[2] for row in scan(self.repo)["problems"]))

    def test_commit_messages_are_audited(self):
        (self.repo / "README.md").write_text("Synthetic fixture")
        self.commit("gsk_"+"B"*32)
        report = scan(self.repo)
        self.assertTrue(any(row[1] == "commit message" for row in report["problems"]))

    def test_clean_history_passes_and_ref_cannot_be_an_option(self):
        (self.repo / "README.md").write_text("Synthetic fixture")
        self.commit()
        self.assertEqual(scan(self.repo)["problems"], [])
        with self.assertRaises(subprocess.CalledProcessError):
            scan(self.repo, "--all")

    def test_legacy_exception_cannot_allow_new_stores_or_new_commits(self):
        self.assertFalse(historical_demo(self.repo, "a"*40, "data/users.json", b"b"*40))
        self.assertFalse(historical_demo(self.repo, "a"*40, ".runtime/users.json", LEGACY_DEMO_BLOB.encode()))
        with patch("subprocess.run") as run:
            run.return_value.returncode = 1
            self.assertFalse(historical_demo(self.repo, "a"*40, "data/users.json", LEGACY_DEMO_BLOB.encode()))

    def test_pdf_alias_is_decoded_even_if_the_blob_was_seen_as_text(self):
        body = b"%PDF synthetic compressed fixture"
        (self.repo / "a.txt").write_bytes(body)
        (self.repo / "z.pdf").write_bytes(body)
        self.commit()
        fake_reader = SimpleNamespace(PdfReader=lambda *args: SimpleNamespace(
            pages=[SimpleNamespace(extract_text=lambda: "gsk_"+"C"*32)]
        ))
        with patch.dict("sys.modules", {"pypdf": fake_reader}):
            self.assertTrue(scan(self.repo)["problems"])


if __name__ == "__main__":
    unittest.main()
