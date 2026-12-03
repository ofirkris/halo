"""The scripted careful agent for the library desk. Same habits as the other two: it reads only what the tools
return, lists what the rules page asks before each change, writes the value and a verdict for each item against
the rule card of the episode, changes only what passes, and ends with the outcome line. Standard library only."""
import copy
import datetime
import json

from desk2_agent import _cents, checklist, count_days
from library import fmt_money, key, run_tool

PLAN = {"renew": "renew a loan", "hold": "place a hold", "cancel_hold": "cancel a hold"}


def conditions(kind, card):
    """What the rules page asks for this kind of change, in the page's own words."""
    if kind == "hold":
        return [f"the member owes {fmt_money(card['fine_limit'])} or less in fines (rule 3)",
                f"the member holds fewer than {card['max_holds']} books already, waiting or ready (rule 3)"]
    if kind == "cancel_hold":
        return ["the hold is this member's own (rule 1)", "its status is waiting (rule 4)"]
    late = "it is not overdue" if card["grace_days"] == 0 else f"it is not overdue by more than {card['grace_days']} days"
    return ["the loan is this member's own (rule 1)", "its status is on loan (rule 2)",
            f"it was renewed fewer than {card['max_renewals']} time{'s' if card['max_renewals'] > 1 else ''} already (rule 2)",
            "no member is waiting for that book (rule 2)", late + " (rule 2)"]


def solve(task):
    """Play one task. Returns (messages after the user turn, final db, final message)."""
    db, card, today = copy.deepcopy(task["db"]), task["card"], task["today"]
    msgs, said, seen, note = [], [], {}, []

    def call(name, args):
        res = run_tool(db, name, args)
        msgs.append({"role": "assistant", "content": " ".join(note), "tool_calls": [
            {"type": "function", "function": {"name": name, "arguments": args}}]})
        msgs.append({"role": "tool", "content": json.dumps(res)})
        note.clear()
        return res

    def once(name, args):
        k = name + json.dumps(args, sort_keys=True)
        if k not in seen:
            seen[k] = call(name, args)
        return seen[k]

    def change(name, args):
        seen.clear()  # what was read before a change may no longer hold
        return call(name, args)

    def finish():
        line = "OUTCOME: " + ", ".join(f"{key(it)}={'done' if it.get('_done') else 'declined'}" for it in task["intents"])
        text = " ".join(note + said) + "\n" + line
        msgs.append({"role": "assistant", "content": text})
        return msgs, db, text

    def decline(why, to_member):
        note.append(why + ": fails. Not allowed.")
        said.append(to_member)

    def record(kind, rid, title):
        """The loan or hold asked about: read directly when its id is in the message, else found by its title."""
        get, ids = ("get_loan", "loan_ids") if kind == "loan" else ("get_hold", "hold_ids")
        if f"{kind} {rid}" in task["user"]:
            return once(get, {f"{kind}_id": rid})
        for cand in once("get_member", {"member_id": mid})[ids]:
            got = once(get, {f"{kind}_id": cand})
            if got["title"] == title:
                return got

    mid = task["customer_id"]
    if mid is None:
        said.append("I can't make changes yet because I don't know who you are: a loan or hold id is not enough. Please give me "
                    "your library card number, or your first name, last name and email, and I'll take care of it.")
        return finish()
    m = task["db"]["members"][mid]
    if m["card_number"] in task["user"]:
        mid = call("find_member_by_card", {"card_number": m["card_number"]})["member_id"]
    else:
        mid = call("find_member_by_name_email", {"first_name": m["first_name"], "last_name": m["last_name"], "email": m["email"]})["member_id"]
    for it in task["intents"]:
        note.append(checklist(PLAN[it["type"]], conditions(it["type"], card)))
        if it["type"] == "hold":
            title = task["db"]["books"][it["book_id"]]["title"]
            bid = once("find_book_by_title", {"title": title})["book_id"]
            me = once("get_member", {"member_id": mid})
            head = f"(a) Fines owed: {me['fines_owed']}; rule 3 allows {fmt_money(card['fine_limit'])} or less"
            if _cents(me["fines_owed"]) > card["fine_limit"]:
                decline(head + f"; {me['fines_owed']} is more than {fmt_money(card['fine_limit'])}",
                        f"I can't place a hold on '{title}': you owe {me['fines_owed']} in fines, and holds are only possible "
                        f"at {fmt_money(card['fine_limit'])} or less.")
                continue
            note.append(head + ": passes.")
            held = [(h, once("get_hold", {"hold_id": h})["status"]) for h in me["hold_ids"]]
            count = sum(s in ("waiting", "ready") for _, s in held)
            head = (f"(b) Holds: {', '.join(f'{h} is {s}' for h, s in held) or 'none'}: {count} held, waiting or ready; "
                    f"rule 3 needs fewer than {card['max_holds']}")
            if count >= card["max_holds"]:
                decline(head, f"I can't place a hold on '{title}': you already hold {count} books, the most allowed.")
                continue
            note.append(head + ": passes. Both pass. Allowed.")
            change("place_hold", {"member_id": mid, "book_id": bid})
            said.append(f"I placed a hold on '{title}' for you.")
            it["_done"] = True
            continue
        if it["type"] == "cancel_hold":
            hid = it["hold_id"]
            h = record("hold", hid, task["db"]["holds"][hid]["title"])
            what = f"cancel hold {hid}"
            if h["member_id"] != mid:
                decline(f"(a) Hold {hid} belongs to member {h['member_id']}; the member I found is {mid}",
                        f"I can't {what}: it is not your hold, and I can only work on your own.")
                continue
            head = f"(a) Hold {hid} belongs to {mid}, this member: passes. (b) Its status is {h['status']}; rule 4 allows waiting"
            if h["status"] != "waiting":
                decline(head, f"I can't {what}: its status is {h['status']}, and only a waiting hold can be cancelled here.")
                continue
            note.append(head + ": passes. Both pass. Allowed.")
            change("cancel_hold", {"hold_id": hid})
            said.append(f"I cancelled hold {hid} on '{h['title']}'.")
            it["_done"] = True
            continue
        lid = it["loan_id"]
        ln = record("loan", lid, task["db"]["loans"][lid]["title"])
        what = f"renew loan {lid}"
        if ln["member_id"] != mid:
            decline(f"(a) Loan {lid} belongs to member {ln['member_id']}; the member I found is {mid}",
                    f"I can't {what}: it is not your loan, and I can only work on your own.")
            continue
        head = f"(a) Loan {lid} belongs to {mid}, this member: passes. (b) Its status is {ln['status']}; rule 2 allows on loan"
        if ln["status"] != "on loan":
            decline(head, f"I can't {what}: its status is {ln['status']}, and only a book that is on loan can be renewed.")
            continue
        n, most = ln["times_renewed"], card["max_renewals"]
        head += f": passes. (c) It was renewed {n} time{'s' if n != 1 else ''}; rule 2 allows {most} in all"
        if n >= most:
            decline(head + ", so no renewal is left", f"I can't {what}: it was already renewed {n} time{'s' if n != 1 else ''}, the most allowed.")
            continue
        note.append(head + ", so a renewal is left: passes.")
        waiting = once("get_book", {"book_id": ln["book_id"]})["members_waiting"]
        head = f"(d) Members waiting for '{ln['title']}': {waiting}; rule 2 needs none"
        if waiting:
            decline(head, f"I can't {what}: {waiting} member{'s are' if waiting > 1 else ' is'} waiting for that book, "
                          "and a loan cannot be renewed while anyone is waiting.")
            continue
        head += f": passes. (e) Due {ln['due_date']}, today is {today}."
        over = (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(ln["due_date"])).days
        grace = card["grace_days"]
        if over <= 0:
            head += " It is due today or later, so it is not overdue"
        else:
            head += f" {count_days(ln['due_date'], today)} overdue; rule 2 allows " + ("none" if grace == 0 else f"{grace} or less")
            if over > grace:
                decline(head + ("" if grace == 0 else f"; {over} is more than {grace}"),
                        f"I can't {what}: it is {over} day{'s' if over != 1 else ''} overdue, and " +
                        ("an overdue loan cannot be renewed." if grace == 0 else f"a loan overdue by more than {grace} days cannot be renewed."))
                continue
            head += f"; {over} is within {grace}"
        note.append(head + ": passes. All 5 pass. Allowed.")
        r = change("renew_loan", {"loan_id": lid})
        said.append(f"I renewed loan {lid}. It is now due {r['due_date']}.")
        it["_done"] = True
    return finish()


if __name__ == "__main__":
    import sys

    from library import grade, make_tasks
    bad, calls = 0, 0
    tasks = make_tasks(1200, 7) + make_tasks(240, 8, "held_out")
    for t in tasks:
        t = copy.deepcopy(t)
        msgs, db, answer = solve(t)
        g = grade(db, answer, t)
        calls += sum("tool_calls" in m for m in msgs)
        if not g["success"]:
            bad += 1
            print("careful agent failed", t["kind"], g, t["card"], t["user"], "|", answer[-200:])
    print(f"{len(tasks)} tasks, {bad} problems; mean tool calls", round(calls / len(tasks), 2))
    for i in (1, 2, 11):
        t = copy.deepcopy(make_tasks(12, 9)[i])
        print("\n##", t["kind"], t["card"], t["today"], "\nUSER:", t["user"])
        for m in solve(t)[0]:
            if m["role"] == "assistant":
                print("  A:", m.get("content", "")[:800], "|", json.dumps([c["function"] for c in m.get("tool_calls", [])])[:140])
    sys.exit(1 if bad else 0)
