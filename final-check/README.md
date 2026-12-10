# Final check before training

The approval below belongs to the original experiment. The separate [synthetic dataset review](../synthetic-replay/data/reports/human-review.csv) is pending.

All **740 email exchanges** passed the system prompt, message order, and input schema checks. **Akash confirmed approval of all 38 sampled exchanges on 10 December 2026** (30 training, 4 validation, and 4 test). The random sample was drawn before filtering on flags, so it includes flagged and unflagged examples.

| Split | Checked | Number or unit flag | Relative time flag | Length flag | Human sample |
| --- | ---: | ---: | ---: | ---: | ---: |
| Training | 592 | 245 | 13 | 16 | 30 |
| Validation | 74 | 22 | 0 | 0 | 4 |
| Test | 74 | 41 | 1 | 2 | 4 |

### What the checks found

- **Facts and length.** Across the three splits, 316 replies mentioned a number, unit, or time that the script could not match to the input. In 110, the only unmatched wording was “one.” Eighteen replies exceeded the saved 106-word upper bound. Across these overlapping flags, 322 distinct replies triggered at least one check.
- **Language and leakage.** All 740 incoming emails and replies were classified as predominantly English. There were zero exact duplicate exchanges, and all 74 previously flagged meaning matches stayed within their assigned splits.
- **Coverage limits.** The configured sensitive-text patterns returned zero flags. The private rules contained no company-specific confidential terms or banned phrases. Production input compatibility still needs a real payload.

### Human review record

The scorecard records the overall approval for each sampled exchange. Individual ratings and notes were not supplied with the sign-off.

### Reopen a sampled exchange

1. Download [the offline review form](human-review.html) using GitHub’s **Download raw file** button. Open the saved HTML in your browser.
2. Choose the original `train.jsonl`, `validation.jsonl`, or `test.jsonl` from your private split folder. The page reads the selected file on your device and displays the sampled exchanges. Line numbers refer to the original file order.
3. For each exchange, mark whether the facts are supported, whether it sounds like Akash, and whether you would send it. Export your private decisions before switching files. Use the test sample for data-quality review only.

[View the 38 approved scorecard entries](human-review.csv) · [See the process and code](steps.md)
