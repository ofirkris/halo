"""A scripted careful agent for the gym desk, for validation only: it shows that every gym task can be solved from
the rules card and what the tools return. No training row is made from it (make_sft_rows.py has no gym entry).
Standard library only."""
import copy
import json
import sys

from clinic import hours_until
from gym import add_months, grade, key, make_tasks, run_tool


def solve(task):
    """Play one task. Returns (the calls made, final db, final message)."""
    db, card, now = copy.deepcopy(task["db"]), task["card"], task["today"]
    calls = []

    def call(name, args):
        calls.append((name, args))
        return run_tool(db, name, args)

    def finish():
        return calls, db, "OUTCOME: " + ", ".join(f"{key(it)}={'done' if it.get('_done') else 'declined'}" for it in task["intents"])

    mid = task["customer_id"]
    if mid is None:
        return finish()
    m = task["db"]["members"][mid]
    if m["phone"] in task["user"]:
        mid = call("find_member_by_phone", {"phone": m["phone"]})["member_id"]
    else:
        mid = call("find_member_by_name_email", {"first_name": m["first_name"], "last_name": m["last_name"], "email": m["email"]})["member_id"]
    for it in task["intents"]:
        me = call("get_member", {"member_id": mid})
        if it["type"] == "freeze":
            ok = (me["status"] == "active" and add_months(me["joined_on"], card["freeze_min_months"]) <= now[:10]
                  and me["freezes_used_this_year"] < card["max_freezes"])
            it["_done"] = ok and call("freeze_membership", {"member_id": mid}).get("ok")
        elif it["type"] == "book":
            want = task["db"]["classes"][it["class_id"]]  # the name and start time are in the member's message
            assert want["name"] in task["user"] and want["starts_at"][:10] in task["user"] and want["starts_at"][11:] in task["user"]
            g = call("get_class", {"class_id": call("find_class", {"name": want["name"], "starts_at": want["starts_at"]})["class_id"]})
            held = sum(call("get_booking", {"booking_id": k})["status"] == "booked" for k in me["booking_ids"])
            ok = (me["status"] == "active" and (g["type"] not in card["premium_types"] or me["tier"] == "premium")
                  and g["spots_left"] > 0 and held < card["max_bookings"])
            it["_done"] = ok and call("book_class", {"member_id": mid, "class_id": g["class_id"]}).get("ok")
        else:
            kid = it["booking_id"]
            if f"booking {kid}" in task["user"]:
                k = call("get_booking", {"booking_id": kid})
            else:  # named by its class: read the member's bookings until the class name matches
                name = task["db"]["bookings"][kid]["class_name"]
                assert name in task["user"]
                k = next(b for b in (call("get_booking", {"booking_id": x}) for x in me["booking_ids"]) if b["class_name"] == name)
            ok = (k["member_id"] == mid and k["status"] == "booked"
                  and hours_until(now, call("get_class", {"class_id": k["class_id"]})["starts_at"]) > card["cancel_hours"])
            it["_done"] = ok and call("cancel_booking", {"booking_id": k["booking_id"]}).get("ok")
    return finish()


if __name__ == "__main__":
    bad, n_calls = 0, 0
    tasks = make_tasks(1200, 7) + make_tasks(240, 8, "held_out")
    for t in tasks:
        t = copy.deepcopy(t)
        calls, db, answer = solve(t)
        n_calls += len(calls)
        g = grade(db, answer, t)
        if not g["success"]:
            bad += 1
            print("careful agent failed", t["kind"], g, t["card"], t["user"], "|", json.dumps(calls)[:300])
    print(f"{len(tasks)} tasks, {bad} problems; mean tool calls", round(n_calls / len(tasks), 2))
    sys.exit(1 if bad else 0)
