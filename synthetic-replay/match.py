"""Use the original repository's two-sided matching methods on the new corpus."""

import hashlib
import itertools
import json
import os
import re
import sys
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
import numpy as np
import pandas as pd
from clean import RULES, write_csv
from generate import ALIASES, HERE, pack
from model2vec import StaticModel
from rapidfuzz import fuzz, process

sys.path.insert(0, str(HERE.parent / "data-deduplication"))
from deduplicate import comparison_row, meaning_scores

FUZZY = 85
MEANING = 0.45
MODEL_ID = "minishlab/blink-multilingual-64M-int8"
REVISION = "6221f95907a4522e78e9e7663ec65bf86edcffa7"
MODEL_HASHES = {
    "config.json": "829feadfefd9a20c0b23995cbc0d946b49c9b52f055580576d9f305facc55280",
    "tokenizer.json": "ef35c27d219591f17dede1e0c14f4c5b9ccf5240faad4b1bb24bcbf51470b97d",
    "model.safetensors": "728507cfe6788644c6186c18d883c3804468cd14fa317d938a596c12b34df88d",
}


def load_model(directory):
    for filename, digest in MODEL_HASHES.items():
        if hashlib.sha256((directory / filename).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unexpected model file: {filename}")
    return StaticModel.from_pretrained(Path(directory), force_download=False, max_length=None)


def detect(records, model_dir, output):
    frame = pd.DataFrame(
        [comparison_row(pack(r).encode(), n, RULES, set(ALIASES)) for n, r in enumerate(records, 1)]
    )
    exact = frame.duplicated("exact", keep="first")
    unique = frame.loc[~exact].reset_index(drop=True)
    first = unique.set_index("exact")["line"]
    decisions = [
        {
            "removed": int(r.line),
            "kept": int(first[r.exact]),
            "method": "exact",
            "incoming": 100,
            "reply": 100,
            "basis": "Identical normalized exchange and context.",
        }
        for r in frame[exact].itertuples()
    ]
    model = load_model(model_dir)
    lexical, semantic = {}, {}
    for side in ("incoming", "reply"):
        texts = unique[side].tolist()
        lexical[side] = process.cdist(texts, texts, scorer=fuzz.ratio, dtype=np.float32)
        semantic[side] = meaning_scores(texts, model)
    lex = np.minimum(lexical["incoming"], lexical["reply"])
    sem = np.minimum(semantic["incoming"], semantic["reply"])

    # Scores are calculated on all records. Exclude different customers, business facts,
    # campaign stages or numerical details from automated removal in this controlled corpus.
    def context_key(row):
        original = json.loads(records[row.line - 1]["messages"][1]["content"])
        numbers = [sorted(re.findall(r"\b\d+\b", text)) for text in (row.incoming, row.reply)]
        return pack([row.context, original["recipient"], numbers])

    context = [context_key(row) for row in unique.itertuples()]
    alive = set(range(len(unique)))
    stages = {"after_exact": len(alive)}
    ids = unique["line"].tolist()
    review_pairs = []
    for method, matrix, threshold, parts in (
        ("fuzzy", lex, FUZZY, lexical),
        ("meaning", sem, MEANING, semantic),
    ):
        groups = {}
        for index in sorted(alive):
            groups.setdefault(context[index], []).append(index)
        for group in groups.values():
            for i, j in itertools.combinations(group, 2):
                if i not in alive or j not in alive or matrix[i, j] < threshold:
                    continue
                alive.remove(j)
                user = json.loads(records[ids[i] - 1]["messages"][1]["content"])
                row = {
                    "removed": ids[j],
                    "kept": ids[i],
                    "method": method,
                    "incoming": round(float(parts["incoming"][i, j]), 4),
                    "reply": round(float(parts["reply"][i, j]), 4),
                    "basis": "Same recipient, subject, business context and numbers; both sides clear cutoff.",
                }
                decisions.append(row)
                review_pairs.append(
                    {
                        **row,
                        "decision_source": "synthetic policy",
                        "subject": user["incoming_email"]["subject"],
                        "incoming_a": unique.at[i, "raw_in"],
                        "incoming_b": unique.at[j, "raw_in"],
                        "reply_a": unique.at[i, "raw_out"],
                        "reply_b": unique.at[j, "raw_out"],
                    }
                )
        stages["after_" + method] = len(alive)
    write_csv(output / "removed.csv", decisions)
    write_csv(output / "similarity-decisions.csv", review_pairs)
    # All-pairs diagnostic, including hits in different synthetic business situations.
    upper = np.triu(np.ones(lex.shape, dtype=bool), k=1)
    stages.update(
        scored_pairs=int(upper.sum()),
        fuzzy_candidates=int((upper & (lex >= FUZZY)).sum()),
        meaning_candidates=int((upper & (sem >= MEANING)).sum()),
    )
    kept = [ids[i] for i in sorted(alive)]
    return kept, decisions, stages, (ids, lex, sem)


def cross_split_scores(matrices, assignments, records, output):
    ids, lex, sem = matrices
    subset = [i for i, source in enumerate(ids) if source in assignments]
    labels = np.array([assignments[ids[i]] for i in subset])
    cross = np.triu(labels[:, None] != labels[None, :], k=1)
    lexical = lex[np.ix_(subset, subset)]
    semantic = sem[np.ix_(subset, subset)]
    hits = np.argwhere(cross & ((lexical >= FUZZY) | (semantic >= MEANING)))
    # High similarity across different topics is a real limitation of template-generated mail.
    ranked = sorted(hits.tolist(), key=lambda ij: (-float(semantic[tuple(ij)]), ij))
    samples = []
    for a, b in ranked:
        i, j = ids[subset[a]], ids[subset[b]]
        row = {
            "row_a": i,
            "row_b": j,
            "lower_fuzzy": round(float(lexical[a, b]), 3),
            "lower_cosine": round(float(semantic[a, b]), 4),
            "review_status": "PENDING",
        }
        for side, source in (("a", i), ("b", j)):
            msgs = records[source - 1]["messages"]
            user = json.loads(msgs[1]["content"])
            row.update(
                {
                    f"split_{side}": assignments[source],
                    f"subject_{side}": user["incoming_email"]["subject"],
                    f"incoming_{side}": user["incoming_email"]["body"],
                    f"reply_{side}": msgs[2]["content"],
                }
            )
        samples.append(row)
    write_csv(output / "cross-split-review.csv", samples)
    return {
        "cross_split_pairs": int(cross.sum()),
        "cross_split_fuzzy_candidates": int((cross & (lexical >= FUZZY)).sum()),
        "cross_split_meaning_candidates": int((cross & (semantic >= MEANING)).sum()),
        "highest_cross_split_lower_cosine": round(float(semantic[cross].max()), 4),
        "cross_split_meaning_at_090": int((cross & (semantic >= 0.9)).sum()),
    }
