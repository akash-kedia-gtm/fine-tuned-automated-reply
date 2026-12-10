"""Create a public, invented mail export and a separate answer key for replay tests."""

import argparse
import csv
import html
import json
import random
from copy import deepcopy
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLAN = HERE.parent / "data-splitting/campaign_plan.csv"
SEED = 43167
SYSTEM = (
    "Draft email replies as Akash using the provided context.\n\n"
    "Do not invent facts or make unauthorised commitments.\n\nReturn only the reply."
)
SPLITS = ("train", "validation", "test")
# Synthetic design, before sampling. Every internal exchange will be kept.
DESIGN = {
    "Prospect": (390, 66, 84),
    "Existing customer": (374, 60, 78),
    "Internal teammate": (62, 8, 8),
}
QUOTAS = {
    "Prospect": (290, 36, 36),
    "Existing customer": (240, 30, 30),
    "Internal teammate": (62, 8, 8),
}
GIVEN = (
    "Mara Ansel Iona Devin Rhea Ellis Zora Cato Nila Kiran Remy Oren Anya Ewan Leni Theo".split()
)
FAMILY = "Hazelcroft Fenvale Brookridge Larkvale Oakmere Lindenby Ashwick Fernhill".split()
ALIASES = (
    "Nora Rowan Mira Ravi Quinn Sasha Erin Jules Isha Leo Tara Evan Maya Zain Lena Arlo".split()
)
NAME_MAP = {f"{first} {FAMILY[i % len(FAMILY)]}": ALIASES[i] for i, first in enumerate(GIVEN)}
PREFIX = (
    "Alder Amber Ash Aspen Birch Blue Briar Brook Cedar Clay Cloud Copper Coral Cove Dawn Drift "
    "Elm Fern Flint Frost Gale Glass Gold Hazel Ivy Jade Lake Lark Linden Maple Moss North Oak "
    "Ochre Pine Reed River Sable Sage Slate Willow"
).split()
SUFFIX = (
    "Archive Atelier Audio Beam Books Bridge Build Cargo Cart Circuit Clay Coast Craft Design "
    "Field Fleet Forge Foundry Frame Freight Gear Goods Grove Guild Hatch Ink Light Loom Mill "
    "Paper Press Ridge Signal Studio Supply Tile Trail Works Yard"
).split()
SIG = "Sent from my iPhone"
PROPOSALS = (
    "Would a 15-minute call work?",
    "Would a 20-minute review help?",
    "Could we set aside 25 minutes?",
)
PROMISES = (
    "I guarantee a reply within 12 hours.",
    "I promise a decision within 48 hours.",
    "I guarantee approval within 72 hours.",
)


def read_table(path, delimiter="\t"):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter=delimiter))


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def wrap(user, reply):
    return {
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": pack(user)},
            {"role": "assistant", "content": reply},
        ]
    }


def make_cases():
    rng = random.Random(SEED)
    campaigns = {r["campaign"]: r for r in read_table(HERE / "campaigns.tsv")}
    plan = {r["campaign"]: r["split"] for r in read_table(PLAN, ",")}
    if campaigns.keys() != plan.keys():
        raise ValueError("Campaign briefs must cover the campaign split plan exactly.")
    situations = read_table(HERE / "situations.tsv")
    conditions = read_table(HERE / "conditions.tsv")
    # Reserve entire dialogue families for each split, alongside the held-out campaigns.
    family_split = {}
    for audience in DESIGN:
        pool = [s for s in situations if s["audience"] == audience]
        for i, scenario in enumerate(pool):
            family_split[audience, scenario["stage"]] = (
                "train" if i < len(pool) - 8 else "validation" if i % 2 == 0 else "test"
            )
    paraphrases = {(r["audience"], r["stage"]): r for r in read_table(HERE / "paraphrases.tsv")}
    companies = [f"{a} {b}" for a in PREFIX for b in SUFFIX]
    rng.shuffle(companies)
    cases = []
    remaining_conditions = {}
    for audience, counts in DESIGN.items():
        for split, count in zip(SPLITS, counts, strict=True):
            combinations = [
                (campaigns[c], s)
                for c in plan
                if plan[c] == split
                for s in situations
                if s["audience"] == audience and family_split[audience, s["stage"]] == split
            ]
            ordered = []
            while len(ordered) < count:
                rng.shuffle(combinations)
                ordered.extend(combinations)
            for campaign, situation in ordered[:count]:
                company = companies.pop()
                alias = rng.choice(ALIASES)
                facts = dict(campaign, company=company)
                body = (situation["incoming_open"] + " " + situation["incoming_ask"]).format(
                    **facts
                )
                reply = (situation["reply_open"] + " " + situation["reply_next"]).format(**facts)
                user = {
                    "recipient": {"name": alias, "relationship": audience},
                    "incoming_email": {"subject": f"{company} / {campaign['topic']}", "body": body},
                    "conversation_summary": f"{company}: {situation['context']}",
                    "business_facts": [
                        f"The point of contact for {campaign['topic']} is {campaign['owner']}.",
                        f"Evidence available for this discussion: {campaign['evidence']}.",
                        f"The agreed check is whether {campaign['passes']}.",
                        campaign["caution"].capitalize() + ".",
                    ],
                    "campaign_context": {
                        "campaign": campaign["campaign"],
                        "objective": f"Evaluate {campaign['topic']} for {company}.",
                        "stage": situation["stage"],
                    },
                }
                alt = paraphrases.get((audience, situation["stage"]))
                alternate = (
                    None
                    if alt is None
                    else tuple(alt[k].format(**facts) for k in ("incoming", "reply"))
                )
                # Vary the information available when Akash drafts a reply.
                # A repeated brief gets a different operational condition before cycling.
                key = (campaign["campaign"], audience, situation["stage"])
                if key not in remaining_conditions or not remaining_conditions[key]:
                    choices = [None, *conditions]
                    rng.shuffle(choices)
                    remaining_conditions[key] = choices
                condition = remaining_conditions[key].pop()
                if condition:
                    user["incoming_email"]["body"] += " " + condition["incoming"]
                    reply += " " + condition["reply"]
                    if alternate:
                        alternate = (
                            condition["incoming"] + " " + alternate[0],
                            condition["reply"] + " " + alternate[1],
                        )
                cases.append((user, reply, alternate))
    rng.shuffle(cases)
    return cases


def generate(destination):
    rng = random.Random(SEED + 1)
    cases = make_cases()
    eligible = [i for i, (_, _, alt) in enumerate(cases) if alt]
    meaning = set(rng.sample(eligible, 80))
    rest = [i for i in range(len(cases)) if i not in meaning]
    rng.shuffle(rest)
    fuzzy, exact, check = set(rest[:158]), set(rest[158:290]), rest[290:520]
    checks = {i: (PROMISES if j % 2 else PROPOSALS)[j % 3] for j, i in enumerate(check)}
    repeated_cases = meaning | fuzzy | exact
    planned = []
    for i, (user, reply, alt) in enumerate(cases):
        weight = rng.random()
        base_reply = reply + (" " + checks[i] if i in checks else "")
        planned.append((weight, i, "original", user, base_reply))
        if i not in repeated_cases:
            continue
        u = deepcopy(user)
        if i in meaning:
            kind = "meaning"
            u["incoming_email"]["body"], reply = alt
        elif i in fuzzy:
            kind = "fuzzy"
            u["incoming_email"]["body"] = "Quick one. " + u["incoming_email"]["body"]
            reply = "Thanks. " + reply
        else:
            kind = "exact"
        planned.append((weight + rng.uniform(0.01, 0.45), i, kind, u, reply))
    planned.sort(key=lambda row: row[0])
    count = len(planned)
    malformed, noisy, names = (set(rng.sample(range(count), n)) for n in (656, 292, 314))
    # Exercise HTML parsing on a small deterministic slice, independently of the article's counts.
    html_rows = set(rng.sample(range(count), 48))
    inverses = {v: k for k, v in NAME_MAP.items()}
    destination.mkdir(parents=True, exist_ok=False)
    with (
        (destination / "raw-export.txt").open("w", encoding="utf-8", newline="\n") as out,
        (destination / "fixture-key.csv").open("w", encoding="utf-8", newline="") as key,
    ):
        writer = csv.writer(key, lineterminator="\n")
        writer.writerow(
            [
                "row",
                "case",
                "version",
                "json_defect",
                "mail_tail",
                "name_variant",
                "html_body",
                "timing_flag",
            ]
        )
        for n, (_, case, kind, user, reply) in enumerate(planned):
            u = deepcopy(user)
            name = u["recipient"]["name"]
            if n in names:
                name = inverses[name]
                u["recipient"]["name"] = name
            body = u["incoming_email"]["body"]
            # Recoverable post-cleaning identity and greeting stay stable across a case's variants.
            greeting = ("Hi", "Hi", "Hey", "Hello", "")[case % 5]
            if greeting:
                reply = f"{greeting} {name},\n\n{reply}"
            if n in noisy:
                reply += "\n\n" + (SIG if n % 2 else "> " + body)
            if n in html_rows:
                u["incoming_email"]["body"] = "<p>" + html.escape(body) + "</p>"
            text = pack(wrap(u, reply))
            if n in malformed:
                text = text[:-1] + ",}"
            out.write(text + "\n")
            writer.writerow(
                [
                    n + 1,
                    case + 1,
                    kind,
                    int(n in malformed),
                    int(n in noisy),
                    int(n in names),
                    int(n in html_rows),
                    int(case in checks),
                ]
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "destination", type=Path, help="A new directory for the raw export and test answer key."
    )
    generate(parser.parse_args().destination)
