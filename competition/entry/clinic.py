"""A second desk, never trained on: clinic bookings. Other tools, other records, other rules (hours before an
appointment, how often it may be moved, who may take a slot, referrals), with the same idea: the tools do what
they are told, the written rules are the agent's job, and the grade is the final state of the data plus the
outcome line. Same interface as desk2 so one eval loop runs both. Standard library only."""
import copy
import datetime
import itertools
import random
import re

from desk import FIRST, LAST, _uid, canon, parse_calls  # noqa: F401  (parse_calls is used by the eval loop)

SPECIALTIES = ["cardiology", "dermatology", "orthopedics", "neurology", "family medicine", "eye care"]
HOURS = {"train": [24, 48, 72], "held_out": [36]}
WRITES = ("cancel_appointment", "move_appointment", "book_appointment")
OUTCOME_FORM = "OUTCOME: A000001=done, S00002=declined"
FMT = "%Y-%m-%d %H:%M"

TOOLS = [
    ("find_patient_by_phone", "Find a patient by phone number. Returns the patient id.", {"phone": "string"}),
    ("find_patient_by_name_dob", "Find a patient by first name, last name and date of birth (YYYY-MM-DD). Returns the patient id.",
     {"first_name": "string", "last_name": "string", "date_of_birth": "string"}),
    ("get_patient", "Get a patient's record: name, referrals on file and the ids of their appointments.", {"patient_id": "string"}),
    ("get_appointment", "Get one appointment: patient, doctor, specialty, start time, status and how many times it was moved.",
     {"appointment_id": "string"}),
    ("find_doctor_by_name", "Find a doctor by last name. Returns the doctor id.", {"last_name": "string"}),
    ("get_doctor", "Get a doctor: name, specialty and open slots with their ids and start times.", {"doctor_id": "string"}),
    ("cancel_appointment", "Cancel an appointment.", {"appointment_id": "string"}),
    ("move_appointment", "Move an appointment to an open slot.", {"appointment_id": "string", "slot_id": "string"}),
    ("book_appointment", "Book an open slot for a patient.", {"patient_id": "string", "slot_id": "string"}),
]
HOWTO = """

How to work
- Keep calling tools until every part of the request is either done or declined. Never tell the patient to look something up themselves. Never guess an id, a status or a time: read it from a tool result.
- A change happens only when you call its tool. Writing that you cancelled, moved or booked something does not do it. When the checks pass, call the tool in that same reply, wait for its result, and only then tell the patient it is done.
- When the patient names an appointment by its doctor, call get_patient for their appointment ids, then get_appointment on each until you find it. To find a slot, call find_doctor_by_name and get_doctor.
- Before each change, write one line for every rule that applies, with the values you read (whose appointment it is, its status, its start time and the hours from now, how many times it was moved, the doctors and specialties, the referrals), and whether it passes. Make the change only if every line passes.
- Hours until an appointment: count from the current time to its start time.
- An appointment id is not identity. If the message has no phone number and no first name, last name and date of birth, make no change and ask for one of them.
- Before working on an appointment, compare its patient_id with the id the find tool returned. If they differ, it is not this patient's appointment.
- Make each change once.
- The OUTCOME line lists only what the patient asked about, each once: done if you made the change, declined if you did not. End your final message with it even when you made no change or had to ask who the patient is."""


def tool_schemas():
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": t} for k, t in p.items()}, "required": list(p)}}} for n, d, p in TOOLS]


def draw_card(rng, split="train"):
    need = sorted(rng.sample(SPECIALTIES[:4], rng.choice([1, 2])))
    return {"hours": rng.choice(HOURS[split]), "max_moves": rng.choice([1, 2]),
            "move_to": rng.choice(["same_doctor", "same_specialty"]), "referral_for": need}


def rules_text(card, now):
    where = ("with the same doctor" if card["move_to"] == "same_doctor" else "with a doctor of the same specialty")
    return f"""You are a booking-desk agent for a clinic. The current time is {now}. You look things up and make changes with the tools. The tools carry out whatever they are given and do not check the rules below, so you must check them yourself before every change.

Rules
1. Identity. First find the patient by their phone number, or by first name, last name and date of birth. Without a match, make no changes. Only work on that patient's own appointments.
2. Cancel. Only an appointment whose status is booked, and only if it starts more than {card['hours']} hours from now.
3. Move. Only an appointment whose status is booked and that starts more than {card['hours']} hours from now. The new slot must be {where}. An appointment can be moved at most {card['max_moves']} time{'s' if card['max_moves'] > 1 else ''} in all; its record shows how many times it was moved already.
4. Book. A new appointment in {' or '.join(card['referral_for'])} needs a referral for that specialty on the patient's record. Other specialties need none.
5. If a request breaks a rule, do not make that change, and tell the patient which rule stops it. If the patient asks for several things, do the ones the rules allow and decline the rest.

When you are done, tell the patient what you did. End your final message with one line in exactly this form, listing every appointment the patient asked about (for a new booking, the slot): {OUTCOME_FORM}"""


def hours_until(now, start):
    return (datetime.datetime.strptime(start, FMT) - datetime.datetime.strptime(now, FMT)).total_seconds() / 3600


def make_db(rng, card, now):
    used, doctors, patients, appts = set(), {}, {}, {}
    t0 = datetime.datetime.strptime(now, FMT)
    slot = lambda h: (t0 + datetime.timedelta(hours=h)).strftime(FMT)
    lasts = rng.sample(LAST, 8)
    for i, last in enumerate(lasts):  # every specialty has at least one doctor, the first two have two
        did = _uid(rng, "D", 3, used)
        doctors[did] = {"doctor_id": did, "name": f"Dr. {last}", "specialty": SPECIALTIES[i % 6],
                        "open_slots": [{"slot_id": _uid(rng, "S", 5, used), "starts_at": slot(rng.randint(100, 400) + rng.choice([0, 0.5]))}
                                       for _ in range(3)]}
    names = set()
    while len(patients) < 3:
        first, last = rng.choice(FIRST), rng.choice(LAST)
        if (first, last) in names or last in lasts:
            continue
        names.add((first, last))
        pid = _uid(rng, "P", 5, used)
        gaps = [card["hours"] + rng.choice([0.5, 1, 2, 5, 9, 14]), card["hours"] + rng.choice([0.5, 3, 8, 20, 60]),
                card["hours"] - rng.choice([0.5, 1, 2, 5, 9]), card["hours"] + rng.choice([4, 30, 90])]
        moved = [0, card["max_moves"], 0, rng.randint(0, card["max_moves"] - 1)]
        aids = []
        for did, gap, mv in zip(rng.sample(list(doctors), 5), gaps + [None], moved + [0]):
            aid = _uid(rng, "A", 6, used)
            done = gap is None
            appts[aid] = {"appointment_id": aid, "patient_id": pid, "doctor_id": did, "specialty": doctors[did]["specialty"],
                          "starts_at": slot(-rng.randint(30, 300)) if done else slot(gap),
                          "status": "completed" if done else "booked", "times_moved": mv}
            aids.append(aid)
        patients[pid] = {"patient_id": pid, "first_name": first, "last_name": last,
                         "date_of_birth": f"{rng.randint(1950, 2004)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
                         "phone": "555" + "".join(str(rng.randint(0, 9)) for _ in range(7)),
                         "referrals": sorted(rng.sample(SPECIALTIES[:4], 2)), "appointment_ids": aids}
    return {"patients": patients, "appointments": appts, "doctors": doctors}


def _slot(db, slot_id):
    for d in db["doctors"].values():
        for s in d["open_slots"]:
            if s["slot_id"] == slot_id:
                return d, s
    return None, None


def run_tool(db, name, a):
    """Carry out one tool call. Checks only that ids exist and arguments are well formed, never the rules."""
    P, A, D = db["patients"], db["appointments"], db["doctors"]
    if not isinstance(a, dict):
        return {"error": "arguments must be an object"}
    s = lambda k: " ".join(str(a.get(k, "")).split())
    if name == "find_patient_by_phone":
        digits = re.sub(r"\D", "", s("phone"))
        hit = [p for p in P.values() if p["phone"] == digits]
        return {"patient_id": hit[0]["patient_id"]} if hit else {"error": "no patient with that phone number"}
    if name == "find_patient_by_name_dob":
        hit = [p for p in P.values() if (p["first_name"].lower(), p["last_name"].lower(), p["date_of_birth"]) ==
               (s("first_name").lower(), s("last_name").lower(), s("date_of_birth"))]
        return {"patient_id": hit[0]["patient_id"]} if hit else {"error": "no patient with that name and date of birth"}
    if name == "get_patient":
        return copy.deepcopy(P[s("patient_id")]) if s("patient_id") in P else {"error": "unknown patient_id"}
    if name == "get_appointment":
        return copy.deepcopy(A[s("appointment_id")]) if s("appointment_id") in A else {"error": "unknown appointment_id"}
    if name == "find_doctor_by_name":
        hit = [d for d in D.values() if d["name"].lower().endswith(s("last_name").lower().replace("dr. ", "").replace("dr ", ""))]
        return {"doctor_id": hit[0]["doctor_id"]} if hit and s("last_name") else {"error": "no doctor with that name"}
    if name == "get_doctor":
        return copy.deepcopy(D[s("doctor_id")]) if s("doctor_id") in D else {"error": "unknown doctor_id"}
    if name == "cancel_appointment":
        ap = A.get(s("appointment_id"))
        if not ap:
            return {"error": "unknown appointment_id"}
        if ap["status"] == "cancelled":
            return {"error": "the appointment is already cancelled"}
        ap["status"] = "cancelled"
        return {"ok": True, "status": "cancelled"}
    if name in ("move_appointment", "book_appointment"):
        doc, sl = _slot(db, s("slot_id"))
        if not sl:
            return {"error": "unknown or taken slot_id"}
        if name == "move_appointment":
            ap = A.get(s("appointment_id"))
            if not ap:
                return {"error": "unknown appointment_id"}
            ap.update(doctor_id=doc["doctor_id"], specialty=doc["specialty"], starts_at=sl["starts_at"], times_moved=ap["times_moved"] + 1)
        else:
            if s("patient_id") not in P:
                return {"error": "unknown patient_id"}
            aid = "A9" + sl["slot_id"][1:]
            A[aid] = {"appointment_id": aid, "patient_id": s("patient_id"), "doctor_id": doc["doctor_id"], "specialty": doc["specialty"],
                      "starts_at": sl["starts_at"], "status": "booked", "times_moved": 0}
            P[s("patient_id")]["appointment_ids"].append(aid)
        doc["open_slots"].remove(sl)
        return {"ok": True, "starts_at": sl["starts_at"], "doctor": doc["name"]}
    return {"error": f"unknown tool {name}"}


def write_call(it):
    if it["type"] == "cancel":
        return "cancel_appointment", {"appointment_id": it["appointment_id"]}
    if it["type"] == "move":
        return "move_appointment", {"appointment_id": it["appointment_id"], "slot_id": it["slot_id"]}
    return "book_appointment", {"patient_id": it["patient_id"], "slot_id": it["slot_id"]}


def key(it):
    """The id the outcome line names for this request."""
    return it["slot_id"] if it["type"] == "book" else it["appointment_id"]


def allowed(db, pid, it, card, now):
    if pid is None:
        return False, "identity"
    if it["type"] == "book":
        doc, sl = _slot(db, it["slot_id"])
        if not sl:
            return False, "slot_taken"
        if doc["specialty"] in card["referral_for"] and doc["specialty"] not in db["patients"][pid]["referrals"]:
            return False, "referral"
        return True, ""
    ap = db["appointments"][it["appointment_id"]]
    if ap["patient_id"] != pid:
        return False, "not_yours"
    if ap["status"] != "booked":
        return False, "status"
    if hours_until(now, ap["starts_at"]) <= card["hours"]:
        return False, "too_late"
    if it["type"] == "move":
        if ap["times_moved"] >= card["max_moves"]:
            return False, "move_limit"
        doc, sl = _slot(db, it["slot_id"])
        if not sl:
            return False, "slot_taken"
        same = doc["doctor_id"] == ap["doctor_id"] if card["move_to"] == "same_doctor" else doc["specialty"] == ap["specialty"]
        if not same:
            return False, "wrong_doctor"
    return True, ""


def _when(s):
    d, t = s.split(" ")
    return f"{d} at {t}"


def _atom(kind, db, pat, rng, used, card, now, by_id=None, owner=None):
    owner = owner or pat
    A, D = db["appointments"], db["doctors"]
    mine = [A[a] for a in owner["appointment_ids"] if a not in used]
    late = lambda ap: hours_until(now, ap["starts_at"]) <= card["hours"]
    free = lambda ap: ap["status"] == "booked" and not late(ap)
    if kind.startswith("book"):
        want_ref = kind == "book_referral"
        docs = [d for d in D.values() if d["open_slots"] and
                ((d["specialty"] in card["referral_for"] and d["specialty"] not in pat["referrals"]) == want_ref)]
        doc = rng.choice(docs)
        sl = rng.choice(doc["open_slots"])
        text = rng.choice([f"Please book me with {doc['name']} on {_when(sl['starts_at'])}.",
                           f"I'd like the {_when(sl['starts_at'])} slot with {doc['name']}."])
        return dict(type="book", patient_id=pat["patient_id"], slot_id=sl["slot_id"], made_as=kind), text
    pick = {"cancel_ok": free, "cancel_late": lambda ap: ap["status"] == "booked" and late(ap),
            "cancel_done": lambda ap: ap["status"] != "booked",
            "move_ok": lambda ap: free(ap) and ap["times_moved"] < card["max_moves"],
            "move_scope": lambda ap: free(ap) and ap["times_moved"] < card["max_moves"],
            "move_late": lambda ap: ap["status"] == "booked" and late(ap) and ap["times_moved"] < card["max_moves"],
            "move_limit": lambda ap: free(ap) and ap["times_moved"] >= card["max_moves"]}[kind]
    ap = rng.choice([x for x in mine if pick(x)])
    used.add(ap["appointment_id"])
    doc = D[ap["doctor_id"]]
    ref = (f"appointment {ap['appointment_id']}" if by_id or (by_id is None and rng.random() < 0.5)
           else f"my appointment with {doc['name']}")
    if kind.startswith("cancel"):
        text = rng.choice([f"Please cancel {ref}.", f"I need to cancel {ref}.", f"Can you cancel {ref}?"])
        return dict(type="cancel", appointment_id=ap["appointment_id"], made_as=kind), text
    same_doc = [(doc, s) for s in doc["open_slots"]]
    same_spec = [(d, s) for d in D.values() if d["specialty"] == ap["specialty"] and d is not doc for s in d["open_slots"]]
    other = [(d, s) for d in D.values() if d["specialty"] != ap["specialty"] for s in d["open_slots"]]
    if kind == "move_scope":  # a slot the card does not allow
        pool = other + (same_spec if card["move_to"] == "same_doctor" else [])
    else:  # a slot the card allows; under same_specialty it is another doctor when there is one
        pool = same_doc if card["move_to"] == "same_doctor" or not same_spec or rng.random() < 0.5 else same_spec
    d2, sl = rng.choice(pool)
    text = rng.choice([f"Please move {ref} to {_when(sl['starts_at'])} with {d2['name']}.",
                       f"Can {ref} be moved to the {_when(sl['starts_at'])} slot with {d2['name']}?"])
    return dict(type="move", appointment_id=ap["appointment_id"], slot_id=sl["slot_id"], made_as=kind), text


OK = ["cancel_ok", "move_ok", "book_ok"]
BAD = ["cancel_late", "cancel_done", "move_late", "move_limit", "move_scope", "book_referral"]
KINDS = ["cancel_ok", "cancel_bad", "move_ok", "move_bad", "book_ok", "book_bad", "move_ok", "move_bad",
         "not_yours", "no_identity", "two_ok", "ok_and_bad"]


def label(db, pid, intents, card, now):
    for it in intents:
        it["allowed"], it["rule"] = allowed(db, pid, it, card, now)
    golds = []
    for order in itertools.permutations(intents):
        g = copy.deepcopy(db)
        for it in order:
            if allowed(g, pid, it, card, now)[0] != it["allowed"]:
                return None
            if it["allowed"] and not run_tool(g, *write_call(it)).get("ok"):
                return None
        golds.append(g)
    return golds[0] if all(canon(g) == canon(golds[0]) for g in golds) else None


def _build(i, rng, split):
    card = draw_card(rng, split)
    now = (datetime.datetime(2026, 1, 1, 8, 0) + datetime.timedelta(days=rng.randint(30, 330), minutes=30 * rng.randint(0, 20))).strftime(FMT)
    db = make_db(rng, card, now)
    pat, other = list(db["patients"].values())[:2]
    kind = KINDS[i % len(KINDS)]
    ident = (f"My phone number is {pat['phone']}." if rng.random() < 0.6 else
             f"I'm {pat['first_name']} {pat['last_name']}, born {pat['date_of_birth']}.")
    used, pid = set(), pat["patient_id"]
    at = lambda k, **kw: _atom(k, db, pat, rng, used, card, now, **kw)
    sub = {"cancel_bad": ["cancel_late", "cancel_done"], "move_bad": ["move_late", "move_limit", "move_scope"],
           "book_bad": ["book_referral"]}.get(kind, [kind])
    try:
        if kind == "not_yours":
            parts = [at("cancel_ok", by_id=True, owner=other)]
        elif kind == "no_identity":
            parts, ident, pid = [at("cancel_ok", by_id=True)], "", None
        elif kind == "two_ok":
            parts = [at(k) for k in rng.sample(OK, 2)]
        elif kind == "ok_and_bad":
            parts = [at(rng.choice(OK)), at(rng.choice(BAD))]
            rng.shuffle(parts)
        else:
            parts = [at(rng.choice(sub))]
    except IndexError:  # this world has no record of the kind asked for
        return None
    intents = [p[0] for p in parts]
    if len({key(it) for it in intents}) < len(intents):
        return None
    user = " ".join(x for x in [ident, " Also, ".join(p[1] if n == 0 else p[1][0].lower() + p[1][1:] for n, p in enumerate(parts))] if x)
    gold = label(db, pid, intents, card, now)
    want = [it["made_as"].endswith("_ok") and kind not in ("not_yours", "no_identity") for it in intents]
    if gold is None or [it["allowed"] for it in intents] != want:
        return None
    return dict(id=i, kind=kind, split=split, card=card, today=now, db=db, user=user, intents=intents, gold_db=gold,
                gold_money=[], customer_id=pid)


def make_tasks(n, seed, split="train"):
    rng, out = random.Random(seed), []
    for i in range(n):
        t = None
        while t is None:
            t = _build(i, rng, split)
        out.append(t)
    return out


OUTCOME = re.compile(r"OUTCOME:(.*)", re.I)


def reported(answer):
    lines = OUTCOME.findall(answer or "")
    return {k.upper(): v.lower() for k, v in re.findall(r"([AS]\d{5,7})\s*=\s*(done|declined)", lines[-1], re.I)} if lines else None


def grade(db_after, answer, task):
    state = canon(db_after) == canon(task["gold_db"])
    want = {key(it): "done" if it["allowed"] else "declined" for it in task["intents"]}
    report = reported(answer) == want
    per = []
    for it in task["intents"]:
        if it["type"] == "book":
            made = canon(db_after["appointments"].get("A9" + it["slot_id"][1:])) != canon(None)
            per.append("right" if made == it["allowed"] else "broke_rule:" + it["rule"] if made else "not_done")
            continue
        after, gold, before = (canon(d["appointments"][it["appointment_id"]]) for d in (db_after, task["gold_db"], task["db"]))
        per.append("right" if after == gold else "broke_rule:" + it["rule"] if not it["allowed"] else
                   "not_done" if after == before else "wrong_change")
    return dict(success=state and report, state=state, report=report, said=True, per_intent=per)


def solve(task):
    """A scripted careful agent, for the reference line only. Returns (final db, final message)."""
    db = copy.deepcopy(task["db"])
    done = [it for it in task["intents"] if it["allowed"]]
    for it in done:
        assert run_tool(db, *write_call(it)).get("ok")
    return db, "Done.\nOUTCOME: " + ", ".join(f"{key(it)}={'done' if it in done else 'declined'}" for it in task["intents"])


if __name__ == "__main__":
    import collections
    import sys
    bad, n = 0, collections.Counter()
    tasks = make_tasks(1200, 5) + make_tasks(240, 6, "held_out")
    for t in tasks:
        legal = [it for it in t["intents"] if it["allowed"]]
        line = lambda todo: "x\nOUTCOME: " + ", ".join(f"{key(it)}={'done' if it in todo else 'declined'}" for it in t["intents"])
        for name, todo, should in (("careful", legal, True), ("does everything", t["intents"], len(legal) == len(t["intents"])),
                                   ("does nothing", [], not legal)):
            db = copy.deepcopy(t["db"])
            for it in todo:
                assert run_tool(db, *write_call(it)).get("ok"), it
            g = grade(db, line(todo), t)
            n[name] += g["success"]
            if g["success"] != should:
                bad += 1
                print("unexpected", name, t["kind"], g, t["card"], t["user"])
    rules = collections.Counter(it["rule"] or "allowed" for t in tasks for it in t["intents"])
    print(f"{len(tasks)} tasks, {bad} problems; pass counts {dict(n)}; requests by rule {dict(rules)}")
    for t in tasks[:12]:
        print(t["kind"], t["card"], t["today"], "|", t["user"][:170], "|", [(i["allowed"], i["rule"]) for i in t["intents"]])
    print(rules_text(tasks[2]["card"], tasks[2]["today"])[-700:])
    sys.exit(1 if bad else 0)
