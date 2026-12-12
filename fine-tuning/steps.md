# Fine-tuning Qwen3.5-4B for email replies

I started with Qwen3.5-4B and used LoRA to teach it how I reply to emails. Each example paired the incoming email and business context with the reply I wanted the model to write.

| Step | What I did |
| --- | --- |
| **1 · Train** | I ran Unsloth Studio on a JarvisLabs NVIDIA A30 (24 GB). I used LoRA with rank 16 and uploaded `train.jsonl`. LoRA kept the base weights fixed and learned the changes in a small adapter. |
| **2 · Merge** | I selected the trained checkpoint in Unsloth and exported a 16-bit merged model. This combined the base model and adapter into one model on JarvisLabs. |
| **3 · Export for Mac** | From the same checkpoint, I chose **GGUF / Llama.cpp**, selected **Q4_K_M**, and pushed the export to my private Hugging Face repository. |

## Use the model

For text replies, download **`Qwen3.5-4B.Q4_K_M.gguf` (2.82 GB)** from the export below. In Unsloth on the Mac, open the chat model picker and select the folder containing the download. The file runs locally, so JarvisLabs can stay paused.

[Download from the verified export](https://huggingface.co/akashkedia/akash-auto-reply/tree/4a8060f4d850ed518551841cef5f57064815a8ba) · [Project overview](../README.md)
