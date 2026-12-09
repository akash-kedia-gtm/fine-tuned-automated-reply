# Email cleaning in five steps

Keep the seller’s voice, the exact system prompt, and the original file. Work on a separate copy.

```mermaid
flowchart LR
    A[Prepare] --> B[Dry-run]
    B --> C[Clean]
    C --> D[Human review]
    D --> E[Verify]
```

| Step | What to do |
| --- | --- |
| **1 · Prepare** | Put one incoming email and its actual reply on each JSONL line. Copy the [rules template](cleaning_rules.example.json) to `cleaning_rules.json`. Set the original prompt, names to keep, and company-confidential terms. |
| **2 · Dry-run** | Preview the changes. Check that each line has the expected system, user, and assistant messages. Set malformed records aside for review. |
| **3 · Clean** | Strip simple HTML and approved boilerplate. Remove a quoted email only if it repeats the incoming message. Give each confirmed person one fictional name throughout the pair. Keep public product names and hold sensitive records privately. |
| **4 · Review** | Read the flagged passage alongside its email context. Check unexpected names, numbers, dates, duplicates, and unusually long or short replies. Choose `KEEP`, `EDIT`, or `EXCLUDE`. Leave undecided rows blank. |
| **5 · Verify** | Validate every output line and check that replaying the saved decisions produces the same file. Sign off the reviewed copy before training. |

**Example.** “Try one test booking” is a suggestion. “Three bookings are confirmed for Friday” needs support from the email or business facts.

<details>
<summary><strong>Run it locally</strong></summary>

From this folder, use Python with pandas. The design uses Beautiful Soup for HTML and local Presidio with a spaCy model for privacy checks. Fill in your private rules file before running these commands.

```sh
python3 clean_dataset.py dry-run /path/to/pairs.jsonl --out review
python3 clean_dataset.py apply /path/to/pairs.jsonl --out review
python3 clean_dataset.py verify review/cleaned_candidate.jsonl --out review
python3 apply_review.py --folder review
```

Open `review/clean_sample.md` for examples. Enter decisions in `review/review_decisions.csv`, save it, and rerun the last command to apply them.

</details>
