"""Split a verified deduplication candidate by campaign. Uses only the Python standard library."""
import argparse
import csv
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
import re
import tempfile


SPLITS = ("train", "validation", "test")
AUDIENCES = ("Customer contact", "Existing customer", "Internal teammate", "Potential customer")


def read_plan(path):
    plan = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            campaign, split = row["campaign"], row["split"]
            if not campaign or campaign in plan or split not in SPLITS:
                raise ValueError("Each campaign must have exactly one valid assignment.")
            plan[campaign] = split
    if set(plan.values()) != set(SPLITS):
        raise ValueError("The plan must name a campaign in each split.")
    return plan


def original_line_numbers(folder, summary):
    # Deduplication's private pair queue uses one-based positions in its input,
    # even when exact removals have shortened the candidate.
    total = summary["input_records"]
    removed = set()
    with (folder / "exact_removals.csv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            line = int(row["Removed line"])
            if not 1 <= line <= total or line in removed:
                raise ValueError("Invalid line in the exact removal log.")
            removed.add(line)
    if len(removed) != summary["exact_rows_removed"]:
        raise ValueError("Exact removal count differs from the deduplication summary.")
    return [i for i in range(1, total + 1) if i not in removed]


def check_flagged_pairs(folder, assignments, summary):
    pairs = set()
    participants = set()
    with (folder / "pairs_to_review.csv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            a, b = sorted((int(row["Line A"]), int(row["Line B"])))
            if a == b or (a, b) in pairs or a not in assignments or b not in assignments:
                raise ValueError("Invalid or repeated pair in the deduplication queue.")
            if assignments[a] != assignments[b]:
                raise ValueError(f"Flagged pair on source lines {a} and {b} crosses splits.")
            pairs.add((a, b))
            participants.update((a, b))
    if len(pairs) != summary["review_pairs"] or len(participants) != summary["distinct_records_in_review"]:
        raise ValueError("Flagged pair counts differ from the deduplication summary.")
    return len(pairs)


def write_files(output, partitions):
    if output.exists():
        raise FileExistsError("Choose a new output folder to preserve earlier files.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        stage = Path(temporary) / "split"
        stage.mkdir(mode=0o700)
        for split, rows in partitions.items():
            path = stage / f"{split}.jsonl"
            with path.open("xb") as stream:
                stream.writelines(rows)
            if path.read_bytes().splitlines(keepends=True) != rows:
                raise ValueError(f"Written {split} file failed byte-for-byte verification.")
        stage.rename(output)


def split_dataset(folder, plan_path, output):
    summary = json.loads((folder / "summary.json").read_bytes())
    candidate = (folder / "deduplicated_candidate.jsonl").read_bytes()
    if hashlib.sha256(candidate).hexdigest() != summary["candidate_sha256"]:
        raise ValueError("Candidate checksum differs from the deduplication run.")
    rows = candidate.splitlines(keepends=True)
    ids = original_line_numbers(folder, summary)
    if len(rows) != len(ids) or len(rows) != summary["output_records"]:
        raise ValueError("Candidate line count differs from the deduplication run.")

    plan = read_plan(plan_path)
    partitions = {split: [] for split in SPLITS}
    audiences = {split: Counter() for split in SPLITS}
    seen_campaigns = set()
    assignments = {}
    for source_id, raw_line in zip(ids, rows):
        messages = json.loads(raw_line)["messages"]
        if [m["role"] for m in messages] != ["system", "user", "assistant"]:
            raise ValueError(f"Invalid message order on source line {source_id}.")
        user = json.loads(messages[1]["content"])
        campaign = user["campaign_context"]["campaign"]
        audience = re.split(r"\s+[—–-]\s+", user["recipient"]["relationship"], maxsplit=1)[0]
        if campaign not in plan or audience not in AUDIENCES:
            raise ValueError(f"Unmapped campaign or audience on source line {source_id}.")
        split = plan[campaign]
        partitions[split].append(raw_line)
        audiences[split][audience] += 1
        seen_campaigns.add(campaign)
        assignments[source_id] = split

    if seen_campaigns != set(plan):
        raise ValueError("The plan includes a campaign absent from the candidate.")
    for split in SPLITS:
        if set(audiences[split]) != set(AUDIENCES):
            raise ValueError(f"The {split} set is missing an audience.")

    pair_count = check_flagged_pairs(folder, assignments, summary)
    write_files(output, partitions)
    for split in SPLITS:
        print(f"{split}: {len(partitions[split])} records; {dict(audiences[split])}")
    print(f"Verified {pair_count} flagged pairs stay within their assigned sets.")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dedup-dir", required=True, type=Path, help="Private deduplication results folder.")
    parser.add_argument("--plan", type=Path, default=Path(__file__).with_name("campaign_plan.csv"))
    parser.add_argument("--output", type=Path, required=True, help="New private output folder.")
    args = parser.parse_args()
    split_dataset(args.dedup_dir, args.plan, args.output)
