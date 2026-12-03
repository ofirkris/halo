"""Writes "keep" rows for Halo SFT: the base model's own answers to public everyday instructions (Dolly 15k), so a
tuned model keeps answering ordinary requests the way the base model does. No desk, no tools, no keys.
Only answers the model finished inside the token limit are kept. Rows carry an empty tool list, so they can be
appended to the desk rows in one file.
Usage: python make_keep_rows.py --model Qwen/Qwen3-4B-Instruct-2507 --n 640 --out /path/keep_rows.jsonl"""
import argparse
import json
import random

import torch
from datasets import load_dataset
from transformers import AutoModelForCausalLM, AutoTokenizer

ap = argparse.ArgumentParser()
ap.add_argument("--model", required=True)
ap.add_argument("--revision", default=None)
ap.add_argument("--n", type=int, default=640, help="instructions to answer; unfinished answers are dropped")
ap.add_argument("--seed", type=int, default=600000)
ap.add_argument("--batch", type=int, default=32)
ap.add_argument("--max-new-tokens", type=int, default=512)
ap.add_argument("--max-prompt-chars", type=int, default=1500)
ap.add_argument("--out", required=True)
a = ap.parse_args()

rows = [r for r in load_dataset("databricks/databricks-dolly-15k", split="train")
        if len(r["instruction"]) + len(r["context"]) <= a.max_prompt_chars]
prompts = [r["instruction"] + ("\n\n" + r["context"] if r["context"] else "") for r in random.Random(a.seed).sample(rows, a.n)]

tok = AutoTokenizer.from_pretrained(a.model, revision=a.revision)
tok.padding_side = "left"
model = AutoModelForCausalLM.from_pretrained(a.model, revision=a.revision, dtype=torch.bfloat16).cuda().eval()
end_id = tok.convert_tokens_to_ids("<|im_end|>")
texts = [tok.apply_chat_template([{"role": "user", "content": p}], add_generation_prompt=True, tokenize=False) for p in prompts]
order = sorted(range(len(prompts)), key=lambda i: len(texts[i]))
torch.manual_seed(a.seed)
kept = 0
with open(a.out, "w") as f:
    for at in range(0, len(order), a.batch):
        chunk = order[at:at + a.batch]
        enc = tok([texts[i] for i in chunk], return_tensors="pt", padding=True).to("cuda")
        with torch.no_grad():
            out = model.generate(**enc, do_sample=True, temperature=0.7, top_p=0.8, top_k=20, max_new_tokens=a.max_new_tokens,
                                 pad_token_id=tok.pad_token_id or tok.eos_token_id, eos_token_id=end_id)
        for i, seq in zip(chunk, out):
            new = seq[enc["input_ids"].shape[1]:]
            reply = tok.decode(new, skip_special_tokens=False).split("<|im_end|>")[0].replace("<|endoftext|>", "").strip()
            if end_id in new.tolist() and reply:
                kept += 1
                f.write(json.dumps({"messages": [{"role": "user", "content": prompts[i]}, {"role": "assistant", "content": reply}],
                                    "tools": "[]", "desk": "keep", "seed": a.seed, "id": i}) + "\n")
print(json.dumps({"asked": a.n, "kept": kept, "source": "databricks/databricks-dolly-15k"}))
