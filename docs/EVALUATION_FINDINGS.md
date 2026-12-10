# Payroll evaluation investigation

The official four-case result remains **failed**. Payroll answer correctness is
0.6983190466 against the unchanged 0.700 threshold in `evals/results/ragas.json`.
No score was rounded up, replaced, or rerun until it passed.

## What was investigated

`evals/diagnose_payroll.py` evaluates the previously recorded answer, not a newly
generated answer. It uses Ragas 0.4.3's AnswerCorrectness implementation, Groq's
GPT-OSS 20B judge, and the same local embeddings. A small subclass records the
generated statements and TP/FP/FN classifications without changing the formula.
The default weights remain 0.75 factuality F1 and 0.25 semantic similarity.

Exactly one diagnostic was performed for each of two variants:

| Input | Diagnostic correctness | Factuality F1 | Similarity |
| --- | --- | --- | --- |
| Identical recorded answer, including citation | 0.948319 | 1.000000 | 0.793276 |
| Same factual wording, display citation removed | 0.951123 | 1.000000 | 0.804491 |

Both variants were classified as one true-positive statement, with no false
positives or false negatives. The judge explicitly recognized that five
business days from the pay date matches the source-backed reference.

The identical input scoring differently demonstrates run-to-run judge
variability. Citation removal changed this diagnostic by only about 0.002804;
it does not explain the larger original disagreement. The original run did not
save statement-level classifications, so its exact initial misclassification
cannot be reconstructed. These diagnostics do not establish a new acceptance
pass or measure general chatbot accuracy.

## Evidence and next steps

- `evals/results/payroll-diagnostic.json` contains the actual statements,
  structured classification explanations, component scores and original-report hash.
- A regression test confirms that the diagnostic preserves Ragas's formula.
- The official report, its initial-reference predecessor, and thresholds remain intact.
- Before relying on this as a release gate, use independently reviewed answers,
  a larger held-out set, predeclared repeatability checks and, when feasible,
  an independent judge. Do not select only successful reruns.

The UI now displays known source citations separately from answer prose. This
is a presentation improvement, not an undisclosed change to the official scorer.
Unknown citations and policy conditions are preserved rather than silently hidden.

See [Ragas answer correctness](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/answer_correctness/).
