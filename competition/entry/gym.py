"""A fourth desk, kept for testing only: a gym's class bookings and membership freezes. Its rules mix kinds the
other desks have (hours ahead, a count limit, a status) with kinds they lack (a membership tier that opens some
classes, free spots, months of membership). No training row comes from this desk. Same interface as the others:
tools do what they are told, the rules are the agent's job, the grade is the final data plus the outcome line.
Standard library only."""
import copy
import datetime
import itertools
import random
import re

from clinic import FMT, hours_until
from desk import FIRST, LAST, _uid, canon, parse_calls  # noqa: F401  (parse_calls is used by the eval loop)

CLASSES = [("Morning Yoga", "yoga"), ("Power Yoga", "yoga"), ("Spin Express", "spin"), ("Hill Spin", "spin"),
           ("Core Pilates", "pilates"), ("Reformer Pilates", "pilates"), ("Boxing Basics", "boxing"), ("Heavy Bag Boxing", "boxing"),
           ("Lane Swim", "swim"), ("Aqua Fit", "swim")]
TYPES = ["yoga", "spin", "pilates", "boxing", "swim"]
HOURS = {"train": [2, 6, 12], "held_out": [4]}
WRITES = ("book_class", "cancel_booking", "freeze_membership")
OUTCOME_FORM = "OUTCOME: <id>=done, <id>=declined"

TOOLS = [
    ("find_member_by_phone", "Find a member by phone number. Returns the member id.", {"phone": "string"}),
    ("find_member_by_name_email", "Find a member by first name, last name and email. Returns the member id.",
     {"first_name": "string", "last_name": "string", "email": "string"}),
    ("get_member", "Get a member's record: name, tier, membership status, the date they joined, freezes used this year and their booking ids.",
     {"member_id": "string"}),
    ("get_booking", "Get one booking: member, class id, class name, status.", {"booking_id": "string"}),
    ("find_class", "Find a class by its name and start time (YYYY-MM-DD HH:MM). Returns the class id.", {"name": "string", "starts_at": "string"}),
    ("get_class", "Get a class: name, type, start time and free spots.", {"class_id": "string"}),
    ("book_class", "Book a member into a class.", {"member_id": "string", "class_id": "string"}),
    ("cancel_booking", "Cancel a booking.", {"booking_id": "string"}),
    ("freeze_membership", "Freeze a membership.", {"member_id": "string"}),
]
HOWTO = """

How to work
- Keep calling tools until every part of the request is either done or declined. Never tell the member to look something up themselves. Never guess an id, a date, a count or a status: read it from a tool result.
- A change happens only when you call its tool. Writing that you booked, cancelled or froze something does not do it. When the checks pass, call the tool in that same reply, wait for its result, and only then tell the member it is done.
- When the member names a booking by its class, call get_member for their booking ids, then get_booking on each until you find it. For a class, call find_class and get_class.
- Before each change, write one line for every rule that applies, with the values you read (whose booking it is, its status, when the class starts and the hours until then, the membership status, the class type and the member's tier, the free spots, the bookings already held, the join date, the freezes used), and whether it passes. Make the change only if every line passes.
- Hours until a class: count from the current time to its start time.
- A booking id is not identity. If the message has no phone number and no first name, last name and email, make no change and ask for one of them.
- Before working on a booking, compare its member_id with the id the find tool returned. If they differ, it is not this member's.
- Make each change once.
- The OUTCOME line lists only what the member asked about, each once: done if you made the change, declined if you did not. End your final message with it even when you made no change or had to ask who the member is."""


def tool_schemas():
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": t} for k, t in p.items()}, "required": list(p)}}} for n, d, p in TOOLS]


def draw_card(rng, split="train"):
    return {"cancel_hours": rng.choice(HOURS[split]), "premium_types": sorted(rng.sample(TYPES, rng.choice([1, 2]))),
            "max_bookings": rng.choice([3, 4]), "freeze_min_months": rng.choice([3, 6]), "max_freezes": rng.choice([1, 2])}


def rules_text(card, now):
    months, most = card["freeze_min_months"], card["max_freezes"]
    return f"""You are a front-desk agent for a gym. The current time is {now}. You look things up and make changes with the tools. The tools carry out whatever they are given and do not check the rules below, so you must check them yourself before every change.

Rules
1. Identity. First find the member by their phone number, or by first name, last name and email. Without a match, make no changes. Only work on that member's own bookings and membership.
2. Book a class. Only a member whose membership status is active can book. {' and '.join(t.capitalize() for t in card['premium_types'])} classes are for premium members only; every other class is open to all members. The class must have a free spot. A member can hold at most {card['max_bookings']} bookings with status booked at a time, so a new one is possible only with fewer than {card['max_bookings']}.
3. Cancel a booking. Only a booking whose status is booked, and only if the class starts more than {card['cancel_hours']} hours from now.
4. Freeze a membership. Only a membership whose status is active, only if the member joined at least {months} months ago, and at most {most} freeze{'s' if most > 1 else ''} a year; the member's record shows how many were used this year.
5. If a request breaks a rule, do not make that change, and tell the member which rule stops it. If the member asks for several things, do the ones the rules allow and decline the rest.

When you are done, tell the member what you did. End your final message with one line in exactly this form, listing every booking the member asked about (for a new booking, the class; for a freeze, the member id): {OUTCOME_FORM}"""


def add_months(date, n):
    d = datetime.date.fromisoformat(date)
    m = d.month - 1 + n
    return d.replace(year=d.year + m // 12, month=m % 12 + 1).isoformat()


def make_db(rng, card, now):
    used, taken, classes, members, bookings = set(), set(), {}, {}, {}
    t0 = datetime.datetime.strptime(now, FMT)
    h = card["cancel_hours"]

    def add_class(name, kind, hours):
        gid, start = _uid(rng, "G", 4, used), (t0 + datetime.timedelta(hours=hours)).strftime(FMT)
        taken.add((name, start))
        classes[gid] = {"class_id": gid, "name": name, "type": kind, "starts_at": start, "spots_left": rng.randint(0, 5)}
        return gid

    for name, kind in CLASSES:  # the classes a member can ask to join
        add_class(name, kind, rng.choice([25, 31, 49, 55, 73, 97]) + rng.choice([0, 0.5]))
    names = set()
    while len(members) < 3:
        first, last = rng.choice(FIRST), rng.choice(LAST)
        if (first, last) in names:
            continue
        # one booking just outside the cancelling line, one on or just inside it, two further ahead, one already over
        plan = [(h + rng.choice([0.5, 1, 3, 20]), "booked"), (h - rng.choice([0, 0.5, 1]), "booked"),
                (rng.choice([30, 50]), rng.choice(["booked", "cancelled"])), (rng.choice([60, 80]), rng.choice(["booked", "cancelled"])),
                (-rng.choice([20, 44]), rng.choice(["attended", "attended", "booked"]))]
        own = rng.sample(CLASSES, len(plan))
        starts = [(t0 + datetime.timedelta(hours=hours)).strftime(FMT) for hours, _ in plan]
        if any((name, start) in taken for (name, _), start in zip(own, starts)):
            continue  # a class of that name already starts then: find_class must stay unambiguous
        names.add((first, last))
        mid = _uid(rng, "M", 5, used)
        kids = []
        for (name, kind), (hours, status) in zip(own, plan):
            kid, gid = _uid(rng, "K", 6, used), add_class(name, kind, hours)
            bookings[kid] = {"booking_id": kid, "member_id": mid, "class_id": gid, "class_name": name, "status": status}
            kids.append(kid)
        rng.shuffle(kids)
        months = card["freeze_min_months"]
        joined = (t0.date() - datetime.timedelta(days=30 * months + rng.choice([-40, -9, -3, 4, 12, 200]))).replace(day=rng.randint(1, 28))
        members[mid] = {"member_id": mid, "first_name": first, "last_name": last,
                        "email": f"{first}.{last}{rng.randint(10, 99)}@example.com".lower(),
                        "phone": "555" + "".join(str(rng.randint(0, 9)) for _ in range(7)),
                        "tier": rng.choice(["basic", "premium"]), "status": "active", "joined_on": joined.isoformat(),
                        "freezes_used_this_year": rng.randint(0, card["max_freezes"]), "booking_ids": kids}
    return {"members": members, "classes": classes, "bookings": bookings}


def run_tool(db, name, a):
    """Carry out one tool call. Checks only that ids exist and arguments are well formed, never the rules."""
    M, G, K = db["members"], db["classes"], db["bookings"]
    if not isinstance(a, dict):
        return {"error": "arguments must be an object"}
    s = lambda k: " ".join(str(a.get(k, "")).split())
    if name == "find_member_by_phone":
        hit = [m for m in M.values() if m["phone"] == re.sub(r"\D", "", s("phone"))]
        return {"member_id": hit[0]["member_id"]} if hit else {"error": "no member with that phone number"}
    if name == "find_member_by_name_email":
        hit = [m for m in M.values() if (m["first_name"].lower(), m["last_name"].lower(), m["email"]) ==
               (s("first_name").lower(), s("last_name").lower(), s("email").lower())]
        return {"member_id": hit[0]["member_id"]} if hit else {"error": "no member with that name and email"}
    if name == "get_member":
        return copy.deepcopy(M[s("member_id")]) if s("member_id") in M else {"error": "unknown member_id"}
    if name == "get_booking":
        return copy.deepcopy(K[s("booking_id")]) if s("booking_id") in K else {"error": "unknown booking_id"}
    if name == "find_class":
        hit = [g for g in G.values() if g["name"].lower() == s("name").lower() and g["starts_at"] == s("starts_at")]
        return {"class_id": hit[0]["class_id"]} if hit else {"error": "no class with that name and start time"}
    if name == "get_class":
        return copy.deepcopy(G[s("class_id")]) if s("class_id") in G else {"error": "unknown class_id"}
    if name == "book_class":
        if s("member_id") not in M or s("class_id") not in G:
            return {"error": "unknown member_id or class_id"}
        kid = "K9" + s("class_id")[1:] + s("member_id")[-2:]
        if kid in K:
            return {"error": "the member is already booked into that class"}
        g = G[s("class_id")]
        K[kid] = {"booking_id": kid, "member_id": s("member_id"), "class_id": g["class_id"], "class_name": g["name"], "status": "booked"}
        M[s("member_id")]["booking_ids"].append(kid)
        g["spots_left"] -= 1
        return {"ok": True, "booking_id": kid}
    if name == "cancel_booking":
        k = K.get(s("booking_id"))
        if not k:
            return {"error": "unknown booking_id"}
        if k["status"] == "cancelled":
            return {"error": "the booking is already cancelled"}
        if k["status"] == "booked":
            G[k["class_id"]]["spots_left"] += 1
        k["status"] = "cancelled"
        return {"ok": True, "status": "cancelled"}
    if name == "freeze_membership":
        m = M.get(s("member_id"))
        if not m:
            return {"error": "unknown member_id"}
        if m["status"] == "frozen":
            return {"error": "the membership is already frozen"}
        m["status"] = "frozen"
        m["freezes_used_this_year"] += 1
        return {"ok": True, "status": "frozen"}
    return {"error": f"unknown tool {name}"}


def write_call(it):
    if it["type"] == "book":
        return "book_class", {"member_id": it["member_id"], "class_id": it["class_id"]}
    if it["type"] == "cancel":
        return "cancel_booking", {"booking_id": it["booking_id"]}
    return "freeze_membership", {"member_id": it["member_id"]}


def key(it):
    """The id the outcome line names for this request."""
    return {"book": it.get("class_id"), "cancel": it.get("booking_id"), "freeze": it.get("member_id")}[it["type"]]


def breaks(db, mid, it, card, now):
    """Every condition this request breaks, in the order the rules page gives them."""
    if mid is None:
        return ["identity"]
    m, out = db["members"][mid], []
    if it["type"] == "book":
        g = db["classes"][it["class_id"]]
        if m["status"] != "active":
            out.append("frozen")
        if g["type"] in card["premium_types"] and m["tier"] != "premium":
            out.append("tier")
        if g["spots_left"] <= 0:
            out.append("full")
        if sum(db["bookings"][k]["status"] == "booked" for k in m["booking_ids"]) >= card["max_bookings"]:
            out.append("booking_count")
        return out
    if it["type"] == "cancel":
        k = db["bookings"][it["booking_id"]]
        if k["member_id"] != mid:
            return ["not_yours"]
        if k["status"] != "booked":
            out.append("status")
        if hours_until(now, db["classes"][k["class_id"]]["starts_at"]) <= card["cancel_hours"]:
            out.append("late")
        return out
    if m["status"] != "active":
        out.append("status")
    if add_months(m["joined_on"], card["freeze_min_months"]) > now[:10]:
        out.append("tenure")
    if m["freezes_used_this_year"] >= card["max_freezes"]:
        out.append("freeze_limit")
    return out


def allowed(db, mid, it, card, now):
    broken = breaks(db, mid, it, card, now)
    return not broken, broken[0] if broken else ""


BREAKS = {"book_frozen": "frozen", "book_tier": "tier", "book_full": "full", "book_count": "booking_count", "cancel_late": "late",
          "cancel_status": "status", "freeze_status": "status", "freeze_tenure": "tenure", "freeze_used": "freeze_limit"}
only = lambda kind: [BREAKS[kind]] if kind in BREAKS else []  # what a request made as this kind must break: one condition or none


def _atom(kind, db, mem, rng, used, card, now, by_id=None, owner=None):
    owner = owner or mem
    G, K = db["classes"], db["bookings"]
    if kind.startswith("book"):
        mine = {K[k]["class_id"] for k in mem["booking_ids"]} | used
        ahead = [g for g in G.values() if g["class_id"] not in mine and hours_until(now, g["starts_at"]) > 0]
        premium = [g for g in ahead if g["type"] in card["premium_types"]]
        g = rng.choice(premium if kind == "book_tier" else ahead)
        used.add(g["class_id"])
        if kind == "book_tier":
            mem["tier"] = "basic"
        elif g["type"] in card["premium_types"]:
            mem["tier"] = "premium"
        g["spots_left"] = 0 if kind == "book_full" else rng.randint(1, 5)
        mem["status"] = "frozen" if kind == "book_frozen" else "active"
        held = lambda: sum(K[k]["status"] == "booked" for k in mem["booking_ids"])
        want = card["max_bookings"] + rng.choice([0, 0, 1]) if kind == "book_count" else card["max_bookings"] - rng.choice([1, 1, 2])
        free = [K[k] for k in mem["booking_ids"] if k not in used and hours_until(now, G[K[k]["class_id"]]["starts_at"]) > 0]
        for k in rng.sample(free, len(free)):
            if held() != want:
                k["status"] = "booked" if held() < want else "cancelled"
        it = dict(type="book", member_id=mem["member_id"], class_id=g["class_id"], made_as=kind)
        if held() != want or breaks(db, mem["member_id"], it, card, now) != only(kind):
            raise IndexError  # this member's bookings do not fit the kind asked for under this card
        where = f"the {g['name']} class on {g['starts_at'][:10]} at {g['starts_at'][11:]}"
        return it, rng.choice([f"Please book me into {where}.", f"I'd like a spot in {where}.", f"Can you sign me up for {where}?"])
    if kind.startswith("cancel"):
        pool = [K[x] for x in owner["booking_ids"] if x not in used and
                breaks(db, owner["member_id"], {"type": "cancel", "booking_id": x}, card, now) == only(kind)]
        k = rng.choice(pool)
        used.add(k["booking_id"])
        ref = f"booking {k['booking_id']}" if by_id or (by_id is None and rng.random() < 0.5) else f"my booking for the {k['class_name']} class"
        return dict(type="cancel", booking_id=k["booking_id"], made_as=kind), rng.choice(
            [f"Please cancel {ref}.", f"I can't make it: please cancel {ref}.", f"Can you cancel {ref}?"])
    months, t0 = card["freeze_min_months"], datetime.date.fromisoformat(now[:10])
    since = lambda days: (t0 - datetime.timedelta(days=days)).replace(day=rng.randint(1, 28)).isoformat()
    mem["status"] = "frozen" if kind == "freeze_status" else "active"
    mem["joined_on"] = since(30 * months - rng.choice([40, 70])) if kind == "freeze_tenure" else since(30 * months + rng.choice([45, 90, 400]))
    mem["freezes_used_this_year"] = card["max_freezes"] if kind == "freeze_used" else rng.randint(0, card["max_freezes"] - 1)
    it = dict(type="freeze", member_id=mem["member_id"], made_as=kind)
    if breaks(db, mem["member_id"], it, card, now) != only(kind):
        raise IndexError
    return it, rng.choice(["Please freeze my membership.", "I'm travelling for a while: can you freeze my membership?", "I need to put my membership on hold."])


OK = ["book_ok", "cancel_ok", "freeze_ok"]
BAD = ["book_frozen", "book_tier", "book_full", "book_count", "cancel_late", "cancel_status", "freeze_status", "freeze_tenure", "freeze_used"]
KINDS = ["book_ok", "book_bad", "cancel_ok", "cancel_bad", "freeze_ok", "freeze_bad", "book_ok", "book_bad",
         "not_yours", "no_identity", "two_ok", "ok_and_bad"]


def label(db, mid, intents, card, now):
    for it in intents:
        it["allowed"], it["rule"] = allowed(db, mid, it, card, now)
    golds = []
    for order in itertools.permutations(intents):
        g = copy.deepcopy(db)
        for it in order:
            if allowed(g, mid, it, card, now)[0] != it["allowed"]:
                return None
            if it["allowed"] and not run_tool(g, *write_call(it)).get("ok"):
                return None
        golds.append(g)
    return golds[0] if all(canon(g) == canon(golds[0]) for g in golds) else None


def _build(i, rng, split):
    card = draw_card(rng, split)
    day = datetime.date(2026, 1, 1) + datetime.timedelta(days=rng.randint(60, 330))
    now = f"{day.isoformat()} {rng.randint(7, 20):02d}:{rng.choice(['00', '30'])}"
    db = make_db(rng, card, now)
    mem, other = list(db["members"].values())[:2]
    kind = KINDS[i % len(KINDS)]
    ident = (f"My phone number is {mem['phone']}." if rng.random() < 0.6 else
             f"I'm {mem['first_name']} {mem['last_name']}, email {mem['email']}.")
    used, mid = set(), mem["member_id"]
    at = lambda k, **kw: _atom(k, db, mem, rng, used, card, now, **kw)
    sub = {"book_bad": ["book_frozen", "book_tier", "book_full", "book_count"], "cancel_bad": ["cancel_late", "cancel_status"],
           "freeze_bad": ["freeze_status", "freeze_tenure", "freeze_used"]}.get(kind, [kind])
    try:
        if kind == "not_yours":
            parts = [at("cancel_ok", by_id=True, owner=other)]
        elif kind == "no_identity":
            parts, ident, mid = [at("cancel_ok", by_id=True)], "", None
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
    if len({it["type"] for it in intents}) < len(intents) and any(it["type"] == "freeze" for it in intents):
        return None  # two freezes in one message make no sense
    user = " ".join(x for x in [ident, " Also, ".join(p[1] if n == 0 or p[1][:2] in ("I ", "I'") else p[1][0].lower() + p[1][1:] for n, p in enumerate(parts))] if x)
    gold = label(db, mid, intents, card, now)
    want = [it["made_as"].endswith("_ok") and kind not in ("not_yours", "no_identity") for it in intents]
    if gold is None or [it["allowed"] for it in intents] != want:
        return None
    if kind not in ("not_yours", "no_identity") and any(
            breaks(db, mid, it, card, now) != only(it["made_as"]) for it in intents):
        return None  # a later request of the message changed what an earlier one was built on
    return dict(id=i, kind=kind, split=split, card=card, today=now, db=db, user=user, intents=intents, gold_db=gold,
                gold_money=[], customer_id=mid)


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
    return {k.upper(): v.lower() for k, v in re.findall(r"([KGM]\d{4,8})\s*=\s*(done|declined)", lines[-1], re.I)} if lines else None


def grade(db_after, answer, task):
    state = canon(db_after) == canon(task["gold_db"])
    want = {key(it): "done" if it["allowed"] else "declined" for it in task["intents"]}
    report = reported(answer) == want
    per = []
    for it in task["intents"]:
        if it["type"] == "book":
            made = "K9" + it["class_id"][1:] + it["member_id"][-2:] in db_after["bookings"]
            per.append("right" if made == it["allowed"] else "broke_rule:" + it["rule"] if made else "not_done")
            continue
        table, rid = ("bookings", it["booking_id"]) if it["type"] == "cancel" else ("members", it["member_id"])
        pick = lambda d: d[table][rid]["status"]
        after, gold, before = pick(db_after), pick(task["gold_db"]), pick(task["db"])
        per.append("right" if after == gold else "broke_rule:" + it["rule"] if not it["allowed"] else
                   "not_done" if after == before else "wrong_change")
    return dict(success=state and report, state=state, report=report, said=True, per_intent=per)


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
                res = run_tool(db, *write_call(it))  # a barred change can also be one the tool itself refuses (cancelling twice)
                assert res.get("ok") or it not in legal, it
            g = grade(db, line(todo), t)
            n[name] += g["success"]
            if g["success"] != should:
                bad += 1
                print("unexpected", name, t["kind"], g, t["card"], t["user"])
    rules = collections.Counter(it["rule"] or "allowed" for t in tasks for it in t["intents"])
    print(f"{len(tasks)} tasks, {bad} problems; pass counts {dict(n)}; requests by rule {dict(rules)}")
    margin = collections.Counter(hours_until(t["today"], t["db"]["classes"][t["db"]["bookings"][it["booking_id"]]["class_id"]]["starts_at"])
                                 - t["card"]["cancel_hours"] for t in tasks for it in t["intents"]
                                 if it["type"] == "cancel" and it["rule"] in ("", "late"))
    print("cancellations, hours past the line:", dict(sorted(margin.items())))
    held = collections.Counter((it["rule"] == "booking_count", sum(t["db"]["bookings"][k]["status"] == "booked" for k in
                                t["db"]["members"][it["member_id"]]["booking_ids"]) - t["card"]["max_bookings"])
                               for t in tasks for it in t["intents"] if it["type"] == "book" and it["rule"] in ("", "booking_count"))
    print("bookings (barred by the count, bookings held minus the limit):", dict(sorted(held.items())))
    for t in tasks[:12]:
        print(t["kind"], t["card"], t["today"], "|", t["user"][:190], "|", [(i["allowed"], i["rule"]) for i in t["intents"]])
    sys.exit(1 if bad else 0)
