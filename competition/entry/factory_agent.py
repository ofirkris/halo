"""The scripted careful agent for factory desks. It reads only what the tools return. Before each change it copies
the sentences of that change's rule from this episode's rules page, in the page's order, then writes the value and
a verdict for each, reading other records only when a sentence needs them. Standard library only."""
import copy
import json

from clinic import hours_until
from clinic_agent import count_hours
from desk2_agent import count_days
from factory import LETTERS, THEMES, an, condition_text, days_past, fmt_money, key, run_tool, slug, times

RULE_NO = {"end": 2, "push": 3, "new": 4}
field = lambda name: name.replace("_", " ")
cents = lambda text: int(round(float(text.replace("$", "").replace(",", "")) * 100))


def checklist(th, act, conds):
    """What the agent writes before a change: rule 1's ownership, then every sentence of that change's rule, copied
    from the page word for word."""
    own = ([f"Rule 1: (a) the {th.item} must be this {th.person}'s own."] if act != "new" else
           [f"This asks for something new, not a change to an existing {th.item}, so nothing has to be this {th.person}'s own yet."])
    quotes = [f'({LETTERS[n]}) "{condition_text(th, act, c)}"' for n, c in enumerate(conds, act != "new")]
    return " ".join(own + [f"Rule {RULE_NO[act]} says:"] + quotes)


def solve(task):
    """Play one task. Returns (messages after the user turn, final db, final message)."""
    db, card, now = copy.deepcopy(task["db"]), task["card"], task["today"]
    th = THEMES[card["theme"]]
    msgs, said, seen, note = [], [], {}, []

    def call(name, args):
        res = run_tool(db, name, args)
        msgs.append({"role": "assistant", "content": " ".join(note), "tool_calls": [
            {"type": "function", "function": {"name": name, "arguments": args}}]})
        msgs.append({"role": "tool", "content": json.dumps(res)})
        note.clear()
        return res

    def once(op, rid):
        if (op, rid) not in seen:
            seen[op, rid] = call(th.lookup[op], {{"person": th.pid, "item": th.iid, "res": th.rid}[op]: rid})
        return seen[op, rid]

    def finish():
        line = "OUTCOME: " + ", ".join(f"{key(it)}={'done' if it.get('_done') else 'declined'}" for it in task["intents"])
        text = "\n".join(x for x in (" ".join(note), " ".join(said), line) if x)
        msgs.append({"role": "assistant", "content": text})
        return msgs, db, text

    def check(it, c, letter, pid, rec, res):
        """One condition: returns (the line without its verdict, passed, what to tell the person on a fail)."""
        k, act = c["kind"], it["type"]
        if k == "status":
            return (f"Its status is {rec['status']}; the rule allows {' or '.join(c['allowed'])}", rec["status"] in c["allowed"],
                    f"its status is {rec['status']}, and that is only possible while it is {' or '.join(c['allowed'])}")
        if k == "ahead":
            when, h = rec[th.date_field], hours_until(now, rec[th.date_field])
            if h <= 0:
                return (f"Now is {now}; its {field(th.date_field)} is {when}, which is not after now. The rule needs more than {c['hours']} hours",
                        False, f"that is only possible more than {c['hours']} hours ahead, and that time has passed")
            return (f"Now is {now}; its {field(th.date_field)} is {when}. {count_hours(now, when)}. The rule needs more than {c['hours']} hours; "
                    f"{h:g} is {'more' if h > c['hours'] else 'not more'} than {c['hours']}", h > c["hours"],
                    f"that is only possible more than {c['hours']} hours ahead, and only {h:g} hours are left")
        if k == "count":
            n = rec[th.count_field]
            return (f"Its {field(th.count_field)} is {n}; the rule allows {c['most']} in all, so {'one is' if n < c['most'] else 'none is'} left",
                    n < c["most"], f"it was already {th.past[act]} {times(n)}, the most allowed")
        if k == "queue":
            q = res[th.queue_field]
            return (f"The {res['name']} has {field(th.queue_field)} {q}; the rule needs 0", q == 0,
                    f"{q} {'are' if q != 1 else 'is'} waiting for the {res['name']}")
        if k == "money":
            owed = once("person", pid)[th.money_field]
            ok = cents(owed) <= c["limit"]
            return (f"The {th.person}'s {field(th.money_field)} is {owed}; the rule allows {fmt_money(c['limit'])} or less"
                    + ("" if ok else f"; {owed} is more than {fmt_money(c['limit'])}"), ok,
                    f"your {field(th.money_field)} is {owed}, above the {fmt_money(c['limit'])} the rules allow")
        if k == "past":
            when, d, s = rec[th.date_field], days_past(now, rec[th.date_field]), "s" if c["days"] > 1 else ""
            if d <= 0:
                return (f"Today is {now[:10]}; its {field(th.date_field)} is {when}, which is {'today' if d == 0 else 'still ahead'}, so it is not "
                        f"in the past", True, "")
            return (f"Today is {now[:10]}; its {field(th.date_field)} is {when}. {count_days(when[:10], now[:10])} ago. The rule allows up to "
                    f"{c['days']} day{s} in the past; {d} is {'more than' if d > c['days'] else 'within'} {c['days']}", d <= c["days"],
                    f"its {field(th.date_field)} was {d} days ago, and that is only possible up to {c['days']} day{s} after it")
        if k in ("money_unless", "count_unless"):
            if k == "money_unless":
                owed = once("person", pid)[th.money_field]
                line, inside = f"The {th.person}'s {field(th.money_field)} is {owed}; the rule allows {fmt_money(c['limit'])} or less", cents(owed) <= c["limit"]
                why = f"your {field(th.money_field)} is {owed}, above the {fmt_money(c['limit'])} the rules allow"
            else:
                n = rec[th.count_field]
                line, inside = f"Its {field(th.count_field)} is {n}; the rule allows {c['most']} in all", n < c["most"]
                why = f"it was already {th.past[act]} {times(n)}, the most allowed"
            if inside:
                return line + ", so it is inside the limit", True, ""
            tier = once("person", pid)[th.tier_field]
            return (f"{line}, so it is {'over' if k == 'money_unless' else 'at'} the limit. The limit does not apply when the {th.person}'s {field(th.tier_field)} is {c['tier']}; "
                    f"it is {tier}", tier == c["tier"], why)
        if k == "tier":
            tier = once("person", pid)[th.tier_field]
            return (f"The {th.person}'s {field(th.tier_field)} is {tier}; the rule needs {c['tier']}", tier == c["tier"],
                    f"that is only open to a {th.person} whose {field(th.tier_field)} is {c['tier']}")
        if k == "category":
            cat = res[th.cat_field]
            return (f"The {res['name']} has {field(th.cat_field)} {cat}; the rule bars {' or '.join(c['barred'])}", cat not in c["barred"],
                    f"the rules do not allow that for {field(th.cat_field)} {cat}")
        if k == "free":
            free = res[th.free_field]
            return (f"The {res['name']} has {field(th.free_field)} {free}; the rule needs more than 0", free > 0,
                    f"the {res['name']} has no free place")
        if k == "tier_category":
            cat, cats = res[th.cat_field], " or ".join(c["categories"])
            if cat not in c["categories"]:
                return f"The {res['name']} has {field(th.cat_field)} {cat}, not {cats}, so it is open to all", True, ""
            tier = once("person", pid)[th.tier_field]
            return (f"The {res['name']} has {field(th.cat_field)} {cat}, one of {cats}; the {th.person}'s {field(th.tier_field)} is {tier}; "
                    f"the rule needs {c['tier']}", tier == c["tier"],
                    f"it is only for a {th.person} whose {field(th.tier_field)} is {c['tier']}")
        mine = [(i, once("item", i)["status"]) for i in once("person", pid)[th.ids_field]]
        count = sum(s in th.live for _, s in mine)
        live = " or ".join(th.live)
        return (f"The {th.person}'s {th.item}s: {', '.join(f'{i} is {s}' for i, s in mine)}: {count} with status {live}; the rule needs "
                f"fewer than {c['most']}", count < c["most"], f"you already have {count} {th.item}s that are {live}, the most allowed")

    pid = task["customer_id"]
    if pid is None:
        said.append(f"I can't make changes yet because I don't know who you are: the id of {an(th.item)} "
                    f"is not enough. Please give me your {field(th.key1)}, or your first name, last name and {field(th.key2)}, "
                    "and I'll take care of it.")
        return finish()
    p = task["db"]["people"][pid]
    if p[th.key1] in task["user"]:
        pid = call(th.lookup["find1"], {th.key1: p[th.key1]})[th.pid]
    else:
        pid = call(th.lookup["find2"], {"first_name": p["first_name"], "last_name": p["last_name"], th.key2: p[th.key2]})[th.pid]
    for it in task["intents"]:
        act, conds = it["type"], card["rules"][it["type"]]
        note.append(checklist(th, act, conds))
        if act == "new":
            name = task["db"]["resources"][it["resource_id"]]["name"]
            res = once("res", call(th.lookup["find_res"], {"name": name})[th.rid])
            rec, what, first = None, f"{th.verb[act]} the {name}", 0
        else:
            iid = it["item_id"]
            what, first = f"{th.verb[act]} {th.item} {iid}", 1
            if f"{th.item} {iid}" in task["user"]:
                rec = once("item", iid)
            else:  # named by what it is for: read the person's records until the name matches
                name = task["db"]["items"][iid][slug(th.res) + "_name"]
                rec = next(r for r in (once("item", i) for i in once("person", pid)[th.ids_field]) if r[slug(th.res) + "_name"] == name)
            if rec[th.pid] != pid:
                note.append(f"(a) {th.item.capitalize()} {iid} belongs to another {th.person}, not to {pid}: fails. Not allowed.")
                said.append(f"I can't {what}: it is not your {th.item}, and I can only work on your own.")
                continue
            note.append(f"(a) {th.item.capitalize()} {iid} belongs to {pid}, this {th.person}: passes.")
            res = None
        failed = False
        for n, c in enumerate(conds, first):
            if c["kind"] in ("queue", "category") and res is None:
                res = once("res", rec[th.rid])
            line, ok, why = check(it, c, LETTERS[n], pid, rec, res)
            note.append(f"({LETTERS[n]}) {line}: {'passes' if ok else 'fails. Not allowed'}.")
            if not ok:
                said.append(f"I can't {what}: {why}.")
                failed = True
                break
        if failed:
            continue
        total = len(conds) + first
        note.append(("It passes." if total == 1 else "Both pass." if total == 2 else f"All {total} pass.") + " Allowed.")
        if act == "new":
            out = call(th.tool["new"], {th.pid: pid, th.rid: res[th.rid]})
            said.append(f"I {th.past[act]} the {res['name']} for you: your new {th.item} is {out[th.iid]}.")
        else:
            out = call(th.tool[act], {th.iid: rec[th.iid]})
            said.append(f"I {th.past[act]} {th.item} {rec[th.iid]}." + (f" Its {field(th.date_field)} is now {out[th.date_field]}." if act == "push" else ""))
        seen.clear()  # what was read before a change may no longer hold
        it["_done"] = True
    return finish()


if __name__ == "__main__":
    import re
    import sys

    from factory import grade, make_tasks, rules_text
    bad, calls = 0, 0
    tasks = make_tasks(2880, 7) + make_tasks(960, 8, "held_out")
    for t in tasks:
        t = copy.deepcopy(t)
        msgs, db, answer = solve(t)
        g = grade(db, answer, t)
        calls += sum("tool_calls" in m for m in msgs)
        page, notes = rules_text(t["card"], t["today"]), " ".join(m.get("content", "") for m in msgs if m["role"] == "assistant")
        quoted = re.findall(r'\([a-h]\) "([^"]*)"', notes)
        assert all(q in page for q in quoted), "a quoted sentence is not on the page"
        assert len(quoted) == sum(len(t["card"]["rules"][it["type"]]) for it in t["intents"]) * (t["customer_id"] is not None)
        if not g["success"]:
            bad += 1
            print("careful agent failed", t["kind"], g, t["card"], t["user"], "|", answer[-300:])
    print(f"{len(tasks)} tasks, {bad} problems; mean tool calls", round(calls / len(tasks), 2))
    for i in (3, 17, 29, 47):
        t = copy.deepcopy(make_tasks(60, 9)[i])
        print("\n##", t["kind"], t["today"], "\n" + rules_text(t["card"], t["today"]).split("Rules\n")[1].split("\n5. ")[0], "\nUSER:", t["user"])
        for m in solve(t)[0]:
            if m["role"] == "assistant":
                print("  A:", m.get("content", "")[:900], "|", json.dumps([c["function"] for c in m.get("tool_calls", [])])[:140])
    sys.exit(1 if bad else 0)
