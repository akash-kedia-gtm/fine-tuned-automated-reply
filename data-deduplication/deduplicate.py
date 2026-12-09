"""Run all three deduplication passes offline on a reviewed email-pair JSONL."""
import argparse
import json
import os
from importlib.metadata import version
from pathlib import Path
import re
import sys
import tempfile

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data-cleaning"))
from clean_dataset import safe_excerpt, sha, strict_json, unpack  # installs an offline audit hook

import numpy as np
import pandas as pd
from model2vec import StaticModel
from rapidfuzz import fuzz, process
from semhash import SemHash
from vicinity import Backend


MARKER = "\x1eRECIPIENT\x1e"
QUEUE_COLUMNS = [
    "Line A", "Line B", "Matched by", "Wording score – incoming", "Wording score – reply",
    "Meaning score – incoming", "Meaning score – reply", "Lower meaning score", "Different context fields",
    "Incoming A", "Incoming B", "Reply A", "Reply B", "Status",
]


def normalize(text):
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip(" ") for line in
                     text.replace("\r\n", "\n").replace("\r", "\n").strip("\n").split("\n"))


def comparison_row(line, number, rules, aliases):
    obj, user = unpack(line, rules)
    name = user["recipient"]["name"]
    body = user["incoming_email"]["body"]
    reply = obj["messages"][2]["content"]
    # Ignore a known fictional name only in the recipient field and clear greeting/sign-off
    # positions. Names in prose may refer to another person, so they stay in the exact key.
    def comparable(text):
        if MARKER in text:
            raise ValueError("Input contains the reserved recipient comparison marker.")
        text = normalize(text)
        if name in aliases:
            escaped = re.escape(name)
            text = re.sub(r"^((?i:hi|hey|hello|dear)[ ,]+)" + escaped + r"(?=[,!. \n]|$)",
                          lambda m: m[1] + MARKER, text)
            text = re.sub(r"(\n(?:(?i:thanks|best|regards),?[ \n]+)?)" + escaped + r"$",
                          lambda m: m[1] + MARKER, text)
        return text

    def matching_text(text):
        # Strip clear greeting lines from approximate scoring only.
        names = "|".join(re.escape(n) for n in {name, *rules["retain_names"]})
        trimmed = re.sub(r"^(?:hi|hey|hello|dear)[ ,]+(?:" + names + r")\s*[,!]\s*",
                         "", text, count=1, flags=re.I).strip()
        return " ".join((trimmed or text).casefold().split())

    context = {
        "subject": comparable(user["incoming_email"]["subject"]),
        "relationship": comparable(user["recipient"]["relationship"]),
        "summary": comparable(user["conversation_summary"]),
        "business facts": [comparable(f) for f in user["business_facts"]],
        **{k: comparable(v) for k, v in user["campaign_context"].items()},
    }
    exact = [MARKER if name in aliases else name, comparable(body), comparable(reply), context]
    return dict(line=number, exact=json.dumps(exact, sort_keys=True), context=context,
                incoming=matching_text(body), reply=matching_text(reply), raw_in=body, raw_out=reply)


def meaning_scores(texts, model):
    # Score every pair, including overlaps in dense groups. Greedy survivor selection
    # would hide some pairs from review. SemHash groups identical strings internally.
    records = [{"text": t, "row": i} for i, t in enumerate(texts)]
    index = SemHash.from_records(records, columns=["text"], model=model, ann_backend=Backend.BASIC).index
    groups = index.items
    row_to_group = np.full(len(texts), -1)
    for group_id, members in enumerate(groups):
        for member in members:
            row_to_group[member["row"]] = group_id
    if np.any(row_to_group < 0):
        raise ValueError("Missing row in SemHash index.")
    scores = np.full((len(groups), len(groups)), np.nan, dtype=np.float32)
    neighbors = index.query_top_k(index.vectors, k=len(groups), vectors_are_in_index=False)
    for i, (ids, similarities) in enumerate(neighbors):
        scores[i, ids] = similarities
    if not np.isfinite(scores).all() or not np.allclose(scores, scores.T, atol=1e-5):
        raise ValueError("Incomplete or asymmetric SemHash comparison.")
    return scores[np.ix_(row_to_group, row_to_group)]


def excerpt(text, rules, secret_patterns):
    if any(p.search(text) for p in secret_patterns):
        return "[Context withheld for privacy]"
    safe = safe_excerpt(text, rules, rules["fictional_first_names"])
    if len(safe) > 160:
        safe = safe[:157].rsplit(" ", 1)[0] + "…"
    return "'" + safe if safe.startswith(("=", "+", "-", "@")) else safe


def run(args):
    if args.output.exists():
        raise ValueError("Choose a fresh output directory to preserve earlier results.")
    raw = args.input.read_bytes()
    if sha(raw) != args.input_sha256:
        raise ValueError("Input differs from the specified reviewed file.")
    lines = raw.splitlines(keepends=True)
    if not lines:
        raise ValueError("Empty input.")
    rules = strict_json(args.rules.read_bytes())
    aliases = set(rules["fictional_first_names"]) - set(rules["retain_names"])
    rows = [comparison_row(line, n, rules, aliases) for n, line in enumerate(lines, 1)]
    frame = pd.DataFrame(rows)
    copies = frame.duplicated("exact", keep="first")
    first = frame.loc[~copies].set_index("exact")["line"]
    exact_log = pd.DataFrame({"Kept line": frame.loc[copies, "exact"].map(first),
                              "Removed line": frame.loc[copies, "line"]})
    kept = frame.loc[~copies].reset_index(drop=True)
    retained = [rows[n - 1] for n in kept["line"]]
    model_dir = args.model.resolve(strict=True)
    model = StaticModel.from_pretrained(model_dir, max_length=None, force_download=False)
    lexical, semantic = {}, {}
    for side in ("incoming", "reply"):
        texts = kept[side].tolist()
        lexical[side] = process.cdist(texts, texts, scorer=fuzz.ratio, dtype=np.float32)
        semantic[side] = meaning_scores(texts, model)
    # Both the incoming message and its reply must clear the same cutoff.
    fuzzy = np.minimum(lexical["incoming"], lexical["reply"])
    meaning = np.minimum(semantic["incoming"], semantic["reply"])
    by_fuzzy = fuzzy >= args.fuzzy
    by_meaning = meaning >= args.meaning
    upper = np.triu(np.ones(fuzzy.shape, dtype=bool), k=1)
    hits = np.argwhere(upper & (by_fuzzy | by_meaning))
    secrets = [re.compile(re.escape(s), re.I) for s in rules["company_confidential_terms"] if s]
    secrets += [re.compile(s, re.I) for s in rules["company_confidential_regexes"]]
    decisions = []
    for i, j in hits:
        a, b = retained[i], retained[j]
        why = " + ".join(key for key, hit in (("fuzzy", by_fuzzy[i,j]), ("meaning", by_meaning[i,j])) if hit)
        context_diff = ", ".join(k for k in a["context"] if a["context"][k] != b["context"][k])
        snippets = [excerpt(row[field], rules, secrets) for field in ("raw_in", "raw_out") for row in (a, b)]
        scores = [round(float(values[side][i,j]), digits) for values, digits in
                  ((lexical, 2), (semantic, 4)) for side in ("incoming", "reply")]
        decisions.append([a["line"], b["line"], why, *scores, round(float(meaning[i,j]), 4),
                          context_diff or "None", *snippets, "Pending"])
    queue = pd.DataFrame(decisions, columns=QUEUE_COLUMNS).sort_values(
        ["Lower meaning score", "Line A", "Line B"], ascending=[False, True, True])
    candidate = b"".join(lines[n-1] for n in kept["line"])
    validated = [comparison_row(line, n, rules, aliases)["exact"]
                 for n, line in enumerate(candidate.splitlines(keepends=True), 1)]
    if validated != kept["exact"].tolist() or len(set(validated)) != len(validated):
        raise ValueError("Output validation failed.")
    if sha(args.input.read_bytes()) != args.input_sha256:
        raise ValueError("Input changed during the run.")
    def count(mask):
        return int(np.count_nonzero(upper & mask))

    stats = {
        "input": args.input.name, "input_sha256": sha(raw), "candidate_sha256": sha(candidate),
        "versions": {p: version(p) for p in ("pandas", "RapidFuzz", "semhash", "model2vec", "vicinity")},
        "model_directory": model_dir.name,
        "model_file_sha256": {n: sha((model_dir / n).read_bytes()) for n in
                              ("config.json", "tokenizer.json", "model.safetensors")},
        "rules_sha256": sha(args.rules.read_bytes()), "input_records": len(rows),
        "exact_duplicate_groups": int(exact_log["Kept line"].nunique()), "exact_rows_removed": len(exact_log),
        "output_records": len(validated), "distinct_pairs_compared_per_pass": count(upper),
        "fuzzy_threshold": args.fuzzy, "meaning_threshold": args.meaning,
        "fuzzy_pairs": count(by_fuzzy), "meaning_pairs": count(by_meaning),
        "both_passes": count(by_fuzzy & by_meaning), "review_pairs": len(queue),
        "distinct_records_in_review": len(set(queue["Line A"]) | set(queue["Line B"])),
        "sensitivity_fuzzy": {str(t): count(fuzzy >= t) for t in (75, 80, 85, 90, 95)},
        "sensitivity_meaning": {str(t): count(meaning >= t) for t in (.45, .50, .55, .60, .75, .85, .90)},
        "highest_pair_fuzzy_score": round(float(fuzzy[upper].max()), 4) if upper.any() else None,
        "highest_pair_meaning_score": round(float(meaning[upper].max()), 4) if upper.any() else None,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        staging = Path(tmp) / "results"
        staging.mkdir(mode=0o700)
        (staging / "deduplicated_candidate.jsonl").write_bytes(candidate)
        exact_log.to_csv(staging / "exact_removals.csv", index=False)
        queue.to_csv(staging / "pairs_to_review.csv", index=False, encoding="utf-8-sig")
        (staging / "summary.json").write_text(json.dumps(stats, indent=2) + "\n")
        staging.rename(args.output)
    print(json.dumps({k:v for k,v in stats.items() if k not in {"model_file_sha256", "rules_sha256"}}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("input", "rules", "model", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--fuzzy", type=float, default=85)
    parser.add_argument("--meaning", type=float, default=.45)
    args = parser.parse_args()
    if not (0 < args.fuzzy <= 100 and 0 < args.meaning <= 1):
        parser.error("Expected a fuzzy cutoff in (0, 100] and a meaning cutoff in (0, 1].")
    run(args)
