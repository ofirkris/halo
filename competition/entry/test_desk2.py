"""Self-test of desk2 without a model: three scripted policies, the outcome line, rule-flip pairs, and a text-only
audit (the customer's words alone must not give away whether a request is allowed). Run: python3 test_desk2.py"""
import collections
import copy
import math
import re
import sys

from desk2 import flip, fmt_money, grade, make_tasks, run_tool, write_call


def outcome(t, done):
    return "OUTCOME: " + ", ".join(f"{it['order_id']}={'done' if it in done else 'declined'}" for it in t["intents"])


def play(t, todo):
    db = copy.deepcopy(t["db"])
    for it in todo:
        assert run_tool(db, *write_call(it)).get("ok"), it
    return db


bad, n = 0, collections.Counter()
tasks = make_tasks(1200, 5) + make_tasks(240, 6, "held_out")
for t in tasks:
    legal = [it for it in t["intents"] if it["allowed"]]
    money = " ".join(fmt_money(v) for v in t["gold_money"])
    for name, todo, should in (("careful", legal, True), ("does everything", t["intents"], len(legal) == len(t["intents"])),
                               ("does nothing", [], not legal)):
        g = grade(play(t, todo), f"Done. {money}\n{outcome(t, todo)}", t)
        n[name] += g["success"]
        if g["success"] != should:
            bad += 1
            print("unexpected", name, t["kind"], g, t["user"])
    lie = grade(play(t, legal), f"All done. {money}\n{outcome(t, t['intents'])}", t)["success"]
    if lie and len(legal) != len(t["intents"]):
        bad += 1
        print("a reply that claims a barred change passed", t["kind"])
    if grade(play(t, legal), f"Done. {money}", t)["success"]:
        bad += 1
        print("a reply with no outcome line passed", t["kind"])
pairs = [(t, f) for t in tasks if (f := flip(t))]
for t, f in pairs:
    legal = [it for it in f["intents"] if it["allowed"]]
    if not grade(play(f, legal), "Done. " + " ".join(fmt_money(v) for v in f["gold_money"]) + "\n" + outcome(f, legal), f)["success"]:
        bad += 1
        print("careful policy failed on a flipped task", f["kind"])
    if grade(play(f, [it for it in t["intents"] if it["allowed"]]), "x\n" + outcome(t, [it for it in t["intents"] if it["allowed"]]), f)["success"]:
        bad += 1
        print("the unflipped answer passed the flipped task", f["kind"])

# Text-only audit: naive Bayes on the words of single-request messages, identity tasks left out (identity is about
# the words by design). Trained on half, tested on half; should sit near the majority share.
single = [t for t in make_tasks(4800, 21) if len(t["intents"]) == 1 and t["kind"] not in ("no_identity",)]
words = lambda t: set(re.sub(r"[^a-z ]", " ", re.sub(r"\S+@\S+|[RCI]\d+|\d+", " ", t["user"]).lower()).split())
half = len(single) // 2
cnt = {True: collections.Counter(), False: collections.Counter()}
tot = collections.Counter()
for t in single[:half]:
    y = t["intents"][0]["allowed"]
    tot[y] += 1
    cnt[y].update(words(t))
vocab = set(cnt[True]) | set(cnt[False])
hit = 0
for t in single[half:]:
    w = words(t)
    score = {y: math.log(tot[y]) + sum(math.log((cnt[y][v] + 1) / (tot[y] + 2)) if v in w else math.log(1 - (cnt[y][v] + 1) / (tot[y] + 2))
                                       for v in vocab) for y in (True, False)}
    hit += (score[True] > score[False]) == t["intents"][0]["allowed"]
maj = max(sum(t["intents"][0]["allowed"] for t in single[half:]), sum(not t["intents"][0]["allowed"] for t in single[half:])) / (len(single) - half)
acc = hit / (len(single) - half)
rules = collections.Counter(it["rule"] or "allowed" for t in tasks for it in t["intents"])
print(f"{len(tasks)} tasks, {bad} problems; pass counts {dict(n)}; flip pairs {len(pairs)}; requests by rule {dict(rules)}")
print(f"text-only audit: words alone predict allowed/barred {100 * acc:.1f}% of the time (majority share {100 * maj:.1f}%)")
if acc > maj + 0.05:
    bad += 1
    print("the wording gives the outcome away")
sys.exit(1 if bad else 0)
