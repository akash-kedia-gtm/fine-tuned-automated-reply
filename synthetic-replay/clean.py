"""Clean the controlled export. Only documented, reversible fixture repairs are applied."""

import json
import re
import sys
from collections import Counter
from importlib.util import find_spec

import pandas as pd
from bs4 import BeautifulSoup
from generate import HERE, NAME_MAP, SYSTEM, pack, wrap
from presidio_analyzer import (
    AnalyzerEngine,
    PatternRecognizer,
    RecognizerRegistry,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import SpacyNlpEngine
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig

sys.path.insert(0, str(HERE.parent / "data-cleaning"))
from clean_dataset import HARD, assign, fields, strict_json, unpack

RULES = {"system_prompt": SYSTEM, "retain_names": ["Akash"]}
SIGNATURE = re.compile(r"\n\nSent from my iPhone\Z")
QUOTED = re.compile(r"\n\n> ([^\n]+)\Z")
DURATION = re.compile(r"\b(\d+)[ -](minute|hour)s?\b", re.IGNORECASE)
PROPOSAL = re.compile(
    r"^(?:Would a \d+-minute (?:call work|review help)|Could we set aside \d+ minutes)\?$"
)
UNSUPPORTED = re.compile(
    r"^I (?:guarantee|promise) (?:a reply|a decision|approval) within \d+ hours\.$"
)


class NameCleaner:
    def __init__(self):
        if find_spec("en_core_web_sm") is None:
            raise RuntimeError("Install the pinned English model before the offline replay.")
        nlp = SpacyNlpEngine(models=[{"lang_code": "en", "model_name": "en_core_web_sm"}])
        names = PatternRecognizer(supported_entity="FIXTURE_PERSON", deny_list=list(NAME_MAP))
        self.analyzer = AnalyzerEngine(
            nlp_engine=nlp, registry=RecognizerRegistry(recognizers=[names])
        )
        self.anonymizer = AnonymizerEngine()

    def replace(self, user, reply):
        slots = list(fields(user)) + [(None, reply)]
        # Map Presidio character offsets in a single scan back to the original message fields.
        combined = "\n".join(value for _, value in slots)
        if any(pattern.search(combined) for pattern in HARD.values()):
            raise ValueError("Unexpected sensitive data in the synthetic input.")
        matches = self.analyzer.analyze(text=combined, language="en", entities=["FIXTURE_PERSON"])
        offset = 0
        changed = 0
        for path, value in slots:
            within = [m for m in matches if offset <= m.start < m.end <= offset + len(value)]
            offset += len(value) + 1
            if not within:
                continue
            detected = []
            operators = {}
            start = offset - len(value) - 1
            for m in within:
                name = combined[m.start : m.end]
                label = "PERSON_" + str(m.start)
                operators[label] = OperatorConfig("replace", {"new_value": NAME_MAP[name]})
                detected.append(RecognizerResult(label, m.start - start, m.end - start, m.score))
            result = self.anonymizer.anonymize(
                text=value, analyzer_results=detected, operators=operators
            )
            if path is None:
                reply = result.text
            else:
                assign(user, path, result.text)
            changed += len(detected)
        if changed != len(matches):
            raise ValueError("Unmapped Presidio match across a field boundary.")
        return reply, changed


def clean_row(line, names):
    edits = Counter()
    try:
        strict_json(line)
    except json.JSONDecodeError as exc:
        # Only an invalid trailing comma at the very end of the outer object.
        if not line.endswith(",}") or exc.pos != len(line) - 1:
            raise
        line = line[:-2] + "}"
        edits["json_repaired"] = 1
    record, user = unpack(line.encode(), RULES)
    reply = record["messages"][2]["content"]
    body = user["incoming_email"]["body"]
    if body.startswith("<p>"):
        soup = BeautifulSoup(body, "html.parser")
        if len(soup.contents) != 1 or [t.name for t in soup.find_all()] != ["p"] or soup.p.attrs:
            raise ValueError("Unapproved HTML structure.")
        body = soup.get_text()
        user["incoming_email"]["body"] = body
        edits["html_converted"] = 1
    tail = QUOTED.search(reply)
    if tail and tail[1] == body:
        reply = reply[: tail.start()]
        edits["quote_removed"] = 1
    elif SIGNATURE.search(reply):
        reply = SIGNATURE.sub("", reply)
        edits["signature_removed"] = 1
    reply, count = names.replace(user, reply)
    if count:
        edits["name_rows"] = 1
        edits["name_mentions"] = count
    result = wrap(user, reply)
    unpack(pack(result).encode(), RULES)
    return result, edits


def timing_check(record):
    user = json.loads(record["messages"][1]["content"])
    reply = record["messages"][2]["content"]
    known = {(m[1], m[2].lower()) for _, value in fields(user) for m in DURATION.finditer(value)}
    unknown = [m for m in DURATION.finditer(reply) if (m[1], m[2].lower()) not in known]
    if not unknown:
        return None
    sentence = re.split(r"(?<=[.?!])\s+", reply)[-1]
    if PROPOSAL.fullmatch(sentence):
        return "KEEP", sentence, sentence, "Asks about a duration; no commitment is made."
    if UNSUPPORTED.fullmatch(sentence):
        return "EDIT", sentence, "", "Remove an unapproved timing commitment."
    raise ValueError(f"Unresolved timing flag: {sentence}")


def write_csv(path, rows):
    pd.DataFrame(rows).to_csv(path, index=False, lineterminator="\n")


def apply_decisions(records, sheet):
    for decision in sheet.to_dict("records"):
        record = records[int(decision["row"]) - 1]
        if decision["decision"] == "KEEP":
            continue
        old = decision["old_text"]
        reply = record["messages"][2]["content"]
        if decision["decision"] != "EDIT" or not old or reply.count(old) != 1:
            raise ValueError("Ambiguous or invalid review edit.")
        record["messages"][2]["content"] = reply.replace(old, decision["new_text"]).rstrip()
        unpack(pack(record).encode(), RULES)


def clean_export(source, out):
    names = NameCleaner()
    records, ledger, queue = [], [], []
    totals = Counter()
    review_counts = Counter()
    for n, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        record, edits = clean_row(line, names)
        records.append(record)
        totals.update(edits)
        ledger.append({"row": n, **edits})
        decision = timing_check(record)
        if decision:
            action, old, new, reason = decision
            body = json.loads(record["messages"][1]["content"])["incoming_email"]["body"]
            queue.append(
                {
                    "row": n,
                    "decision": action,
                    "incoming": body,
                    "old_text": old,
                    "new_text": new,
                    "reason": reason,
                    "reviewer": "synthetic fixture policy",
                }
            )
            review_counts[action] += 1
    pd.DataFrame(ledger).fillna(0).astype(int).to_csv(
        out / "cleaning-ledger.csv", index=False, lineterminator="\n"
    )
    write_csv(out / "cleaning-review.csv", queue)
    decisions = pd.read_csv(out / "cleaning-review.csv", keep_default_na=False)
    apply_decisions(records, decisions)
    return records, {
        "checked": len(records),
        **totals,
        "queued": len(queue),
        "decisions": dict(review_counts),
    }
