# Fall progress demonstration

Meeting: December 10, 2026, 3 PM America/New_York. Allow about 6-8 minutes.

## Start before the meeting

For the updated UI, open the isolated local preview at
`http://localhost:8505`. It uses the current code and separate synthetic
runtime data. Check it before the meeting; this host process does not restart
automatically after a reboot. Do not run reset/index commands against its
runtime store immediately before presenting.

The free local Docker engine must be running. The existing demonstration
containers are bound to loopback only:

```bash
docker start secure-rag-live
docker start secure-rag-fall-test
```

Open `http://localhost:8502` for the live Groq demonstration. Its key was injected
at runtime, not copied into the image. The offline fallback at
`http://localhost:8503` works without a key in extractive mode. These are local
Docker demonstrations, not Azure deployments. Both retain the earlier reviewed image
but have separate disposable user stores, uploads and logs. Do not display
`.env`, Docker environment inspection or the private backup during screen sharing.

## Talk track and sequence

1. **Start with the comparison.** "In Spring I built the RAG prototype with
   role-based retrieval. This semester I focused on security, reliable document
   indexing, PDF citations, evaluation, monitoring and container preparation."
   Show `FALL_2026_PROGRESS.md`, the 17 -> 36 document change and 12 -> 52
   evaluation cases. Cite only test counts actually recorded there.

2. **Show a direct answer and page citation.** Sign in as
   `maya.marketing@northstar.local` / `Demo-marketing-2026!`.
   Ask `What is the employee learning allowance?`. It should answer USD 600 per
   year with Employee Handbook, page 2. Open the source preview/download and
   confirm the second PDF page. Point out the explicit answer-mode label.
   In the updated UI, show the pinned composer, compact feedback and New Chat.
   Open Documents and search for `campaign`: Maya sees only authorized files.
   Employees have no Monitoring or Admin view.

3. **Show the access boundary.** Still as Maya, ask
   `Who approves finance emergency vendor payments?`. The assistant abstains
   without revealing finance document contents. Sign in as
   `priya.finance@northstar.local` / `Demo-finance-2026!` and ask
   `Who approves emergency vendor payments?`. It answers two finance managers
   and cites Vendor Payment Guide, page 2. Explain that filtering precedes the LLM.

4. **Show admin controls.** Sign in as
   `arjun.admin@northstar.local` / `Demo-admin-2026!`. In Admin, upload a small
   UTF-8 text document under marketing/confidential. Repeat the upload to show
   duplicate detection. Use a different filename with identical bytes to show
   that duplicates are detected by content. Use different content with the
   original name to demonstrate overwrite protection.

5. **Show safe password reset.** Create a disposable synthetic employee first.
   Reset that account with the dedicated form and the admin's current password.
   Show that role/departments/name did not change. Do not reset the demo admin
   just before the meeting. New passwords must be 12-128 characters.

6. **Show monitoring and feedback.** Mark an answer with the thumbs-up control,
   reopen Monitoring,
   show daily requests/tokens/active users/feedback and an admin CSV export.
   Explain that token prices produce estimates, not charges. Extractive answers
   consume zero API tokens. Historical records of unknown generation mode are
   labeled legacy rather than presented as verified live requests.

7. **Close with evidence and limitations.** Show the deterministic JSON report,
   82-test output and healthy container. Show the separate completed Ragas
   report: average correctness 0.903055, but payroll scores 0.698319 against a
   0.700 per-case threshold, so the overall gate remains failed. Its answer
   matches the policy on manual review. The exact saved answer scored 0.948319
   in one bounded diagnostic, with statement classifications retained. This
   demonstrates judge variability, not a replacement acceptance pass. Explain
   why calibration matters and why a high mean is not enough. Do not describe
   the official judge gate as fully green.
   Azure was prepared, not deployed: no Azure account or protected
   student subscription exists. State the $0 out-of-pocket constraint honestly.

## Useful commands

```bash
source .venv/bin/activate
pytest tests -q
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python evals/run_regression.py
ANSWER_MODE=extractive python evals/run_chatbot_checks.py
docker inspect --format '{{.State.Health.Status}}' secure-rag-fall-test
```

Do not consume fresh API quota during the demonstration. Show the saved reports
and [acceptance screenshots](ACCEPTANCE_2026_12_09.md). A later optional judge
rerun is `RAGAS_EVAL_LIMIT=1 python evals/run_ragas.py`; keep its output separate
from the recorded official results rather than overwriting evidence.

## Answers to likely questions

- **Why local fallback?** It makes the project demonstrable under a $0 budget
  and API outages. It extracts document sentences; it is not a substitute for
  measuring live LLM quality.
- **Why are 52 passes not proof of general accuracy?** These are finite,
  synthetic regression checks. The real judge and human review address
  additional quality questions; both need representative data.
- **Why no Azure URL?** An active Azure for Students account and spending
  protection have not been verified. Local Docker and an AMD64 preparation
  image demonstrate deployment work without billing risk.
- **What can still fail?** Scanned PDFs need OCR; keyword guardrails can miss
  adversarial phrasing; fallback can miss paraphrases; local files/CSV logs are
  suitable for a small demo, not concurrent enterprise use; cloud replicas
  would lose unpersisted uploads, user changes, vector index and logs.
