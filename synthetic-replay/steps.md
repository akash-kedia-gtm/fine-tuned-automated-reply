# From 1,500 synthetic email pairs to 740

This run rebuilds the article’s numerical scenario with invented correspondence. A seeded generator combines 36 authored campaign briefs, audience-specific situations, operating constraints and approved paraphrases. It creates 1,130 distinct business cases, then adds 370 duplicate versions and controlled cleaning defects. The resulting 1,500 records represent 3,000 synthetic messages. All people and organisations in the generated records are fictional.

The generator writes the context directly from the scenario before formatting the target reply. It does not read Gmail, call Gemini or import earlier private records. For consistency, each row uses the system prompt from the article’s JSON diagram beginning “Draft email replies as Akash using the provided context.” The extra word “professional” in the article’s prose is absent from the stored prompt.

## 1. Clean all 1,500 pairs

| Tool | What actually ran | Result |
| --- | --- | --- |
| Python JSON | Parse each physical line. Repair only a trailing comma at the outer closing brace, then validate the exact prompt, role order and nested fields. Other parsing errors stop the run. | 656 rows repaired, all 1,500 accepted |
| Beautiful Soup | Unwrap the simple HTML paragraph around the incoming message. | 48 fields converted |
| Python regex | Strip an approved mobile signature or a quote that repeats the entire incoming email. | 149 signatures and 143 quotes removed |
| Microsoft Presidio and local spaCy | Run the analyzer with the local English model and a custom recognizer for the fixture’s declared full names. The anonymizer applies the same fictional alias to recognized mentions. Pre-existing fictional given names and Akash remain as written. | 314 rows, 568 name mentions replaced |
| pandas | Write the timing flags to CSV, reload the decisions, then apply exact edits to the assistant replies. The fixture policy keeps scheduling questions and removes unapproved timing promises. | 230 flagged, 115 kept as written, 115 edited |

Every pair moved forward. Some rows had multiple defects. The raw export uses a .txt extension because 656 lines are intentionally invalid JSON. The three messages and typed business context in each cleaned row are validated. The name recognizer covers the declared synthetic roster. A production mail export would need its own privacy rules and review.

[Raw synthetic export](data/input/raw-export.txt) · [Cleaned JSONL](data/cleaned.jsonl) · [Cleaning ledger](data/reports/cleaning-ledger.csv) · [Review decisions](data/reports/cleaning-review.csv)

## 2. Check exact, fuzzy and meaning matches

| Pass | Pairs in | Removed | Pairs left |
| --- | ---: | ---: | ---: |
| Exact · pandas | 1,500 | 132 | 1,368 |
| Fuzzy · RapidFuzz | 1,368 | 158 | 1,210 |
| Meaning · SemHash | 1,210 | 80 | 1,130 |

Exact matching uses the incoming email, reply and structured context after safe normalization. The two similarity tools score each of the 935,028 possible pairings after exact deduplication. RapidFuzz compares the wording of each side at 85/100. SemHash compares local multilingual embeddings at 0.45 cosine similarity. Both sides must pass, and fuzzy decisions take precedence over meaning decisions.

For this controlled replay, the earlier exchange survives when the scores qualify and the recipient, business context and numerical details agree. The script records the decision and both scores. It subsequently checks every removal against the generator’s answer key. This is automated adjudication on constructed duplicates. Similarity alone is insufficient evidence for deleting real conversations, particularly when a date, approval or requested action changes.

[Matching code](match.py) · [Side-by-side decisions](data/reports/similarity-decisions.csv) · [Deduplicated JSONL](data/deduplicated.jsonl)

## 3. Balance, split and check

| Audience | Available | Set aside | Kept |
| --- | ---: | ---: | ---: |
| Prospects | 540 | 178 | 362 |
| Existing customers | 512 | 212 | 300 |
| Internal teammates | 78 | 0 | 78 |
| **Total** | **1,130** | **390** | **740** |

The sampler uses explicit quotas inside each split, allocating examples across campaigns in a repeatable order. The public campaign plan assigns 27 campaigns to training, three to validation and six to test. Dialogue families are also held together. The script checks every saved line and reconstructs the complete balanced dataset from the three split files.

Each of the 592 training, 74 validation and 74 test pairs passed the structural checks. No exact exchange is repeated. The cross-split report includes every comparison reaching either cutoff, with both emails for inspection. A separate deterministic sample of 30 training, four validation and four test examples awaits human review. The new CSV records decisions as pending. The earlier experiment’s sign-off applies only to its own examples.

[Audience decisions](data/reports/audience-selection.csv) · [Balanced JSONL](data/balanced.jsonl) · [Split files](data/splits) · [Human review](data/reports/human-review.csv) · [Cross-split review](data/reports/cross-split-review.csv)

## Verify or reproduce

From the repository root, verify the published files and reconstruct each stage from its ledger using standard Python.

```sh
python3 synthetic-replay/verify.py
```

To regenerate everything, use Python 3.12 and a fresh virtual environment. Initial setup downloads the Python packages, the spaCy English model, and a pinned public embedding model. The replay runs locally after setup and checks the embedding files against their committed SHA-256 digests.

```sh
python3.12 -m venv synthetic-replay/.venv
. synthetic-replay/.venv/bin/activate
python -m pip install -r synthetic-replay/requirements.txt
hf download minishlab/blink-multilingual-64M-int8 \
  --revision 6221f95907a4522e78e9e7663ec65bf86edcffa7 \
  config.json tokenizer.json model.safetensors \
  --local-dir synthetic-replay/.model
python synthetic-replay/run.py --model synthetic-replay/.model --output /tmp/email-replay-new
python synthetic-replay/verify.py /tmp/email-replay-new
diff synthetic-replay/data/sha256.json /tmp/email-replay-new/sha256.json
```

Use a new output directory for each run. A fresh installation reproduced every published data and report file byte for byte. A second cleaning pass made zero changes to the 1,500 cleaned rows. The 1,500-to-740 progression measures how the pipeline handled the intentionally inserted defects and duplicates in this synthetic export.
