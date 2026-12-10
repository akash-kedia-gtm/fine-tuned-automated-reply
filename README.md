# Teaching Qwen to reply to my emails

Sometimes a one-line confirmation is all an email needs. Other times I need to ask a follow-up question. I want to see how well a model can learn those choices from my correspondence and write replies that sound like me.

I’m preparing my email archive to fine-tune Qwen3.5-4B for automated replies. Each example keeps the incoming message alongside my answer, so the model gets the context behind the response.

[See the cleaning steps and an example email pair](data-cleaning/steps.md).

[See how exact, fuzzy, and meaning matches are reviewed](data-deduplication/steps.md).

[See the campaign split for training, validation, and testing](data-splitting/steps.md).

[See the final checks, findings, and 38-email human review sample](final-check/README.md).
