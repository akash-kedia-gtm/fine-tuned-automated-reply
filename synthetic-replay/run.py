"""Generate and verify the synthetic email corpus in a new directory, offline."""

import argparse
import csv
import hashlib
import json
import os
import re
import tempfile
from collections import Counter, defaultdict
from importlib.metadata import version
from pathlib import Path

from clean import HARD, RULES, clean_export, unpack, write_csv
from generate import NAME_MAP, PLAN, QUOTAS, SPLITS, generate, pack, read_table
from match import (
    FUZZY,
    MEANING,
    MODEL_HASHES,
    MODEL_ID,
    REVISION,
    cross_split_scores,
    detect,
)


def save_json(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def save_records(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for record in rows:
            stream.write(pack(record) + "\n")


def rank(label, record):
    return hashlib.sha256((label + "\n" + pack(record)).encode()).hexdigest()


def select(kept, records, output):
    plan = {r["campaign"]: r["split"] for r in read_table(PLAN, ",")}
    groups = defaultdict(list)
    index = {}
    for n in kept:
        _, user = unpack(pack(records[n - 1]).encode(), RULES)
        audience = user["recipient"]["relationship"]
        campaign = user["campaign_context"]["campaign"]
        split = plan[campaign]
        groups[split, audience].append(n)
        index[n] = (split, audience, campaign)
    assignments = {}
    for audience, targets in QUOTAS.items():
        for split, target in zip(SPLITS, targets, strict=True):
            candidates = groups[split, audience]
            # Round-robin across campaigns so small campaigns also contribute.
            buckets = defaultdict(list)
            for n in sorted(candidates, key=lambda i: rank("balance-v1", records[i - 1])):
                buckets[index[n][2]].append(n)
            position = {n: i for bucket in buckets.values() for i, n in enumerate(bucket)}
            ordered = sorted(
                candidates, key=lambda n: (position[n], rank("balance-v1", records[n - 1]))
            )
            if len(ordered) < target:
                raise ValueError(f"Insufficient examples for {split} / {audience}.")
            assignments.update((n, split) for n in ordered[:target])
    ledger = [
        {
            "row": n,
            "campaign": index[n][2],
            "audience": index[n][1],
            "decision": "keep" if n in assignments else "exclude_for_balance",
            "assigned_campaign_split": index[n][0],
        }
        for n in kept
    ]
    write_csv(output / "audience-selection.csv", ledger)
    mix = {}
    for audience in QUOTAS:
        before = sum(i[1] == audience for i in index.values())
        after = sum(index[n][1] == audience for n in assignments)
        mix[audience] = {
            "before": before,
            "removed": before - after,
            "kept": after,
            "percent": round(100 * after / len(assignments), 1),
        }
    return assignments, mix


def verify_oracle(output, report, kept, decisions, records):
    # Ground truth is read ONLY after cleaning, scoring, decisions, sampling and export.
    with (output / "input/fixture-key.csv").open() as f:
        key = {int(row["row"]): row for row in csv.DictReader(f)}
    if any(key[n]["version"] != "original" for n in kept):
        raise ValueError("A planted duplicate survived or an original was incorrectly removed.")
    if any(
        key[d["kept"]]["case"] != key[d["removed"]]["case"]
        or key[d["removed"]]["version"] != d["method"]
        for d in decisions
    ):
        raise ValueError("A match disagrees with the planted duplicate type or business case.")
    cleanup = read_table(output / "reports/cleaning-ledger.csv", ",")
    flags = {int(row["row"]) for row in read_table(output / "reports/cleaning-review.csv", ",")}
    for row in cleanup:
        n = int(row["row"])
        expect = key[n]
        fields = {
            "json_defect": int(row["json_repaired"]),
            "name_variant": int(row["name_rows"]),
            "html_body": int(row["html_converted"]),
            "timing_flag": int(n in flags),
            "mail_tail": int(row["quote_removed"]) + int(row["signature_removed"]),
        }
        if any(int(expect[k]) != count for k, count in fields.items()):
            raise ValueError(f"Cleaning disagrees with the source fixture for row {n}.")
    if len(kept) != len({x["case"] for x in key.values()}) or len(key) != len(records):
        raise ValueError("Source case coverage differs from the fixture.")
    expected = (1500, 1368, 1210, 1130, 740)
    if tuple(report["funnel"].values()) != expected:
        raise ValueError(f"Measured counts differ from the synthetic design: {report['funnel']}")


def preflight(output, records, assignments, matrices):
    folder = output / "splits"
    folder.mkdir()
    checks = {}
    campaigns = defaultdict(set)
    families = defaultdict(set)
    all_rows = []
    all_normalized = set()
    seen = set()
    review = []
    # Offline quality controls, including structural checks on the written files.
    for split, sample_size in zip(SPLITS, (30, 4, 4), strict=True):
        members = sorted(n for n, s in assignments.items() if s == split)
        chosen = [records[n - 1] for n in members]
        save_records(folder / (split + ".jsonl"), chosen)
        written = (folder / (split + ".jsonl")).read_bytes().splitlines()
        audiences = Counter()
        for n, line in zip(members, written, strict=True):
            if line != pack(records[n - 1]).encode() or line in seen:
                raise ValueError("Row changed during export or repeated across the frozen corpus.")
            record, user = unpack(line, RULES)
            reply = record["messages"][2]["content"]
            plain = (
                user["incoming_email"]["body"].casefold(),
                re.sub(r"^(Hi|Hey|Hello) [^\n,]+,\s*", "", reply).casefold(),
            )
            if plain in all_normalized:
                raise ValueError("Repeated incoming/reply text in the final sample.")
            all_normalized.add(plain)
            if (
                "<p>" in user["incoming_email"]["body"]
                or "\n\n> " in reply
                or "Sent from my iPhone" in reply
            ):
                raise ValueError("Residual export noise.")
            if any(name.encode() in line for name in NAME_MAP) or any(
                p.search(line.decode()) for p in HARD.values()
            ):
                raise ValueError("Residual privacy match.")
            if "I guarantee" in reply or "I promise a decision" in reply:
                raise ValueError("Unapproved commitment remains.")
            relation = user["recipient"]["relationship"]
            audiences[relation] += 1
            campaigns[user["campaign_context"]["campaign"]].add(split)
            families[relation, user["campaign_context"]["stage"]].add(split)
            seen.add(line)
        sample = sorted(
            enumerate(members, 1), key=lambda row: rank("review-v1", records[row[1] - 1])
        )[:sample_size]
        for number, n in sample:
            rec, user = unpack(pack(records[n - 1]).encode(), RULES)
            review.append(
                {
                    "split": split,
                    "line_in_split": number,
                    "source_row": n,
                    "audience": user["recipient"]["relationship"],
                    "subject": user["incoming_email"]["subject"],
                    "incoming": user["incoming_email"]["body"],
                    "context": pack(
                        [
                            user["conversation_summary"],
                            user["business_facts"],
                            user["campaign_context"],
                        ]
                    ),
                    "reply": rec["messages"][2]["content"],
                    "decision": "PENDING",
                    "note": "",
                }
            )
        checks[split] = {
            "pairs": len(written),
            "campaigns": sum(split in ss for ss in campaigns.values()),
            "audiences": dict(audiences),
        }
        all_rows.extend(written)
    if len(campaigns) != 36 or any(
        len(ss) != 1 for ss in [*campaigns.values(), *families.values()]
    ):
        raise ValueError(
            "A campaign or situation family crosses the split boundary, or a campaign is absent."
        )
    balanced = (output / "balanced.jsonl").read_bytes().splitlines()
    if Counter(all_rows) != Counter(balanced):
        raise ValueError("Split files do not reconstruct the balanced dataset.")
    write_csv(output / "reports/human-review.csv", review)
    return dict(
        splits=checks,
        duplicate_exchanges=0,
        shared_campaigns=0,
        shared_situation_families=0,
        sample_pending=len(review),
        **cross_split_scores(matrices, assignments, records, output / "reports"),
    )


def run(output, model):
    reports = output / "reports"
    reports.mkdir()
    generate(output / "input")
    records, cleaning = clean_export(output / "input/raw-export.txt", reports)
    save_records(output / "cleaned.jsonl", records)
    kept, decisions, stages, matrices = detect(records, model, reports)
    save_records(output / "deduplicated.jsonl", (records[n - 1] for n in kept))
    assignments, mix = select(kept, records, reports)
    save_records(output / "balanced.jsonl", (records[n - 1] for n in sorted(assignments)))
    checks = preflight(output, records, assignments, matrices)
    report = {
        "dataset": "controlled synthetic replay v1",
        "training_performed": False,
        "funnel": {
            "raw": len(records),
            "exact": stages["after_exact"],
            "fuzzy": stages["after_fuzzy"],
            "meaning": len(kept),
            "balanced": len(assignments),
        },
        "cleaning": cleaning,
        "deduplication": {**stages, "fuzzy_threshold": FUZZY, "cosine_threshold": MEANING},
        "balance": mix,
        "verification": checks,
        "embedding_model": {"id": MODEL_ID, "revision": REVISION, "sha256": MODEL_HASHES},
        "versions": {
            p: version(p)
            for p in (
                "pandas",
                "RapidFuzz",
                "semhash",
                "model2vec",
                "vicinity",
                "spacy",
                "en-core-web-sm",
                "presidio-analyzer",
                "presidio-anonymizer",
                "beautifulsoup4",
                "numpy",
            )
        },
    }
    verify_oracle(output, report, kept, decisions, records)
    report["fixture_verification"] = (
        "Matched each injected cleaning defect and duplicate to its actual disposition."
    )
    save_json(reports / "summary.json", report)
    manifest = {
        str(p.relative_to(output)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(output.rglob("*"))
        if p.is_file()
    }
    save_json(output / "sha256.json", manifest)
    print(json.dumps(report["funnel"]))
    print(json.dumps(checks))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New output directory.")
    parser.add_argument(
        "--model",
        required=True,
        type=Path,
        help="Local directory containing the pinned embedding model.",
    )
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        parser.error("Choose a fresh output directory.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "run"
        stage.mkdir()
        run(stage, args.model.resolve(strict=True))
        if output.exists():
            raise FileExistsError(output)
        os.rename(stage, output)
