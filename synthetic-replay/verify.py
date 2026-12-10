"""Check published synthetic files using only Python's standard library."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path


def records(path):
    result = []
    for n, line in enumerate(path.read_bytes().splitlines(), 1):
        messages = json.loads(line)["messages"]
        if [m["role"] for m in messages] != ["system", "user", "assistant"]:
            raise ValueError(f"{path.name}, row {n}: invalid roles")
        json.loads(messages[1]["content"])
        result.append(line)
    return result


def verify(folder):
    manifest = json.loads((folder / "sha256.json").read_bytes())
    actual = {
        str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in folder.rglob("*")
        if p.is_file() and p != folder / "sha256.json"
    }
    if actual != manifest:
        raise ValueError("Published manifest differs from the files.")
    report = json.loads((folder / "reports/summary.json").read_bytes())
    raw = (folder / "input/raw-export.txt").read_bytes().splitlines()
    bad_json = 0
    for row in raw:
        try:
            json.loads(row)
        except json.JSONDecodeError:
            bad_json += 1
    if bad_json != report["cleaning"]["json_repaired"]:
        raise ValueError("Malformed source count differs from the cleaning ledger.")
    with (folder / "reports/removed.csv").open(newline="", encoding="utf-8") as f:
        removals = list(csv.DictReader(f))
    cleaned = records(folder / "cleaned.jsonl")
    removed = {int(row["removed"]) for row in removals}
    remaining = [row for n, row in enumerate(cleaned, 1) if n not in removed]
    if len(raw) != len(cleaned) or remaining != records(folder / "deduplicated.jsonl"):
        raise ValueError("Deduplication ledger does not reconstruct the result.")
    with (folder / "reports/audience-selection.csv").open(newline="", encoding="utf-8") as f:
        selected = [r for r in csv.DictReader(f) if r["decision"] == "keep"]
    balanced = [cleaned[int(r["row"]) - 1] for r in selected]
    if balanced != records(folder / "balanced.jsonl"):
        raise ValueError("Audience ledger does not reconstruct the balanced file.")
    combined = []
    for split in ("train", "validation", "test"):
        expected = [
            cleaned[int(r["row"]) - 1] for r in selected if r["assigned_campaign_split"] == split
        ]
        actual_rows = records(folder / "splits" / f"{split}.jsonl")
        if actual_rows != expected:
            raise ValueError(f"{split} differs from its assigned rows.")
        combined.extend(actual_rows)
    if Counter(combined) != Counter(balanced):
        raise ValueError("Split files do not partition the balanced dataset.")
    counts = Counter(r["method"] for r in removals)
    if (len(raw), counts["exact"], counts["fuzzy"], counts["meaning"], len(balanced)) != (
        1500,
        132,
        158,
        80,
        740,
    ):
        raise ValueError("Published corpus differs from its declared design.")
    print(
        f"Verified {len(manifest)} checksums, {len(raw)} source rows, and {len(combined)} split rows."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder", type=Path, nargs="?", default=Path(__file__).resolve().parent / "data"
    )
    verify(parser.parse_args().folder)
