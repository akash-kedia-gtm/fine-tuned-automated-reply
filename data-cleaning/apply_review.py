"""Apply explicit decisions from the local review sheet to the verified candidate.

Run without arguments to prepare the sheet (first run) or apply saved decisions.
Blank means pending. KEEP accepts the row as written. EDIT replaces one exact
passage in the assistant reply. EXCLUDE omits the row from the new candidate.
"""
import argparse
import io
import json
from pathlib import Path

import pandas as pd

from clean_dataset import BASE, PACK, sha, strict_json, unpack, write


CHOICE = "Your decision"
FIND = "Find in reply"
REPLACE = "Replace with"
EDITABLE = [CHOICE, FIND, REPLACE]


def table(data):
    return pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False, encoding="utf-8-sig")


def checked_bytes(path, expected):
    data = path.read_bytes()
    if sha(data) != expected:
        raise ValueError(f"{path.name} differs from the verified cleaning run.")
    return data


def apply_review(folder, rules_path):
    plan = strict_json((folder / "dry_run.json").read_bytes())
    rules = strict_json(checked_bytes(rules_path, plan["rules_sha256"]))
    raw = checked_bytes(folder / "cleaned_candidate.jsonl", plan["candidate_sha256"])
    queue = table(checked_bytes(folder / "review_queue.csv", plan["review_csv_sha256"]))
    sheet = folder / "review_decisions.csv"
    if not sheet.exists():
        template = queue.copy()
        for col in EDITABLE:
            template[col] = ""
        with sheet.open("xb") as out:
            out.write(template.to_csv(index=False).encode("utf-8-sig"))
    edited = table(sheet.read_bytes())
    if set(edited.columns) != set(queue.columns) | set(EDITABLE):
        raise ValueError("The sheet must retain the original columns and the three decision columns.")
    key = "Source line"
    if edited[key].duplicated().any() or not edited[key].isin(queue[key]).all():
        raise ValueError("A source line is repeated or is missing from the verified queue.")
    # Sorting or supplying only selected rows is fine. Altered reference cells can
    # signal a partially sorted sheet, so verify them before applying any decisions.
    reference = queue.set_index(key).loc[edited[key]]
    if not edited.set_index(key)[reference.columns].equals(reference):
        raise ValueError("A reference cell changed. Restore the row from review_queue.csv.")
    choices = edited[CHOICE].str.strip().str.upper()
    invalid = ~choices.isin(["", "KEEP", "EDIT", "EXCLUDE"])
    stray = choices.ne("EDIT") & (edited[FIND].ne("") | edited[REPLACE].ne(""))
    if (invalid | stray).any():
        line = edited.loc[invalid | stray, key].iloc[0]
        raise ValueError(f"Source line {line}: use KEEP, EDIT, EXCLUDE or blank. Find and Replace require EDIT.")
    decisions = edited.loc[choices.ne("")].copy()
    decisions[CHOICE] = choices.loc[decisions.index]
    if decisions.empty:
        return f"{len(queue)} rows pending. No decisions entered. No new candidate written."

    lines = raw.splitlines(keepends=True)
    excluded = set()
    for _, row in decisions.iterrows():
        source = row[key]
        action = row[CHOICE]
        if not row["Candidate line"]:
            if action != "EXCLUDE":
                raise ValueError(f"Source line {source} was held out and has no candidate reply.")
            continue
        pos = int(row["Candidate line"]) - 1
        if pos < 0 or pos >= len(lines) or plan["lines"][pos] != int(source):
            raise ValueError(f"Source line {source} does not match the candidate.")
        if action == "EXCLUDE":
            excluded.add(pos)
        elif action == "EDIT":
            obj, _ = unpack(lines[pos], rules)
            reply = obj["messages"][2]["content"]
            before, after = row[FIND], row[REPLACE]
            if not before.strip() or not after.strip() or before == after or reply.count(before) != 1:
                raise ValueError(f"Source line {source}: enter a unique exact passage and its new wording.")
            obj["messages"][2]["content"] = reply.replace(before, after, 1)
            lines[pos] = (json.dumps(obj, **PACK) + "\n").encode()

    numbers = decisions[CHOICE].value_counts()
    status = (f"{numbers.get('EDIT', 0)} replies edited, {numbers.get('KEEP', 0)} kept as reviewed, "
              f"{len(excluded)} candidate records excluded. {len(queue) - len(decisions)} rows have no decision.")
    result = b"".join(line for idx, line in enumerate(lines) if idx not in excluded)
    if result == raw:
        return status + " Candidate content is unchanged."
    for line in result.splitlines():
        unpack(line, rules)
    output = folder / f"candidate_after_review_{sha(result)[:12]}.jsonl"
    if output.exists():
        checked_bytes(output, sha(result))
    else:
        write(output, result)
    return status + f"\nValidated {len(lines)-len(excluded)} records. Saved {output.name} in {folder}."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=BASE / "review")
    parser.add_argument("--rules", type=Path, default=BASE / "cleaning_rules.json")
    args = parser.parse_args()
    try:
        print(apply_review(args.folder.resolve(), args.rules))
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(str(error))
