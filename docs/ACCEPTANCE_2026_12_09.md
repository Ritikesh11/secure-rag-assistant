# Acceptance and UI verification

The working Docker demos were retained. Browser acceptance used an isolated
Streamlit preview on `127.0.0.1:8505`, with its own users, Chroma index, uploads
and CSV logs under ignored `.local/ui-preview/`. Only synthetic data was used.
The pre-edit Git history and uncommitted patch were backed up privately.

## Recorded checks

| Workflow | Result | Verification |
| --- | --- | --- |
| Marketing answer | Passed | Live Groq answer: USD 600 per year; Employee Handbook page 2 displayed |
| PDF download | Passed | Browser download SHA-256 matches the original fixture |
| Unauthorized finance request | Passed | Maya receives a neutral abstention; audit source count is zero |
| Authorized finance request | Passed | Priya receives two-finance-manager approval rule with Vendor Payment Guide page 2 |
| Account switching | Passed | Prior chat cleared; finance and marketing retain only Chat/Documents views |
| Executive boundary | Passed | Nisha can view Monitoring, but has no Admin tab or log-export buttons |
| Document library | Passed | Maya sees 13 authorized documents; title/filename search for campaign returns two matches |
| Feedback | Passed | One browser Helpful action produces one CSV row and disables duplicate feedback |
| New Chat | Passed | Returns from Documents to empty Chat; keeps login and prior logs |
| Valid upload | Passed | One new marketing fixture produces one indexed chunk in the isolated preview |
| Duplicate content | Passed | Same bytes under another filename rejected; no extra indexed document |
| Filename collision | Passed | Different bytes with the existing filename rejected; saved bytes unchanged |
| Upload limits | Passed | Streamlit widget metadata test confirms the 10 MB advertised limit, consistent with the backend validator |
| Monitoring | Passed | Daily charts render; observed 3 audit events, 2 live requests, 690 tokens, 2 active users, 1 feedback item |
| CSV exports | Passed | Browser audit/usage/feedback exports match 3/2/1 source rows respectively |
| Reset form | Passed | Owner completed manual submission on disposable account; profile preserved, auth version advanced, old password rejected; positive/negative form tests also pass |
| Phone layout | Passed | 390 x 844 viewport; content width 390; composer bounds identical before/after another answer |
| Desktop layout | Passed | 1280 x 720; sidebar, tabs, sources and composer render without overlap |
| Local automated suite | Passed | 82 tests; latest recorded run 7.66 seconds |
| Deterministic evaluation | Passed | 52/52 cases; unchanged answer/retrieval behavior |
| Original behavior suite | Passed | 15/15 offline behavior checks |
| Final ARM64 image | Passed | Rebuilt UI image; health, 38 chunks, PDF pages, access control and upload smoke checks |
| Final AMD64 image | Passed | Same smoke checks completed with exit 0 under local emulation |

The upload test adds one fixture only to the preview, making that disposable
index 39 chunks. The bundled corpus remains 36 files / 38 chunks. Original
runtime stores and working containers were not replaced.

Container evidence is in `evals/results/container-acceptance-arm64.json` and
`evals/results/container-acceptance-amd64.json`. An initial emulated test was
interrupted by the runner; that incomplete output was not counted as a pass.
The final tests above completed before the disposable containers were stopped.

## Evidence

- [Chat desktop](images/chat-desktop.jpg), [phone chat](images/chat-mobile.jpg)
- [Authorized document search](images/documents.jpg)
- [Finance citation](images/finance-citation.jpg), [monitoring](images/monitoring.jpg)
- [Published pull request](https://github.com/Ritikesh11/secure-rag-assistant/pull/1)
- [First passing remote UI CI run](https://github.com/Ritikesh11/secure-rag-assistant/actions/runs/48472338253), commit `b812db8`

Check the PR's current Checks tab for later evidence-commit runs. CI verifies
deterministic behavior without API secrets; it does not claim that the separate
live Ragas quality gate passed. See [the evaluation findings](EVALUATION_FINDINGS.md).

## Remaining acceptance items

- The official Ragas payroll gate remains failed despite a source-correct answer
  and diagnostic evidence of judge variability. No production-quality certification
  is claimed; independent calibration is future work.
- Azure deployment is outside this acceptance run. No cloud resource or paid
  subscription was created, and no original university report was published.
