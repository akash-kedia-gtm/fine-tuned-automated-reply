"""Run offline preflight checks on the frozen email splits. Output stays private."""
import argparse
from collections import Counter
import csv
import hashlib
from html import escape
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "data-cleaning"), str(ROOT / "data-deduplication"), str(ROOT / "data-splitting")]
from clean_dataset import HARD, SOFT, RELATIVE, fields, numbers, strict_json, unpack, word_pattern
from deduplicate import comparison_row
from split_dataset import original_line_numbers, read_plan, check_flagged_pairs, SPLITS

SEED = "email-preflight-v1"
NUM = "Number or unit needs context"
TIME = "Relative time needs context"
LENGTH = "Reply length outlier"
LANG = "Check language"
PRIV = "Sensitive-text pattern"
POLICY = "Configured wording or confidential term"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def language_labels(texts):
    with tempfile.TemporaryDirectory() as temp:
        binary = Path(temp) / "detect-language"
        subprocess.run(["xcrun", "clang", "-fobjc-arc", "-framework", "Foundation", "-framework",
                        "NaturalLanguage", str(HERE / "detect_language.m"), "-o", str(binary)], check=True)
        run = subprocess.run([str(binary)], input=json.dumps(texts).encode(), stdout=subprocess.PIPE, check=True)
    labels = json.loads(run.stdout)
    if len(labels) != len(texts):
        raise ValueError("Language classifier returned an incomplete result.")
    return labels


def find_number_flags(user, reply):
    texts = [v for _, v in fields(user)]
    values = {(n, u) for t in texts for n, u, _, _ in numbers(t)}
    magnitudes = {n for n, _ in values}
    missing = [(start, end) for n, u, start, end in numbers(reply)
               if n not in magnitudes or (u and (n, u) not in values)]
    flags = {NUM} if missing else set()
    lowered = "\n".join(texts).casefold()
    for match in RELATIVE.finditer(reply):
        if match[0].casefold() not in lowered:
            missing.append(match.span())
            flags.add(TIME)
    return flags, missing


def prepare(split_dir, compare_dir, clean, dedup):
    review = clean / "review"
    rules_bytes = (clean / "cleaning_rules.json").read_bytes()
    rules = strict_json(rules_bytes)
    previous = strict_json((review / "dry_run.json").read_bytes())
    summary = strict_json((dedup / "summary.json").read_bytes())
    if sha(rules_bytes) != previous["rules_sha256"] or sha(rules_bytes) != summary["rules_sha256"]:
        raise ValueError("Cleaning rules do not match this run.")
    candidate = (dedup / "deduplicated_candidate.jsonl").read_bytes()
    if sha(candidate) != summary["candidate_sha256"]:
        raise ValueError("Deduplicated candidate checksum mismatch.")
    candidates = candidate.splitlines(keepends=True)
    ids = original_line_numbers(dedup, summary)
    if len(ids) != len(candidates) or len(set(candidates)) != len(candidates):
        raise ValueError("Candidate line map is inconsistent or includes an exact duplicate.")
    line_id = dict(zip(candidates, ids))
    campaigns = read_plan(ROOT / "data-splitting" / "campaign_plan.csv")
    aliases = set(rules["fictional_first_names"]) - set(rules["retain_names"])
    declared = [word_pattern(t, re.I) for t in rules["company_confidential_terms"] if t]
    declared += [re.compile(t, re.I) for t in rules["company_confidential_regexes"]]
    off_voice = [word_pattern(t, re.I) for t in rules["off_voice_phrases"] if t]
    hard = list(HARD.values())
    soft = list(SOFT.values())
    decisions = {}
    with (review / "review_decisions.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            decisions[int(row["Source line"])] = row["Your decision"]
    # The saved review made only KEEP and EDIT decisions; original source IDs still align.
    if not set(decisions.values()) <= {"KEEP", "EDIT"} or summary["input_records"] != len(previous["lines"]):
        raise ValueError("Need the approved pre-deduplication row map for this input.")
    low, high = previous["length_bounds"]
    records = []
    assignments = {}
    exact_keys = set()
    duplicate_count = 0
    classify = []
    digests = {}
    for split in SPLITS:
        name = split + ".jsonl"
        raw = (split_dir / name).read_bytes()
        digests[split] = sha(raw)
        if compare_dir and raw != (compare_dir / name).read_bytes():
            raise ValueError(f"{split} differs from its reference copy.")
        for position, line in enumerate(raw.splitlines(keepends=True), 1):
            obj, user = unpack(line, rules)
            reply = obj["messages"][2]["content"]
            idx = line_id[line]
            source = previous["lines"][idx - 1]
            campaign = user["campaign_context"]["campaign"]
            if idx in assignments or campaigns[campaign] != split:
                raise ValueError(f"Duplicate row or incorrect campaign in {split} line {position}.")
            assignments[idx] = split
            key = comparison_row(line, source, rules, aliases)["exact"]
            duplicate_count += key in exact_keys
            exact_keys.add(key)
            flags, spans = find_number_flags(user, reply)
            word_count = len(reply.split())
            if not low <= word_count <= high:
                flags.add(LENGTH)
            field_texts = [v for _, v in fields(user)] + [reply]
            if any(p.search(t) for t in field_texts for p in hard + soft):
                flags.add(PRIV)
            if any(p.search(t) for t in field_texts for p in declared) or any(p.search(reply) for p in off_voice):
                flags.add(POLICY)
            strip_greeting = re.compile(r"^\s*(?:hi|hey|hello|dear)\s+(?:" + "|".join(
                re.escape(n) for n in [user["recipient"]["name"], *rules["retain_names"]]) + r")\s*[,!]\s*", re.I)
            classify.extend(strip_greeting.sub("", t) for t in (user["incoming_email"]["body"], reply))
            records.append(dict(split=split, pos=position, source=source, user=user, reply=reply,
                                words=word_count, flags=flags, spans=spans, prior=decisions.get(source, "")))
    if set(assignments) != set(ids) or len(records) != summary["output_records"]:
        raise ValueError("Split coverage differs from the verified candidate.")
    checked_pairs = check_flagged_pairs(dedup, assignments, summary)
    lang = language_labels(classify)
    for i, row in enumerate(records):
        labels = lang[i*2:i*2+2]
        row["languages"] = [l[0] for l in labels]
        if any(l != "en" or score < .8 for l, score in labels):
            row["flags"].add(LANG)
    return records, dict(low=low, high=high, pairs=checked_pairs, duplicates=duplicate_count,
                         declared=len(declared), off_voice=len(off_voice), digests=digests), hard + declared


def inspect_text(value, patterns):
    if any(p.search(value) for p in SOFT.values()):
        return "[Context withheld by the privacy screen]"
    for pattern in patterns:
        value = pattern.sub("[private detail]", value)
    return escape(value)


def card(row, sample, patterns):
    u = row["user"]
    show = lambda t: inspect_text(t, patterns)
    flags = ", ".join(sorted(row["flags"])) or "None"
    ref = row["pos"]
    reply = row["reply"]
    if row["spans"] and show(reply) == escape(reply):
        parts = []
        last = 0
        for start, end in sorted(set(row["spans"])):
            if start < last:
                continue
            parts += [escape(reply[last:start]), "<mark>" + escape(reply[start:end]) + "</mark>"]
            last = end
        reply_html = "".join(parts) + escape(reply[last:])
    else:
        reply_html = show(reply)
    selects = []
    for key, label in (("facts", "Facts supported?"), ("voice", "Sounds like Akash?"), ("send", "Would you send it as written?")):
        selects.append(f'<label>{label}<select data-key="{key}"><option value="">Pending</option><option>Yes</option><option>No</option><option>Unsure</option></select></label>')
    facts = "".join("<li>"+show(t)+"</li>" for t in u["business_facts"])
    prior = row["prior"] or "No earlier row decision"
    return f'''<details class="case" data-line="{ref}" data-sample="{int(sample)}" data-flag="{int(bool(row["flags"]))}">
<summary>Line {ref} · {show(u["incoming_email"]["subject"])} <small>{'Random sample' if sample else 'Flagged'}</small></summary>
<div class="body"><p class="sub">{show(u["recipient"]["relationship"])} · {show(u["campaign_context"]["campaign"])} · {show(u["campaign_context"]["stage"])}</p>
<h3>Incoming email</h3><p class="email">{show(u["incoming_email"]["body"])}</p>
<h3>Context and facts</h3><p>{show(u["conversation_summary"])}</p><ul>{facts}</ul>
<h3>Reply to review</h3><p class="email">{reply_html}</p>
<p class="sub">Current flags · {escape(flags)}<br>Earlier cleaning decision for this record · {escape(prior)}<br>Source line {row["source"]} · {row["words"]} words</p>
<div class="choices">{''.join(selects)}</div><label>Review note<textarea data-key="note" rows="2"></textarea></label></div></details>'''


def reviewer(path, split, rows, sample_ids, patterns, digest):
    visible = [r for r in rows if r["pos"] in sample_ids or r["flags"]]
    cards = "\n".join(card(r, r["pos"] in sample_ids, patterns) for r in visible)
    flag_count = sum(bool(r["flags"]) for r in rows)
    title = {"train":"Training","validation":"Validation","test":"Test"}[split]
    test_note = " Use this test sheet for data-quality review only. Keep it separate from model tuning." if split=="test" else ""
    template = (HERE/"review-template.html").read_text()
    slots = {"TITLE":title, "SAMPLE":str(len(sample_ids)), "FLAGGED":str(flag_count), "NOTE":test_note,
             "CARDS":cards, "SPLIT":split, "DIGEST":digest}
    path.write_text(re.sub(r"\{\{([A-Z]+)\}\}", lambda m:slots[m[1]], template))


def report(records, meta, samples, compare_dir):
    lines = ["# Email pre-training check", "",
             f"All {len(records)} exchanges passed the exact system prompt, message order, nonempty content, and nested input schema checks. Every approved campaign is in its assigned split.",
             "", "| Split | Records | Number or unit | Relative time | Length outlier | Random sample |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for split in SPLITS:
        rows = [r for r in records if r["split"] == split]
        cells = [split,len(rows),*(sum(k in r["flags"] for r in rows) for k in (NUM,TIME,LENGTH)),len(samples[split])]
        lines.append("| " + " | ".join(map(str,cells)) + " |")
    pending = Counter(r["prior"] or "No prior decision" for r in records if r["flags"])
    flags = Counter(k for r in records for k in r["flags"])
    amounts = sum(bool(r["flags"] & {NUM,TIME}) for r in records)
    only_one = sum(NUM in r["flags"] and TIME not in r["flags"] and
                   all(r["reply"][a:b].casefold() == "one" for a, b in r["spans"]) for r in records)
    lines += ["","## Findings","",
              f"- **Numbers and timing.** {amounts} replies had a value, unit, or relative time expression the rule could not match to the input. In {only_one}, the only unmatched wording was the standalone word “one.” The check covers digits and number words across the structured input. Suggested quantities and calculated amounts can also trigger it. Factual accuracy still needs a reader.",
              f"- **Length.** {flags[LENGTH]} replies are outside the saved cleaning range of {meta['low']:g}–{meta['high']:g} words. Counts include the greeting and use whitespace-separated words. Length flags call for a read; they do not remove a record.",
              f"- **Language.** Apple’s offline language recognizer classified {sum(r['languages']==['en','en'] for r in records)} incoming/reply pairs as predominantly English. {flags[LANG]} rows triggered a non-English or low-confidence flag. Dominant language can miss mixed-language phrases.",
              f"- **Duplicates.** The frozen files contain {meta['duplicates']} exact duplicate exchanges under the agreed deduplication rules. All {meta['pairs']} previously flagged semantic comparisons stay inside their assigned sets. Those comparisons remain pending in the deduplication queue.",
              f"- **Sensitive wording.** The existing local text patterns flagged {flags[PRIV]} rows. The rules file contains {meta['off_voice']} banned/off-voice phrases and {meta['declared']} company-declared confidential terms or expressions. Unknown confidential terms and unlisted wording cannot be certified.",
              "- **Production inputs.** All examples have the expected recipient, incoming email, conversation summary, business facts, and campaign context fields. A real production payload was unavailable for comparison.",
              "",f"{sum(pending.values())} distinct rows have one or more current flags. The earlier cleaning log recorded {pending['KEEP']} as kept and {pending['EDIT']} as edited. {pending['No prior decision']} have no earlier decision. Human sign-off for this spot check is pending.",
              "", "## Human review","",
              "Open the random sample first. For each example, check whether the supplied context supports the reply, whether it sounds like Akash, and whether you would send it. Mark Yes, No, or Unsure and export your decisions. Keep test-set judgments separate from training changes.",
              "", *[f"- [{s.capitalize()} review]({s}-review.html) · {len(samples[s])} random examples" for s in SPLITS],
              "", "The sample was drawn without replacement within each split, before filtering on flags, with a fixed seed. The same pages also offer a targeted view of flagged records. Human decisions are initially blank.",
              "", "The preflight ran locally. It used Python schema and rule checks, the saved deduplication comparison queue, and a local language detector. It performed no generative assessment of facts or voice."]
    if compare_dir: lines+=["","All three checked files matched the workspace copies byte for byte."]
    return "\n".join(lines)+"\n"


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--splits", type=Path, required=True)
    p.add_argument("--compare", type=Path)
    p.add_argument("--clean-dir", type=Path, default=ROOT / "data-cleaning", help="Private rules and cleaning review folder.")
    p.add_argument("--dedup-dir", type=Path, default=ROOT / "data-deduplication" / "results", help="Private deduplication results folder.")
    p.add_argument("--out", type=Path, required=True)
    a=p.parse_args()
    if a.out.exists():raise ValueError("Choose a new result folder to preserve review work.")
    records, meta, patterns = prepare(a.splits, a.compare, a.clean_dir, a.dedup_dir)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.out.parent) as tmp:
        stage=Path(tmp)/"results";stage.mkdir(mode=0o700)
        samples={}
        for split in SPLITS:
            rows=[r for r in records if r["split"]==split]
            size=math.ceil(.05*len(rows))
            samples[split]=set(random.Random(SEED + ":" + split).sample([r["pos"] for r in rows],size))
            reviewer(stage/(split+"-review.html"),split,rows,samples[split],patterns,meta["digests"][split])
        (stage/"check-results.md").write_text(report(records,meta,samples,a.compare))
        stage.rename(a.out)


if __name__=="__main__":
    main()
