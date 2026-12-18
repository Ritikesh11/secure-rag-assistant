# Free Cloud Checks And Verified Publication

The `Cloud review and verified branch` GitHub Actions workflow runs on standard
GitHub-hosted Ubuntu runners. It does not use your Mac, Codex, an LLM API, Azure,
larger runners, uploaded artifacts or saved caches. It is restricted to this
public repository; private repositories and forks fail closed.

## Schedule And Scope

The schedule is 6 PM America/New_York, Monday-Friday. The configured 14-weekday
window is December 18, 2026 through January 6, 2027 inclusive. Weekdays include
holidays, matching the earlier Monday-Friday schedule. GitHub scheduling is
best-effort and can be delayed or dropped under load; it is not a precise alarm.
On the first scheduled run after the window, only a small control job runs and
the workflow disables itself. There are no further scheduled checks after that.

Control-file pushes to main also trigger a checked publication; manual **Run
workflow** defaults to a dry run. A manual run with **publish** enabled can update
the verified branch after all checks. These extra verification runs do not add
days to the fixed schedule window.

Only the explicitly reviewed SHA in `.github/release-plan.json` may be checked
and published. It must be the current head of `codex/hybrid-api-history` on GitHub.
New source commits need another review and an explicit approval-file update.
Work still present only on your laptop cannot be accessed or uploaded by Actions.

The existing feature branch has been published to make the reviewed work available
to cloud runners. This is an upload of actual commits, not evidence that those
features were written on later schedule dates. The application features are not
automatically merged into main by this workflow.
The verified portfolio release is also included in main through an explicit
manual merge. That does not advance or replace the pinned candidate approval;
future candidate changes still need their own review and approval-file update.

## What Happens

1. Check public visibility, the weekday/date window, and the exact reviewed SHA.
2. Check out trusted control scripts and the candidate in separate directories.
3. With a read-only token, audit tracked files and all reachable commit/tree
   content, including deleted files, commit messages and extracted PDF text.
4. Run the candidate's automated tests, Ruff checks, offline answer/retrieval
   evaluations, and a 20-request/two-worker ASGI concurrency check.
5. In a separate write-scoped job, reread the current approval and source head.
   If still valid, create or fast-forward `codex/verified-portfolio` to that same
   tested SHA. Refuse force updates, rewinds and divergent history.
6. If the verified branch already has that SHA, do not write anything.

No new commits, generated features, dated placeholder files, author substitutions
or backdated commits are created. No push to main or application deployment occurs.
Publication moves a Git reference to an existing commit and preserves its dates
and authorship. All checks run before that update because pushes made with the
workflow token do not normally trigger another push-based CI run.

## Security And Cost

The workflow uses the built-in short-lived `GITHUB_TOKEN`; no personal token,
Groq key or Codex API key needs to be added. Checkout credentials are not persisted.
Test jobs have contents-read permission only. The publisher has contents-write
permission but runs only trusted main-branch code and never executes candidate code.
The final self-disable job has actions-write permission solely for its fixed
workflow endpoint after the window expires. Manual dispatch on other branches is
blocked. Source approval changes during tests cause a refusal, not silent promotion.

Standard public-repository GitHub-hosted runners are currently free. Larger
runners are not free just because a repository is public. Artifact/cache storage
has separate billing rules, so this workflow does not upload artifacts or save
caches. Logs and step summaries hold the verification result. If visibility changes
to private, the workflow must not run its jobs; do not bypass that guard without
reviewing billing. Source package/model downloads still depend on availability.

These jobs perform deterministic checks, not an AI code review or a new genuine
Ragas LLM-judge evaluation. Historical judge results are not replaced by CI.

The history audit found the original tracked `data/users.json` in the May baseline.
Its seven `northstar.local` records exactly match that revision's hardcoded demo
defaults, including deliberately public demo hints. A narrow exception permits
only blob `e97f870b2a3f8a3d0207b98ae16f38ffe44c508c` in commits at or before
`edd5c6f87a8df7df9dd52a31b0a9b7d2964eb744`. Every later user-store path or changed
blob still fails, and current tracked-file checks always ban that path. Secret
patterns are still checked in the exempted content. This does not exempt the
private SQLite users, runtime JSONs, passwords or CSV logs.

## Manage And Review

- Open repository **Actions > Cloud review and verified branch** for runs.
- Open a run's **Summary** and job logs for the pinned SHA and actual results.
- Review the verified branch and merge the application into main manually when ready.
- To approve new work, review it, push it to the source branch, then update
  `approved_commit` to its full SHA in the main-branch approval file. This is a
  genuine approval change, not an automatic generated commit.
- After expiration, explicitly re-enable the workflow and approve a new bounded
  date window if more checks are wanted. The old local Codex schedule is paused
  only after an actual cloud run and verified publication succeed.

Local guard tests use only Python's standard library:

```bash
python -m unittest discover -s tests -p test_cloud_release.py
```

References: [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions),
[schedule behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule),
[workflow-token event behavior](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow#triggering-a-workflow-from-a-workflow).
