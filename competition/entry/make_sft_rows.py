"""Writes training rows for Halo SFT from episodes played by a desk's scripted careful agent.
One row per episode: {"messages": [...], "tools": "<json>"} in the OpenAI tool-use shape, with the plain rules page
as the system turn. Standard library only.
Usage: python3 make_sft_rows.py --desk store --n 2000 --seed 100000 --out rows.jsonl"""
import argparse
import collections
import copy
import json

import clinic
import clinic_agent
import desk2
import desk2_agent
import factory
import factory_agent
import library
import library_agent

DESKS = {"store": (desk2, desk2_agent), "clinic": (clinic, clinic_agent), "library": (library, library_agent),
         "factory": (factory, factory_agent)}

ap = argparse.ArgumentParser()
ap.add_argument("--desk", default="store", choices=list(DESKS))
ap.add_argument("--n", type=int, default=2000)
ap.add_argument("--seed", type=int, default=100000, help="training seeds start at 100000; eval seeds are below 10000")
ap.add_argument("--out", required=True)
a = ap.parse_args()
assert a.seed >= 100000, "keep training seeds apart from eval seeds"
desk, agent = DESKS[a.desk]

task_tools = getattr(desk, "task_tools", None) or (lambda task, fixed=desk.tool_schemas(): fixed)
stats, n_calls, longest = collections.Counter(), 0, 0
with open(a.out, "w") as f:
    for t in desk.make_tasks(a.n, a.seed, "train"):
        t = copy.deepcopy(t)
        msgs, db, answer = agent.solve(t)
        assert desk.grade(db, answer, t)["success"], t["user"]
        tools = json.dumps(task_tools(t))
        row = [{"role": "system", "content": desk.rules_text(t["card"], t["today"])}, {"role": "user", "content": t["user"]}]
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
        for field, value in t["card"].items():
            if not isinstance(value, dict):
                stats[f"{field}:{json.dumps(value)}"] += 1
        longest = max(longest, len(tools) + sum(len(json.dumps(m)) for m in row))
        f.write(json.dumps({"messages": row, "tools": tools, "desk": a.desk, "seed": a.seed, "id": t["id"], "kind": t["kind"],
                            "card": json.dumps(t["card"]), "today": t["today"]}) + "\n")
print(json.dumps({"desk": a.desk, "rows": a.n, "mean_tool_calls": round(n_calls / a.n, 2), "longest_row_chars": longest,
                  "counts": dict(sorted(stats.items()))}))
