# Cleaning sales email pairs

The goal is to preserve how one seller replies to customers at one company. A clean example should keep the seller’s wording, the facts available when they replied, and the connection between the two. The process produces a candidate file, a short review queue, and a set of decisions that can be applied again.

## What’s in this folder

| File | Purpose |
| --- | --- |
| [clean_dataset.py](clean_dataset.py) | Validates the input, previews cleaning, writes the candidate and reports, and checks repeatability. |
| [cleaning_rules.example.json](cleaning_rules.example.json) | Template for the private rules, including the expected prompt, retained names, protected terms, confidential terms, and approved text corrections. |
| [apply_review.py](apply_review.py) | Uses pandas to read the reviewer’s decisions and apply approved reply edits or exclusions in a batch. |
| [Apply review decisions.command](Apply%20review%20decisions.command) | Mac shortcut for running the review script. |
| [.gitignore](.gitignore) | Keeps the default local rules file, JSONL data, and the default review folder out of Git. |

## The original workflow

1. **Start with paired emails and preserve the original.** When starting from an inbox export, pair the incoming message with the seller’s actual reply using thread and sender information. Include only context available before the reply. The cleaner takes a private JSONL file with one pair per line. Record its checksum and write all outputs separately.

2. **Agree on the rules before changing text.** Copy the template to `cleaning_rules.json`. Set `system_prompt` to the exact original prompt. Identify the seller’s name to retain, public company and product terms to protect, known spelling fixes, and exact boilerplate that can be removed. The company supplies its own confidential terms privately. An unfamiliar feature name alone is insufficient evidence of confidentiality.

3. **Validate every line with Python.** Parse the outer JSON and the JSON string inside the user message. Check that the system, user, and assistant messages appear in that order. Verify the exact prompt, required fields, field types, and nonempty reply. The user context includes the recipient, incoming email, conversation summary, business facts, and campaign context. Hold malformed records or prompt mismatches and retain their original line numbers.

4. **Remove only recognizable email noise.** Use Beautiful Soup for simple HTML email bodies and Python regular expressions for approved wrappers, signature lines, boilerplate, and spelling fixes. Remove a trailing quoted email only when it matches the incoming email and a reply remains. Preserve greetings, paragraph breaks, contractions, and natural sign-offs. Flag unfamiliar signatures, complex HTML, apparent auto-replies, and possible off-voice phrases for review.

5. **Protect people and confidential information.** Start with the structured recipient name. Use local Presidio Analyzer with a local spaCy model to suggest other personal information, plus custom recognizers for company-declared terms. Use Presidio Anonymizer or the configured local replacement rules for confirmed name spans. Give each person a distinct fictional name within the record and reuse it in the recipient field, summary, incoming email, and reply. The same alias can appear in independent records. Protect public product and feature names, and flag ambiguous matches. Hold records with identified credentials, sensitive identifiers, or declared confidential terms for private review.

6. **Flag claims that need judgment.** Compare the greeting with the recipient and the reply with the supplied context. Check names introduced only in the reply, digits, number words, units, and relative dates. Use pandas to identify length outliers and report affected records. Flag incomplete endings and exact duplicates. A matching number can still refer to the wrong thing, and a new number can be a valid calculation or a suggested test. Neither case justifies an automatic factual rewrite.

7. **Dry-run, then inspect the candidate.** Run all rules in memory first and save the input, rules, and expected output fingerprints. Apply the same rules to the same input. Inspect the readable queue and a sample of unflagged records. Each queue entry should give the source line, the reason, and enough masked context to decide. Keep raw sensitive values in the private source.

8. **Make decisions, apply them, and verify.** A human reviewer chooses `KEEP`, `EDIT`, or `EXCLUDE`. A blank stays pending. For an edit, supply the exact passage in the reply and its replacement. The script checks that the passage has a unique match before applying it. Validate every resulting line, preserve the system prompt and user schema, and replay the decisions against the same candidate. Signing off the reviewed file for training is a separate decision.

### A review example

A customer asks how to test a new booking page. “Try one test booking” is a suggested action and can be kept. “Your three bookings are confirmed for Friday” asserts a quantity, a date, and a confirmation. A reviewer checks the incoming message, summary, and business facts for those details. If they are absent, the reviewer can replace that sentence with a supported answer or exclude the example. The number check only brings the passage to their attention.

## Run the workflow locally

From this folder, copy the template once and fill in the private rules. Use a Python environment with pandas. For the Presidio stage, install `presidio-analyzer`, `presidio-anonymizer`, spaCy, and a local English model listed in the rules. Install `beautifulsoup4` for HTML handling. Replace `/path/to/pairs.jsonl` with the private input path.

```sh
cp -n cleaning_rules.example.json cleaning_rules.json
# Edit cleaning_rules.json before running the commands below.
python3 clean_dataset.py dry-run /path/to/pairs.jsonl --out review
python3 clean_dataset.py apply /path/to/pairs.jsonl --out review
python3 clean_dataset.py verify review/cleaned_candidate.jsonl --out review
python3 apply_review.py --folder review
```

Open `review/cleaning_summary.md` for counts and tool status, `review/clean_sample.md` for sample replies, and `review/review_decisions.csv` to enter decisions. Save the CSV and run the last command again. Approved content changes produce a separate `candidate_after_review_*.jsonl`. Reapplying the same decisions reproduces that file. The original export, private rules, and review sheets stay local.
