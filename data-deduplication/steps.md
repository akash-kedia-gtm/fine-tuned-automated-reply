# Email deduplication in three passes

These results belong to the original 740-pair input. See the [separate 1,500-pair synthetic run](../synthetic-replay/steps.md) for the article scenario.

Each training example pairs an incoming email with its reply. Two exchanges can cover the same topic and still teach the model different answers.

```mermaid
flowchart LR
    A["Exact copies<br/>pandas"] --> B["Similar wording<br/>RapidFuzz"]
    B --> C["Similar meaning<br/>SemHash"]
    C --> D["Review flagged pairs"]
```

| Pass | What the tool compares | Result for 740 exchanges |
| --- | --- | --- |
| **1 · Exact** | **pandas** checks the email, reply, and business context together after normalizing spacing and known fictional recipient names in greetings, sign-offs, and the recipient field. It keeps the first copy. | 0 copies removed |
| **2 · Fuzzy** | **RapidFuzz** scores the wording of the incoming messages and replies separately. Both scores must reach 85/100. | 0 pairs flagged |
| **3 · Meaning** | **SemHash** compares local multilingual embeddings. Both the incoming messages and replies must reach 0.45 cosine similarity to enter review. | 74 pairs flagged across 113 exchanges |

## One fictional example

| Exchange | Incoming email | Reply |
| --- | --- | --- |
| A | Can we move our Tuesday demo to Thursday? | Thursday works for me. I'll update the calendar invite. |
| B | Could we reschedule Tuesday's demo for Thursday? | Thursday is fine. I'll send a revised invitation. |

**pandas** keeps both. **RapidFuzz** scores the requests 71.9/100 and the replies 63.5/100, below the wording cutoff. **SemHash** scores them 0.810 and 0.606, so the pair reaches review. If both records describe the same appointment and commitment, a reviewer can keep one. If the surrounding context changes the answer, keep both.

## Review outcome

Both similarity passes checked all 273,430 pairings. The automated run retained all 740 exchanges. The [74 flagged comparisons](flagged-comparisons.csv) are sorted by the lower of the two meaning scores. Nine reached 0.55 on both sides.

**Walkthrough assumption.** Assume a person checked all 74 comparisons. The saved review queue still marks them pending, so the final count after human review is unknown.

[Deduplication script](deduplicate.py) · [Tested package versions](requirements.txt)
