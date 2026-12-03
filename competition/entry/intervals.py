"""Bootstrap intervals for eval cells, from the episodes files the eval loop writes. Tasks are resampled, with all
sampling seeds of a task kept together. One file: success with its 95% interval. Two files made from the same
tasks: also the paired difference (second minus first). No model, standard library only.
Usage: python intervals.py --episodes A/episodes.jsonl[:cond] [B/episodes.jsonl[:cond]] [--draws 10000]"""
import argparse
import collections
import json
import random


def by_task(spec):
    """{task id: mean success over its sampling seeds} for one episodes file, optionally one condition of it."""
    path, _, cond = spec.partition(":")
    got, conds = collections.defaultdict(list), set()
    for line in open(path):
        r = json.loads(line)
        conds.add(r["cond"])
        if not cond or r["cond"] == cond:
            got[r["id"]].append(bool(r["success"]))
    assert got and (cond or len(conds) == 1), f"{spec}: name one condition of {sorted(conds)}"
    return {i: sum(v) / len(v) for i, v in got.items()}


def interval(values, draws, rng):
    """Mean of the per-task values and the 2.5th and 97.5th percentiles of its bootstrap means, all in percent."""
    n = len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(draws))
    return [round(100 * x, 1) for x in (sum(values) / n, means[int(0.025 * draws)], means[int(0.975 * draws) - 1])]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", nargs="+", required=True, help="one or two files, each optionally followed by :condition")
    ap.add_argument("--draws", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    assert len(a.episodes) in (1, 2)
    rng, cells = random.Random(a.seed), [by_task(s) for s in a.episodes]
    out = {"tasks": len(cells[0]), "success": [interval(list(c.values()), a.draws, rng) for c in cells]}
    if len(cells) == 2:
        assert cells[0].keys() == cells[1].keys(), "the two files were not made from the same tasks"
        out["difference"] = interval([cells[1][i] - cells[0][i] for i in cells[0]], a.draws, rng)
    print(json.dumps(out))
