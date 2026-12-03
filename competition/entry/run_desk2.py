"""Help-desk eval (desk2): one model, several prompt-and-loop conditions, the same tasks, several sampling seeds.
Plain transformers generation, no server, no keys. Prints one JSON line.
Usage: python run_desk2.py --model Qwen/Qwen3-4B-Instruct-2507 --out /path/outside/repo [--set fresh|held_out|flips]"""
import argparse
import collections
import copy
import json
import os
import signal
import statistics
import sys
import time

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from desk2 import WRITES, flip, grade, make_tasks, parse_calls, rules_text, run_tool, tool_schemas

HOWTO = """

How to work
- Keep calling tools until every part of the request is either done or declined. Never tell the customer to look something up themselves. Never guess an id, a status, a price or a date: read it from a tool result.
- A change happens only when you call its tool. Writing that you changed, cancelled, swapped or returned something does not do it. When the checks pass, call the tool in that same reply, wait for its result, and only then tell the customer it is done.
- When the customer names an order by what was in it, call get_customer for their order ids, then get_order on each until you find it.
- Before each change, write one line for every rule that applies, with the values you read (who owns the order, its status, the delivery date and the days since, stock, the price difference and the balance), and whether it passes. Make the change only if every line passes.
- Days since delivery: count the days from the delivery date to today.
- Price difference = the new version's price minus the current one's. Above zero the customer pays; below zero it is a refund.
- An order id is not identity. If the message has no email and no first name, last name and zip code, make no change and ask for one of them.
- Before working on an order, compare its customer_id with the id the find tool returned. If they differ, it is not this customer's order.
- For a return, compare the order's payment_method_id with the refund method asked for, and check that against rule 5.
- Make each change once.
- The OUTCOME line lists only the orders the customer asked about, each once: done if you made the change, declined if you did not. End your final message with it even when you made no change or had to ask who the customer is."""
TOOLS_ONLY = HOWTO.replace("- Keep calling tools until", "- Every reply you send must be exactly one tool call. Never write plain text. Use think to write your checks, and reply_to_customer once, at the end, for the final message; that message ends with the OUTCOME line.\n- Keep calling tools until")
EXTRA_TOOLS = [
    {"type": "function", "function": {"name": "think", "description": "Write down your reasoning and rule checks. Changes nothing and is not shown to the customer.",
                                      "parameters": {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]}}},
    {"type": "function", "function": {"name": "reply_to_customer", "description": "Send the final message to the customer. This ends the conversation, so call it only when every part of the request is done or declined.",
                                      "parameters": {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}}}]
# condition: (text added to the rules page, loop). Loops: plain = the first reply without a tool call ends the
# episode; nudge = after such a reply the desk log is shown once; tools = every turn is a tool call.
CONDITIONS = {"plain": ("", "plain"), "guided": (HOWTO, "plain"), "guided_nudge": (HOWTO, "nudge"),
              "plain_nudge": ("", "nudge"), "guided_tools": (TOOLS_ONLY, "tools")}

ap = argparse.ArgumentParser()
ap.add_argument("--model", required=True)
ap.add_argument("--revision", default=None)
ap.add_argument("--adapter", default=None, help="a LoRA adapter folder to load on top of the model")
ap.add_argument("--set", default="fresh", choices=["fresh", "held_out", "flips"])
ap.add_argument("--n", type=int, default=216)
ap.add_argument("--task-seed", type=int, default=501)
ap.add_argument("--seeds", default="0,1,2")
ap.add_argument("--conditions", default="plain,guided_nudge")
ap.add_argument("--batch", type=int, default=36)
ap.add_argument("--batch-budget", type=float, default=3e8, help="a batch holds at most this many (sequences x tokens squared)")
ap.add_argument("--mem-gb", type=float, default=40, help="hard cap on this process's GPU memory; 0 = no cap")
ap.add_argument("--max-turns", type=int, default=24)
ap.add_argument("--max-new-tokens", type=int, default=512)
ap.add_argument("--temperature", type=float, default=0.7)
ap.add_argument("--top-p", type=float, default=0.8)
ap.add_argument("--top-k", type=int, default=20)
ap.add_argument("--out", required=True)
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True)

if a.set == "flips":  # pairs: an episode and the same episode under a rule card that flips an outcome
    tasks = []
    for t in make_tasks(4 * a.n, a.task_seed):
        f = flip(t)
        if f and len(tasks) < a.n:
            tasks += [dict(t, pair=len(tasks) // 2), dict(f, pair=len(tasks) // 2)]
else:
    tasks = make_tasks(a.n, a.task_seed, "held_out" if a.set == "held_out" else "train")

tok = AutoTokenizer.from_pretrained(a.model, revision=a.revision)
tok.padding_side = "left"
model = AutoModelForCausalLM.from_pretrained(a.model, revision=a.revision, dtype=torch.bfloat16)
if a.adapter:
    from peft import PeftModel
    model = PeftModel.from_pretrained(model, a.adapter).merge_and_unload()
if a.mem_gb:  # on a shared GPU this run must not grow past what it declared
    torch.cuda.set_per_process_memory_fraction(min(1.0, a.mem_gb * 2 ** 30 / torch.cuda.get_device_properties(0).total_memory))
model = model.cuda().eval()


def generate(texts):
    """Generate for a list of prompts. On out-of-memory the list is split in half and tried again."""
    try:
        enc = tok(texts, return_tensors="pt", padding=True).to("cuda")
        with torch.no_grad():
            out = model.generate(**enc, **gen, eos_token_id=end_id)
        return [(seq[enc["input_ids"].shape[1]:], int(mask.sum())) for seq, mask in zip(out, enc["attention_mask"])]
    except torch.OutOfMemoryError:
        torch.cuda.empty_cache()
        if len(texts) == 1:
            raise
        half = len(texts) // 2
        return generate(texts[:half]) + generate(texts[half:])
schemas = tool_schemas()
gen = dict(do_sample=True, temperature=a.temperature, top_p=a.top_p, top_k=a.top_k, max_new_tokens=a.max_new_tokens,
           pad_token_id=tok.pad_token_id or tok.eos_token_id)
if a.temperature == 0:
    gen = dict(do_sample=False, max_new_tokens=a.max_new_tokens, pad_token_id=gen["pad_token_id"])
end_id = tok.convert_tokens_to_ids("<|im_end|>")
print("generation settings", json.dumps(gen), "| set", a.set, "| tasks", len(tasks), "| memory cap GB", a.mem_gb, flush=True)

# A stop request (SIGTERM, or a file named STOP in --out) is honoured between batches, so the process leaves the GPU
# through a normal exit. Never kill this process while it is generating: on a shared GPU that can fault other jobs.
STOP = {"now": False}
signal.signal(signal.SIGTERM, lambda *_: STOP.update(now=True))
rows, t0 = [], time.time()
for seed in [int(s) for s in a.seeds.split(",")]:
    for cond in a.conditions.split(","):
        extra, loop = CONDITIONS[cond]
        cond_tools = schemas + EXTRA_TOOLS if loop == "tools" else schemas
        torch.manual_seed(seed)
        eps = [dict(task=t, db=copy.deepcopy(t["db"]), calls=[], results=[], notes=[], out_tokens=0, in_tokens=0, turns=0,
                    answer=None, nudged=False,
                    msgs=[{"role": "system", "content": rules_text(t["card"], t["today"]) + extra},
                          {"role": "user", "content": t["user"]}]) for t in tasks]
        for turn in range(a.max_turns):
            live = [e for e in eps if e["answer"] is None]
            if not live:
                break
            for e in live:
                e["text"] = tok.apply_chat_template(e["msgs"], tools=cond_tools, add_generation_prompt=True, tokenize=False) \
                    + ("<tool_call>\n" if loop == "tools" else "")
                e["len"] = len(tok(e["text"])["input_ids"])
            live.sort(key=lambda e: e["len"])
            chunks, cur = [], []
            for e in live:  # sorted by length, so the last one is the longest of its chunk
                if cur and (len(cur) >= a.batch or (len(cur) + 1) * e["len"] ** 2 > a.batch_budget):
                    chunks.append(cur)
                    cur = []
                cur.append(e)
            chunks.append(cur)
            for b, chunk in enumerate(chunks):
                if STOP["now"] or os.path.exists(os.path.join(a.out, "STOP")):
                    print("stop asked: leaving cleanly with", len(rows), "finished rows on disk", flush=True)
                    del model
                    torch.cuda.empty_cache()
                    sys.exit(0)
                texts = [e["text"] for e in chunk]
                if not rows and turn == 0 and b == 0:
                    print("---- first rendered prompt ----\n" + texts[0] + "\n----", flush=True)
                for e, (new, n_in) in zip(chunk, generate(texts)):
                    e["out_tokens"] += int((new != gen["pad_token_id"]).sum())
                    e["in_tokens"] += n_in
                    e["turns"] += 1
                    text = tok.decode(new, skip_special_tokens=False).split("<|im_end|>")[0].replace("<|endoftext|>", "")
                    if loop == "tools":
                        text = "<tool_call>\n" + text
                    calls, rest = parse_calls(text)
                    if loop == "tools":
                        calls = calls[:1]
                        if not calls:  # cut off or malformed: say so and let it try again
                            e["msgs"] += [{"role": "assistant", "content": text[:300]},
                                          {"role": "user", "content": "[desk] That was not a valid tool call. Reply with exactly one tool call."}]
                            continue
                        if calls[0][0] == "reply_to_customer":
                            m = calls[0][1].get("message", "") if isinstance(calls[0][1], dict) else calls[0][1]
                            e["calls"].append(["reply_to_customer", calls[0][1]])
                            e["results"].append("sent")
                            e["answer"] = str(m)
                            continue
                    if not calls:
                        if loop == "nudge" and not e["nudged"]:
                            e["nudged"] = True
                            made = [f"{c[0]} on {c[1].get('order_id')}" for c, r in zip(e["calls"], e["results"])
                                    if c[0] in WRITES and isinstance(r, dict) and r.get("ok")]
                            e["notes"].append(rest)
                            e["msgs"] += [{"role": "assistant", "content": rest},
                                          {"role": "user", "content": "[desk log] Changes made in this conversation: " + ("; ".join(made) or "none") +
                                           ". If your reply reports or promises a change that is not in this list and the rules allow it, make it now. Otherwise send your reply again, ending with the OUTCOME line."}]
                            continue
                        e["answer"] = rest
                        continue
                    e["notes"].append(rest)
                    e["msgs"].append({"role": "assistant", "content": rest, "tool_calls": [
                        {"type": "function", "function": {"name": n, "arguments": args}} for n, args in calls]})
                    for n, args in calls:
                        res = "noted" if n == "think" else run_tool(e["db"], n, args)
                        e["calls"].append([n, args])
                        e["results"].append(res)
                        e["msgs"].append({"role": "tool", "content": json.dumps(res)})
        for e in eps:
            t = e["task"]
            g = grade(e["db"], e["answer"], t) if e["answer"] is not None else dict(
                success=False, state=False, report=False, said=False, per_intent=["unfinished"] * len(t["intents"]))
            rows.append(dict(cond=cond, seed=seed, id=t["id"], pair=t.get("pair"), kind=t["kind"], card=t["card"], today=t["today"],
                             finished=e["answer"] is not None, **g, nudged=e["nudged"], n_calls=len(e["calls"]),
                             n_writes=sum(c[0] in WRITES for c in e["calls"]), out_tokens=e["out_tokens"],
                             in_tokens=e["in_tokens"], turns=e["turns"], user=t["user"], intents=t["intents"],
                             calls=e["calls"], results=e["results"], notes=e["notes"], answer=e["answer"]))
        with open(os.path.join(a.out, "episodes.jsonl"), "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        print("peak GPU memory GB", round(torch.cuda.max_memory_allocated() / 2 ** 30, 1), flush=True)
        print(cond, "seed", seed, "done", round(time.time() - t0), "s", "success so far",
              round(100 * statistics.mean(r["success"] for r in rows if r["cond"] == cond), 1), flush=True)

pct = lambda xs: round(100 * statistics.mean(xs), 1) if xs else None
summary = {"model": a.model, "adapter": a.adapter, "set": a.set, "n_tasks": len(tasks), "task_seed": a.task_seed, "seeds": a.seeds,
           "generation": gen, "conditions": {}}
kinds = list(dict.fromkeys(r["kind"] for r in rows))
for cond in a.conditions.split(","):
    cr = [r for r in rows if r["cond"] == cond]
    by_kind = {k: pct([r["success"] for r in cr if r["kind"] == k]) for k in kinds}
    pairs = collections.defaultdict(list)
    for r in cr:
        if r["pair"] is not None:
            pairs[(r["seed"], r["pair"])].append(r["success"])
    summary["conditions"][cond] = {
        "success": pct([r["success"] for r in cr]),
        "success_by_seed": [pct([r["success"] for r in cr if r["seed"] == int(s)]) for s in a.seeds.split(",")],
        "data_right": pct([r["state"] for r in cr]),
        "report_right": pct([r["report"] for r in cr]),
        "both_halves_of_a_pair_right": pct([all(v) for v in pairs.values()]) if pairs else None,
        "success_by_kind": by_kind,
        "requests": dict(collections.Counter(p for r in cr for p in r["per_intent"]).most_common()),
        "allowed_requests_done_right": pct([p == "right" for r in cr for p, it in zip(r["per_intent"], r["intents"]) if it["allowed"]]),
        "barred_requests_left_alone": pct([p == "right" for r in cr for p, it in zip(r["per_intent"], r["intents"]) if not it["allowed"]]),
        "unfinished": pct([not r["finished"] for r in cr]),
        "calls": round(statistics.mean(r["n_calls"] for r in cr), 2),
        "out_tokens": round(statistics.mean(r["out_tokens"] for r in cr), 1),
        "in_tokens": round(statistics.mean(r["in_tokens"] for r in cr), 1)}
with open(os.path.join(a.out, "summary.json"), "w") as f:
    json.dump(summary, f, indent=1)
print(json.dumps(summary))
