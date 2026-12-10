# Split by campaign, balance by audience

This audience breakdown is for the original 740-pair input. The [synthetic run](../synthetic-replay/steps.md) reuses this campaign plan with a different dataset and audience mix.

Each of the 36 campaigns belongs to one set. All four audience labels appear in training, validation, and test.

| Set | Purpose | Campaigns | Emails | Existing customers | Other customer contacts | Teammates | Prospects |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Train · 80% | Fine-tune the model | 27 | 592 | 84 | 213 | 233 | 62 |
| Validation · 10% | Choose the model version | 3 | 74 | 9 | 18 | 37 | 10 |
| Test · 10% | Evaluate the selected model once | 6 | 74 | 6 | 32 | 30 | 6 |

1. **Assign whole campaigns.** Python reads the [campaign plan](campaign_plan.csv). For example, all 21 *Meeting Scheduling* exchanges go into test.
2. **Check the boundaries.** The [split script](split_dataset.py) checks that each set contains every audience and that both exchanges in each of the 74 flagged comparisons stay in the same set.
3. **Write the three private JSONL files.** Each file preserves the original order of its assigned records, including the exact prompt and reply. A second run reproduced all three files byte for byte.

The six test prospects span four campaigns. All ten validation prospects come from *Sales Discovery and Evaluation*. Keep that sample size and concentration in mind when interpreting prospect-specific scores.
