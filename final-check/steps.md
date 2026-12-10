# Final check in four steps

This page covers the original experiment. The [new synthetic run](../synthetic-replay/steps.md) has its own outputs and review sample.

| Step | Tool | What it does |
| --- | --- | --- |
| 1 · Verify each exchange | Python JSON and SHA-256 | Check the original system prompt, roles, nonempty fields, and saved input schema. Match every line to the deduplicated candidate and its assigned campaign split. An optional reference folder enables a byte-for-byte check of the three files. |
| 2 · Flag wording for a reader | Python regular expressions and saved rules | Compare reply numbers, units, and relative time expressions with the incoming email and supplied context. Flag replies outside the saved length range or matching configured privacy or wording patterns. |
| 3 · Check language and duplicates | Apple Natural Language and Python | Detect the dominant language locally in both messages. Recompute exact duplicate keys and check that the two records in each previously flagged comparison belong to the same split. |
| 4 · Draw the human sample | Python seeded random sampling | Draw 5% per split, rounding up, without replacement. The saved sample has 30 training, 4 validation, and 4 test exchanges. The reviewer confirmed all 38 were good to go. The [scorecard](human-review.csv) records each overall outcome. |

For example, if an input mentions only *five seats* and the reply mentions *ten seats*, the script highlights *ten seats* so a reviewer can check whether it is a claim, suggestion, or calculation.

### Running the full checker

The [Python checker](check_dataset.py) uses the earlier [cleaning](../data-cleaning/clean_dataset.py), [deduplication](../data-deduplication/deduplicate.py), and [split](../data-splitting/split_dataset.py) code. Use Python 3.12 with the [tested dependencies](../data-deduplication/requirements.txt), plus macOS with Xcode Command Line Tools for the [language check](detect_language.m).

Run this from the repository root with the original private artifacts. The cleaning folder must contain `cleaning_rules.json`, `review/dry_run.json`, and `review/review_decisions.csv`. The deduplication results folder must contain `summary.json`, `deduplicated_candidate.jsonl`, `exact_removals.csv`, and `pairs_to_review.csv`.

```sh
python3 final-check/check_dataset.py \
  --splits ~/Downloads/email-training-split \
  --clean-dir /path/to/private/cleaning \
  --dedup-dir /path/to/private/deduplication/results \
  --out final-check/private
```

The output folder must be new. Add `--compare /path/to/reference/splits` to verify a second set of copies. The run writes a local findings report and three private review pages with both random-sample and flagged-record views.

[Read the findings and human review sign-off](README.md)
