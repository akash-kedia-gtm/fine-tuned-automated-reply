# Fine-tuning Qwen3.5-4B to handle email replies

When a prospect replies to an outbound campaign, the right next step could be a direct answer, a follow-up question or simply leaving the conversation there. I’m building a Qwen3.5-4B prototype to draft that reply in my style, using the incoming email and the facts available at the time.

**Current milestone — first model trained and exported.** The public dataset is a reproducible simulation made from fictional sales conversations. We generated 1,500 incoming-email/reply pairs and ran the cleaning, duplicate checks and audience sampling to produce 740 pairs. The source deliberately includes known defects and duplicate variants so anyone can check what the pipeline catches. The counts describe this simulation.

## Trained model

I fine-tuned Qwen3.5-4B with LoRA in Unsloth on a JarvisLabs NVIDIA A30. For text replies on a Mac, the file to download is `Qwen3.5-4B.Q4_K_M.gguf` (2.82 GB). The model repository is private and requires read access.

[Model on Hugging Face](https://huggingface.co/akashkedia/akash-auto-reply) · [Files for this export](https://huggingface.co/akashkedia/akash-auto-reply/tree/4a8060f4d850ed518551841cef5f57064815a8ba) · [Fine-tuning steps](fine-tuning/steps.md)

## What happened to the 1,500 pairs?

| Stage | Measured change | Pairs left |
| --- | --- | ---: |
| Clean the export | Fixed trailing JSON commas in 656 rows, removed 292 signatures or repeated quotes and replaced fictional source names in 314 rows. The review sheet contained 230 timing flags. These counts overlap. | 1,500 |
| Exact match · pandas | Removed 132 copies of the same request, reply and context. | 1,368 |
| Fuzzy match · RapidFuzz | Removed 158 wording variants after comparing both sides of each exchange. | 1,210 |
| Meaning match · SemHash | Removed 80 paraphrases with matching business context and recipient. | 1,130 |
| Balance by audience | Set aside 390 examples to reach the campaign and audience quotas. | 740 |

[Read the steps](synthetic-replay/steps.md) · [Inspect the measured results](synthetic-replay/data/reports/summary.json) · [View the row-level removal log](synthetic-replay/data/reports/removed.csv)

## Training, validation and test files

I wanted the model to see mostly prospects and existing customers, and to leave room in the budget for two fine-tuning runs. Those two audiences account for **662 of 740 pairs (89.5%)**. Each campaign stays in one split. Each JSONL line has a system instruction, a user message with the incoming email and business context, and an assistant reply.

| File | Prospects | Existing customers | Teammates | Total |
| --- | ---: | ---: | ---: | ---: |
| [Training](synthetic-replay/data/splits/train.jsonl) | 290 | 240 | 62 | **592** |
| [Validation](synthetic-replay/data/splits/validation.jsonl) | 36 | 30 | 8 | **74** |
| [Test](synthetic-replay/data/splits/test.jsonl) | 36 | 30 | 8 | **74** |
| **Total** | **362** | **300** | **78** | **740** |

## What still needs checking?

The **38-example human review sample is pending**. All 36 campaigns and all audience-specific dialogue families stay within their assigned splits. The broad SemHash threshold also picks up shared sales language: 915 comparisons across splits cleared 0.45 on both the incoming email and the reply. The highest of those lower scores was 0.6414. These are candidates for inspection. The examples come from authored patterns, so performance on this test set alone cannot establish how well the model handles a real inbox or reproduces my voice.

[Open the 38-example sample](synthetic-replay/data/reports/human-review.csv) · [Inspect the cross-split matches](synthetic-replay/data/reports/cross-split-review.csv)

Next I’ll compare the original Qwen model and the fine-tuned model on the same validation emails, then evaluate the selected model on the held-out test set.

## Earlier 740-pair experiment

The earlier experiment started with a different 740-pair file. All 740 survived automated deduplication, and its own 38-example sample was approved. Its code and reports remain available by stage.

[Cleaning design](data-cleaning/steps.md) · [Deduplication](data-deduplication/steps.md) · [Campaign split](data-splitting/steps.md) · [Final check](final-check/README.md)
