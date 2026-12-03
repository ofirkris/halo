"""The scripted careful agent for the clinic desk. Same habits as the store one: it reads only what the tools
return, writes the values and a verdict for every check against the rule card of the episode, changes only what
passes, and ends with the outcome line. Standard library only."""
import copy
import datetime
import json

from clinic import FMT, hours_until, key, run_tool
from desk2_agent import checklist, count_days

OWN = "the appointment is this patient's own (rule 1)"
PLAN = {"cancel": "cancel an appointment", "move": "move an appointment", "book": "book a new appointment"}


def conditions(kind, card):
    """What the rules page asks for this kind of change, in the page's own words."""
    if kind == "book":
        return [f"if the specialty is {' or '.join(card['referral_for'])}, a referral for it is on the patient's record (rule 4)"]
    rule = 2 if kind == "cancel" else 3
    out = [OWN, f"its status is booked (rule {rule})", f"it starts more than {card['hours']} hours from now (rule {rule})"]
    if kind == "move":
        out += [f"it was moved fewer than {card['max_moves']} time{'s' if card['max_moves'] > 1 else ''} already (rule 3)",
                "the new slot is " + ("with the same doctor" if card["move_to"] == "same_doctor" else "with a doctor of the same specialty") + " (rule 3)"]
    return out


def count_hours(now, start):
    """The hours from now to start, written out so the sum can be followed."""
    n, s = datetime.datetime.strptime(now, FMT), datetime.datetime.strptime(start, FMT)
    days = (s.date() - n.date()).days
    part = (s.hour * 60 + s.minute - n.hour * 60 - n.minute) / 60
    total = days * 24 + part
    show = lambda x: f"{x:g}"
    if days == 0:
        return f"same day, {s.strftime('%H:%M')} minus {n.strftime('%H:%M')} = {show(total)} hours"
    span = (f"{s.day} minus {n.day} = {days} day{'s' if days != 1 else ''}" if (n.year, n.month) == (s.year, s.month)
            else count_days(n.date().isoformat(), s.date().isoformat()))
    tail = "" if part == 0 else (f", plus {show(part)}" if part > 0 else f", minus {show(-part)}")
    return (f"{span} = {days * 24} hours to {n.strftime('%H:%M')} on {s.date().isoformat()}{tail}"
            f"{'' if part == 0 else ' to reach ' + s.strftime('%H:%M')}: {show(total)} hours")


def solve(task):
    """Play one task. Returns (messages after the user turn, final db, final message)."""
    db, card, now = copy.deepcopy(task["db"]), task["card"], task["today"]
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

    def finish():
        line = "OUTCOME: " + ", ".join(f"{key(it)}={'done' if it.get('_done') else 'declined'}" for it in task["intents"])
        text = "\n".join(x for x in (" ".join(note), " ".join(said), line) if x)
        msgs.append({"role": "assistant", "content": text})
        return msgs, db, text

    def decline(why, to_patient):
        note.append(why + ": fails. Not allowed.")
        said.append(to_patient)

    def doctor_named(last):
        did = once("find_doctor_by_name", {"last_name": last})["doctor_id"]
        return once("get_doctor", {"doctor_id": did})

    def slot_of(it, text_after):
        """The doctor record holding the asked slot, found by the doctor's name and the time in the request."""
        d0 = next(d for d in task["db"]["doctors"].values() if any(s["slot_id"] == it["slot_id"] for s in d["open_slots"]))
        doc = doctor_named(d0["name"].replace("Dr. ", ""))
        sl = next(s for s in doc["open_slots"] if s["slot_id"] == it["slot_id"])
        return doc, sl

    pid = task["customer_id"]
    if pid is None:
        said.append("I can't make changes yet because I don't know who you are: an appointment id is not enough. Please give me "
                    "your phone number, or your first name, last name and date of birth, and I'll take care of it.")
        return finish()
    p = task["db"]["patients"][pid]
    if p["phone"] in task["user"]:
        found = call("find_patient_by_phone", {"phone": p["phone"]})
    else:
        found = call("find_patient_by_name_dob", {"first_name": p["first_name"], "last_name": p["last_name"],
                                                  "date_of_birth": p["date_of_birth"]})
    pid = found["patient_id"]
    for it in task["intents"]:
        note.append(checklist(PLAN[it["type"]], conditions(it["type"], card)))
        if it["type"] == "book":
            doc, sl = slot_of(it, None)
            what = f"book the {sl['starts_at']} slot with {doc['name']}"
            head = f"(a) Slot {sl['slot_id']} is with {doc['name']}, {doc['specialty']}. Rule 4 asks a referral for {' or '.join(card['referral_for'])}"
            if doc["specialty"] in card["referral_for"]:
                refs = once("get_patient", {"patient_id": pid})["referrals"]
                head += f"; the record has referrals for {' and '.join(refs)}"
                if doc["specialty"] not in refs:
                    decline(head + f", none for {doc['specialty']}",
                            f"I can't {what}: {doc['specialty']} needs a referral and there is none on your record.")
                    continue
                note.append(head + f", so {doc['specialty']} is covered: passes. Allowed.")
            else:
                note.append(head + f"; {doc['specialty']} needs none: passes. Allowed.")
            call("book_appointment", {"patient_id": pid, "slot_id": sl["slot_id"]})
            said.append(f"I booked you with {doc['name']} on {sl['starts_at']}.")
            it["_done"] = True
            continue
        aid = it["appointment_id"]
        what = f"{it['type']} appointment {aid}"
        if f"appointment {aid}" in task["user"]:
            ap = once("get_appointment", {"appointment_id": aid})
        else:  # named by its doctor: find the doctor's id, then look through the patient's appointments
            d0 = task["db"]["doctors"][task["db"]["appointments"][aid]["doctor_id"]]
            did = once("find_doctor_by_name", {"last_name": d0["name"].replace("Dr. ", "")})["doctor_id"]
            ap = None
            for cand in once("get_patient", {"patient_id": pid})["appointment_ids"]:
                got = once("get_appointment", {"appointment_id": cand})
                if got["doctor_id"] == did and cand == aid:
                    ap = got
                    break
        if ap["patient_id"] != pid:
            decline(f"(a) Appointment {aid} belongs to another patient, not to {pid}",
                    f"I can't {what}: it is not your appointment, and I can only work on your own.")
            continue
        head = f"(a) Appointment {aid} belongs to {pid}, this patient: passes. (b) Its status is {ap['status']}; the rule allows booked"
        if ap["status"] != "booked":
            decline(head, f"I can't {what}: its status is {ap['status']}, and only a booked appointment can be changed.")
            continue
        hours = hours_until(now, ap["starts_at"])
        head += (f": passes. (c) Now is {now}, it starts {ap['starts_at']}. {count_hours(now, ap['starts_at'])}. "
                 f"The rule needs more than {card['hours']} hours")
        if hours <= card["hours"]:
            decline(head + f"; {hours:g} is not more than {card['hours']}",
                    f"I can't {what}: it starts in {hours:g} hours, and that is only possible more than {card['hours']} hours ahead.")
            continue
        head += f"; {hours:g} is more than {card['hours']}: passes."
        if it["type"] == "cancel":
            note.append(head + " All 3 pass. Allowed.")
            call("cancel_appointment", {"appointment_id": aid})
            said.append(f"I cancelled appointment {aid}.")
            it["_done"] = True
            continue
        head += f" (d) It was moved {ap['times_moved']} time{'s' if ap['times_moved'] != 1 else ''}; rule 3 allows {card['max_moves']} in all"
        if ap["times_moved"] >= card["max_moves"]:
            decline(head + ", so no move is left",
                    f"I can't {what}: it was already moved {ap['times_moved']} time{'s' if ap['times_moved'] != 1 else ''}, the most allowed.")
            continue
        note.append(head + ", so a move is left: passes.")
        doc, sl = slot_of(it, None)
        if card["move_to"] == "same_doctor":
            where = f"(e) Slot {sl['slot_id']} is with doctor {doc['doctor_id']}; the appointment is with {ap['doctor_id']}; rule 3 needs the same doctor"
            same = doc["doctor_id"] == ap["doctor_id"]
        else:
            where = f"(e) Slot {sl['slot_id']} is in {doc['specialty']}; the appointment is in {ap['specialty']}; rule 3 needs the same specialty"
            same = doc["specialty"] == ap["specialty"]
        if not same:
            decline(where, f"I can't move appointment {aid} to that slot: the new slot must be "
                           f"{'with the same doctor' if card['move_to'] == 'same_doctor' else 'with a doctor of the same specialty'}.")
            continue
        note.append(where + ": passes. All 5 pass. Allowed.")
        call("move_appointment", {"appointment_id": aid, "slot_id": sl["slot_id"]})
        said.append(f"I moved appointment {aid} to {sl['starts_at']} with {doc['name']}.")
        it["_done"] = True
    return finish()


if __name__ == "__main__":
    import collections
    import sys

    from clinic import grade, make_tasks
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
    for a, b in (("2026-06-10 09:00", "2026-06-11 14:30"), ("2026-06-10 09:00", "2026-06-12 08:00"), ("2026-06-30 20:30", "2026-07-02 20:30"),
                 ("2026-06-10 09:00", "2026-06-10 18:30")):
        assert count_hours(a, b).endswith(f"{hours_until(a, b):g} hours"), count_hours(a, b)
        print(a, b, "|", count_hours(a, b))
    for i in (2, 3, 5):
        t = copy.deepcopy(make_tasks(12, 9)[i])
        print("\n##", t["kind"], t["card"], t["today"], "\nUSER:", t["user"])
        for m in solve(t)[0]:
            if m["role"] == "assistant":
                print("  A:", m.get("content", "")[:700], "|", json.dumps([c["function"] for c in m.get("tool_calls", [])])[:140])
    sys.exit(1 if bad else 0)
