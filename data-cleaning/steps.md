# Email cleaning in five steps

Start with a private JSONL file containing one incoming email and its actual reply per line. Copy the [rules template](cleaning_rules.example.json) to `cleaning_rules.json`. Set the exact system prompt, names to retain, and any confidential terms.

```mermaid
flowchart LR
    A["Validate<br/>Python json"] --> B["Clean text<br/>Beautiful Soup + regex"]
    B --> C["Protect names<br/>Presidio + spaCy"]
    C --> D["Review flags<br/>pandas + human"]
    D --> E["Verify<br/>Python json"]
```

| Step | Tool | What it does |
| --- | --- | --- |
| **1 · Validate** | **Python** (`json`) | Read each pair. Check the exact system prompt, message order, required fields, and reply. Hold malformed rows. |
| **2 · Clean text** | **Beautiful Soup** (`bs4`) and **regex** (Python `re`) | Beautiful Soup converts simple HTML to text. Regex finds approved wrappers, signature lines, and spelling fixes. Remove quoted text only when it duplicates the incoming email. Preserve the seller’s wording. |
| **3 · Protect names and secrets** | **Microsoft Presidio** and local **spaCy** | Presidio Analyzer suggests names and sensitive data. Custom recognizers match company-declared terms. Python assigns one fictional name per confirmed person within a record, and Presidio Anonymizer applies it. Keep public product names. Hold sensitive records privately. |
| **4 · Review flags** | **Regex**, **pandas**, and a **human reviewer** | Regex finds numbers and dates to compare with the input. Python checks names and duplicates. pandas flags unusual lengths and builds the review CSV. A person checks the context and chooses `KEEP`, `EDIT`, or `EXCLUDE`. Blank means pending. |
| **5 · Verify** | **Python** (`json`, `hashlib`) | Validate every output line and compare file hashes. Replaying the same decisions should reproduce the reviewed file. Sign off before training. |

## One email pair, step by step

**Fictional recipient** · Nora  
**Incoming email** · `<p>Could I try a demo?</p>`  
**Original reply**

```text
Hi Nora, your three demo slots are confirmed.

> Could I try a demo?
```

| Step | What happens to this pair |
| --- | --- |
| 1 · Python `json` | The record has the expected system prompt and message order. Both emails pass through as written. |
| 2 · Beautiful Soup + regex (`re`) | Beautiful Soup turns the incoming email into `Could I try a demo?` Regex removes the quoted line from the reply because it matches the entire incoming email. |
| 3 · Presidio + spaCy + Python | Presidio Analyzer uses local spaCy to look for names. The recipient field confirms `Nora`. Python assigns `Sloan`, and Presidio Anonymizer uses it in both the recipient field and `Hi Sloan`. |
| 4 · Regex + pandas + reviewer | Regex flags `three`. pandas puts the flag and email excerpts in the review CSV. The customer only asked for a demo, so the reviewer marks `EDIT` and supplies a scheduling question. |
| 5 · Python `json` + `hashlib` | Python applies the approved edit, validates the record, and checks that replaying the edit produces the same file hash. |

**Reviewed reply** · “Hi Sloan, what day works for your demo?”

<details>
<summary><strong>Run it locally</strong></summary>

Fill in the private rules file. Run a dry-run before applying changes to a separate copy.

```sh
python3 clean_dataset.py dry-run /path/to/pairs.jsonl --out review
python3 clean_dataset.py apply /path/to/pairs.jsonl --out review
python3 clean_dataset.py verify review/cleaned_candidate.jsonl --out review
python3 apply_review.py --folder review
```

Read `review/clean_sample.md` for examples. Save your decisions in `review/review_decisions.csv` and rerun the last command. The review script uses pandas to read the sheet and Python to apply the exact approved edits.

</details>
