# Cloud checks and v1.0.0 release

The first eligible GitHub release run is **Monday, December 21, 2026 at
6 PM Eastern**. The scheduled event starts validation; actual publication is
later. A failed or missed run leaves subsequent weekdays available through
January 6, 2027. No laptop session is involved.

The [pinned release candidate](https://github.com/Ritikesh11/secure-rag-assistant/tree/37947f5d5c29041bc13d3daebd937dfe752b488b)
is not a moving branch approval. After successful validation and verified-branch
promotion, the release step independently checks the live plan, candidate,
verified branch, matching successful push CI, allowed event and date. It creates
only the lightweight tag `v1.0.0` and the corresponding public GitHub Release.
It refuses a conflicting tag. If creation is interrupted after tagging, a later
run can resume at the release request. A published version is a no-op.
The release does not update the application on `main`, deploy a server or upload
private files. The tag and branch refer to the same reviewed source tree.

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

Control-file pushes to main and manual **Run workflow** default to dry runs.
A manual run with **publish** enabled can update only the verified branch
after all checks; only a scheduled event can create the release. These extra verification runs do not add
days to the fixed schedule window.

Only the explicitly reviewed SHA in `.github/release-plan.json` may be checked
and published. It must be the current head of `codex/portfolio-release` on GitHub.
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
4. Run automated tests, Ruff, offline answer/retrieval, dialogue, semantic
   routing, frozen quality gates and a 20-request/two-worker ASGI concurrency check.
5. In a separate write-scoped job, reread the current approval and source head.
   If still valid, create or fast-forward `codex/verified-portfolio` to that same
   tested SHA. Refuse force updates, rewinds and divergent history.
6. If the verified branch already has that SHA, skip the branch write. The
   scheduled release check still verifies the tag and publication separately.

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
- Future versions require reviewing the release tag, SHA, date, tests and
  approval file together. Never repoint an existing version to new work.
- After expiration, explicitly re-enable the workflow and approve a new bounded
  date window if more checks are wanted. The old local Codex schedule is paused
  only after an actual cloud run and verified publication succeed.

Local guard tests use only Python's standard library:

```bash
python -m unittest discover -s tests -p test_cloud_release.py
```

References: [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions),
[release API](https://docs.github.com/en/rest/releases/releases#create-a-release),
[schedule behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule),
[workflow-token event behavior](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow#triggering-a-workflow-from-a-workflow).
