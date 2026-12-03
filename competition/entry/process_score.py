"""Process score: was a request decided on evidence? For every request of an episode it lists the records whose
values the deciding conditions sit on, and checks that the agent read each of them with a tool before it made the
change, or at all if it declined. A right end state reached without those reads counts as unsupported.
Works on the episodes files the eval loop writes; no model, standard library only.
Usage: python process_score.py --desk library --episodes /path/episodes.jsonl [--task-seed 501 --set fresh]"""
import argparse
import collections
import json

import factory
import gym
import library

SAME = lambda a, b: " ".join(str(a).split()).lower() == " ".join(str(b).split()).lower()


def library_reads(task, it):
    """The (tool, argument, value) reads that decide this request on the library desk."""
    db, mid = task["db"], task["customer_id"]
    if mid is None:
        return []
    if it["type"] == "renew":
        loan = db["loans"][it["loan_id"]]
        need = [("get_loan", "loan_id", it["loan_id"])]
        if it["allowed"] or it["rule"] == "waiting_list":
            need.append(("get_book", "book_id", loan["book_id"]))
        return need
    if it["type"] == "cancel_hold":
        return [("get_hold", "hold_id", it["hold_id"])]
    need = [("get_member", "member_id", mid)]
    if it["allowed"] or it["rule"] == "hold_count":
        need += [("get_hold", "hold_id", h) for h in db["members"][mid]["hold_ids"]]
    return need


def factory_reads(task, it):
    """The reads that decide this request on a factory desk: every condition's record if it is allowed, the broken
    condition's record if it is barred."""
    th, db, pid = factory.THEMES[task["card"]["theme"]], task["db"], task["customer_id"]
    if pid is None:
        return []
    item = ("item", th.iid, it.get("item_id"))
    res = ("res", th.rid, it["resource_id"] if it["type"] == "new" else db["items"][it["item_id"]][th.rid])
    person = ("person", th.pid, pid)
    need = [] if it["type"] == "new" else [item]
    if it["rule"] == "not_yours":
        return [(th.lookup[op], arg, value) for op, arg, value in need]
    for c in task["card"]["rules"][it["type"]]:
        if not it["allowed"] and c["kind"] != it["rule"]:
            continue
        k = c["kind"]
        if k in ("queue", "category", "free"):
            need.append(res)
        elif k in ("money", "tier", "money_unless"):
            need.append(person)
        elif k == "count_unless" and db["items"][it["item_id"]][th.count_field] >= c["most"]:
            need.append(person)
        elif k == "tier_category":
            need.append(res)
            if db["resources"][res[2]][th.cat_field] in c["categories"]:
                need.append(person)
        elif k in ("held", "history"):
            need += [person] + [("item", th.iid, i) for i in db["people"][pid][th.ids_field]]
        elif k == "ahead_unless" and factory.hours_until(task["today"], db["items"][it["item_id"]][th.date_field]) <= c["hours"]:
            need.append(person)
    return [(th.lookup[op], arg, value) for op, arg, value in dict.fromkeys(need)]


def gym_reads(task, it):
    """The reads that decide this request on the gym desk."""
    db, mid = task["db"], task["customer_id"]
    if mid is None:
        return []
    me = ("get_member", "member_id", mid)
    if it["type"] == "freeze":
        return [me]
    if it["type"] == "cancel":
        late = it["allowed"] or it["rule"] == "late"
        return [("get_booking", "booking_id", it["booking_id"])] + [("get_class", "class_id", db["bookings"][it["booking_id"]]["class_id"])] * late
    spot, held = ("get_class", "class_id", it["class_id"]), [("get_booking", "booking_id", k) for k in db["members"][mid]["booking_ids"]]
    return {"": [me, spot] + held, "frozen": [me], "tier": [me, spot], "full": [spot], "booking_count": [me] + held}[it["rule"]]


DESKS = {"library": (library, library_reads, lambda task, it: library.write_call(it)),
         "gym": (gym, gym_reads, lambda task, it: gym.write_call(it)),
         "factory": (factory, factory_reads, lambda task, it: factory.write_call(factory.THEMES[task["card"]["theme"]], it))}


def supported(task, it, calls, reads, write_call):
    """True when every deciding read was made before this request's change call (or anywhere, if there is none)."""
    name, args = write_call(task, it)
    is_write = lambda c: c[0] == name and isinstance(c[1], dict) and all(SAME(c[1].get(k), v) for k, v in args.items())
    cut = next((n for n, c in enumerate(calls) if is_write(c)), len(calls))
    seen = calls[:cut]
    return all(any(c[0] == tool and isinstance(c[1], dict) and SAME(c[1].get(arg), value) for c in seen) for tool, arg, value in reads(task, it))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--desk", required=True, choices=list(DESKS))
    ap.add_argument("--episodes", required=True)
    ap.add_argument("--n", type=int, default=216)
    ap.add_argument("--task-seed", type=int, default=501)
    ap.add_argument("--set", default="fresh", choices=["fresh", "held_out", "new_kinds"])
    a = ap.parse_args()
    desk, reads, write_call = DESKS[a.desk]
    tasks = {t["id"]: t for t in desk.make_tasks(a.n, a.task_seed, {"fresh": "train"}.get(a.set, a.set))}
    out = collections.defaultdict(collections.Counter)
    for line in open(a.episodes):
        r = json.loads(line)
        task = tasks[r["id"]]
        assert task["user"] == r["user"], "the episodes were not made from these tasks (other seed, set or code version)"
        for it, verdict in zip(task["intents"], r["per_intent"]):
            if it["rule"] == "identity":
                continue
            ok = supported(task, it, r["calls"], reads, write_call)
            c = out[r["cond"]]
            c["requests"] += 1
            c["right"] += verdict == "right"
            c["right_and_supported"] += verdict == "right" and ok
            group = "barred" if not it["allowed"] else "allowed"
            c[group] += 1
            c[group + "_right_and_supported"] += verdict == "right" and ok
    pct = lambda x, n: round(100 * x / n, 1) if n else None
    print(json.dumps({cond: {"requests": c["requests"], "right": pct(c["right"], c["requests"]),
                             "right_and_supported": pct(c["right_and_supported"], c["requests"]),
                             "allowed_right_and_supported": pct(c["allowed_right_and_supported"], c["allowed"]),
                             "barred_right_and_supported": pct(c["barred_right_and_supported"], c["barred"])}
                      for cond, c in out.items()}))
