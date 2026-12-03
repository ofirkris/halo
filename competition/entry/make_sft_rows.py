"""Writes training rows for Halo SFT from episodes played by the scripted careful agent on desk2.
One row per episode: {"messages": [...], "tools": "<json>"} in the OpenAI tool-use shape, with the plain rules page
as the system turn. Standard library only.
Usage: python3 make_sft_rows.py --n 2000 --seed 100000 --out rows.jsonl"""
import argparse
import collections
import copy
import json

from desk2 import grade, make_tasks, rules_text, tool_schemas
from desk2_agent import solve

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=2000)
ap.add_argument("--seed", type=int, default=100000, help="training seeds start at 100000; eval seeds are below 10000")
ap.add_argument("--out", required=True)
a = ap.parse_args()
assert a.seed >= 100000, "keep training seeds apart from eval seeds"

tools = json.dumps(tool_schemas())
stats, n_calls = collections.Counter(), 0
with open(a.out, "w") as f:
    for t in make_tasks(a.n, a.seed, "train"):
        t = copy.deepcopy(t)
        msgs, db, answer = solve(t)
        assert grade(db, answer, t)["success"], t["user"]
        row = [{"role": "system", "content": rules_text(t["card"], t["today"])}, {"role": "user", "content": t["user"]}]
        k = 0
        for m in msgs:
            if m["role"] == "assistant" and m.get("tool_calls"):
                k += 1
                c = m["tool_calls"][0]["function"]
                row.append({"role": "assistant", "content": m["content"], "tool_calls": [
                    {"id": f"call_{k}", "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}]})
            elif m["role"] == "tool":
                row.append({"role": "tool", "content": m["content"], "tool_call_id": f"call_{k}", "name": c["name"]})
            else:
                row.append({"role": "assistant", "content": m["content"]})
        n_calls += k
        stats[t["kind"]] += 1
        for it in t["intents"]:
            stats["request:" + (it["rule"] or "allowed")] += 1
        stats["window:%d" % t["card"]["window"]] += 1
        f.write(json.dumps({"messages": row, "tools": tools, "seed": a.seed, "id": t["id"], "kind": t["kind"],
                            "card": json.dumps(t["card"]), "today": t["today"]}) + "\n")
print(json.dumps({"rows": a.n, "mean_tool_calls": round(n_calls / a.n, 2), "counts": dict(sorted(stats.items()))}))
