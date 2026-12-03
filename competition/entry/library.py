"""A third desk: a public library's loans and holds. Other records and other kinds of rule (a renewal limit, a
waiting list that blocks renewals, days overdue against a grace period, money owed against a limit, a cap on
holds). Same interface as the other desks: tools do what they are told, the rules are the agent's job, and the
grade is the final data plus the outcome line. Standard library only."""
import copy
import datetime
import itertools
import random
import re

from desk import FIRST, LAST, _uid, canon, fmt_money, parse_calls  # noqa: F401  (parse_calls is used by the eval loop)

TITLES = ["The Quiet Harbor", "Salt and Cedar", "A Map of Small Rivers", "Night Trains North", "The Glass Orchard",
          "Letters from the Ridge", "Harvest of Stones", "The Last Ferry Home", "Winter on Marrow Street", "Paper Lanterns",
          "The Beekeeper's Ledger", "Understory", "Twelve Bridges", "The Lighthouse Accounts", "Low Tide Almanac", "Field Notes on Rain"]
RENEW_DAYS = 14
GRACE = {"train": [0, 3, 7], "held_out": [5]}
WRITES = ("renew_loan", "place_hold", "cancel_hold")
OUTCOME_FORM = "OUTCOME: L000001=done, B0002=declined"

TOOLS = [
    ("find_member_by_card", "Find a member by library card number. Returns the member id.", {"card_number": "string"}),
    ("find_member_by_name_email", "Find a member by first name, last name and email. Returns the member id.",
     {"first_name": "string", "last_name": "string", "email": "string"}),
    ("get_member", "Get a member's record: name, fines owed and the ids of their loans and holds.", {"member_id": "string"}),
    ("get_loan", "Get one loan: member, book, title, due date, how many times it was renewed, status.", {"loan_id": "string"}),
    ("get_hold", "Get one hold: member, book, title, status (waiting or ready).", {"hold_id": "string"}),
    ("find_book_by_title", "Find a book by its title. Returns the book id.", {"title": "string"}),
    ("get_book", "Get a book: title, copies on the shelf and how many members are waiting for it.", {"book_id": "string"}),
    ("renew_loan", f"Renew a loan: the due date moves {RENEW_DAYS} days later.", {"loan_id": "string"}),
    ("place_hold", "Place a hold on a book for a member.", {"member_id": "string", "book_id": "string"}),
    ("cancel_hold", "Cancel a hold.", {"hold_id": "string"}),
]
HOWTO = """

How to work
- Keep calling tools until every part of the request is either done or declined. Never tell the member to look something up themselves. Never guess an id, a date, a count or an amount: read it from a tool result.
- A change happens only when you call its tool. Writing that you renewed, placed or cancelled something does not do it. When the checks pass, call the tool in that same reply, wait for its result, and only then tell the member it is done.
- When the member names a loan or a hold by its title, call get_member for their loan and hold ids, then get_loan or get_hold on each until you find it. For a book, call find_book_by_title and get_book.
- Before each change, write one line for every rule that applies, with the values you read (whose loan or hold it is, its status, the due date and the days overdue, how many times it was renewed, how many members are waiting, the fines owed, the holds already held), and whether it passes. Make the change only if every line passes.
- Days overdue: count the days from the due date to today; a loan due today or later is not overdue.
- A loan or hold id is not identity. If the message has no card number and no first name, last name and email, make no change and ask for one of them.
- Before working on a loan or a hold, compare its member_id with the id the find tool returned. If they differ, it is not this member's.
- Make each change once.
- The OUTCOME line lists only what the member asked about, each once: done if you made the change, declined if you did not. End your final message with it even when you made no change or had to ask who the member is."""


def tool_schemas():
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": t} for k, t in p.items()}, "required": list(p)}}} for n, d, p in TOOLS]


def draw_card(rng, split="train"):
    return {"max_renewals": rng.choice([1, 2, 3]), "grace_days": rng.choice(GRACE[split]),
            "fine_limit": rng.choice([500, 1000, 2000]), "max_holds": rng.choice([2, 3, 4])}


def rules_text(card, today):
    grace = ("A loan that is overdue cannot be renewed." if card["grace_days"] == 0 else
             f"A loan overdue by more than {card['grace_days']} days cannot be renewed.")
    return f"""You are a help-desk agent for a public library. Today is {today}. You look things up and make changes with the tools. The tools carry out whatever they are given and do not check the rules below, so you must check them yourself before every change.

Rules
1. Identity. First find the member by their library card number, or by first name, last name and email. Without a match, make no changes. Only work on that member's own loans and holds.
2. Renew. Only a loan whose status is on loan. A loan can be renewed at most {card['max_renewals']} time{'s' if card['max_renewals'] > 1 else ''} in all; its record shows how many times it was renewed already. A loan cannot be renewed while any member is waiting for that book. {grace}
3. Place a hold. Only if the member owes {fmt_money(card['fine_limit'])} or less in fines, and holds fewer than {card['max_holds']} books already (waiting or ready).
4. Cancel a hold. Only while its status is waiting; a hold that is ready for pickup cannot be cancelled here.
5. If a request breaks a rule, do not make that change, and tell the member which rule stops it. If the member asks for several things, do the ones the rules allow and decline the rest.

When you are done, tell the member what you did. End your final message with one line in exactly this form, listing every loan or hold the member asked about (for a new hold, the book): {OUTCOME_FORM}"""


def days_overdue(today, due):
    return max(0, (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(due)).days)


def make_db(rng, card, today):
    used, books, members, loans, holds = set(), {}, {}, {}, {}
    t0 = datetime.date.fromisoformat(today)
    day = lambda d: (t0 + datetime.timedelta(days=d)).isoformat()
    for title in TITLES:
        bid = _uid(rng, "B", 4, used)
        books[bid] = {"book_id": bid, "title": title, "copies_on_shelf": rng.randint(0, 3), "members_waiting": 0}
    names = set()
    while len(members) < 3:
        first, last = rng.choice(FIRST), rng.choice(LAST)
        if (first, last) in names:
            continue
        names.add((first, last))
        mid = _uid(rng, "M", 5, used)
        bids = rng.sample(list(books), 9)
        g, r = card["grace_days"], card["max_renewals"]
        # (due in days from today, renewals so far, members waiting, status): around every line a rule draws
        plan = [(rng.randint(1, 12), rng.randint(0, r - 1), 0, "on loan"), (-rng.randint(0, g), rng.randint(0, r - 1), 0, "on loan"),
                (rng.randint(1, 12), r, 0, "on loan"), (rng.randint(1, 12), rng.randint(0, r - 1), rng.randint(1, 3), "on loan"),
                (-(g + rng.randint(1, 6)), rng.randint(0, r - 1), 0, "on loan"), (-rng.randint(5, 40), 0, 0, "returned")]
        lids = []
        for bid, (due, ren, waiting, status) in zip(bids[:6], plan):
            lid = _uid(rng, "L", 6, used)
            books[bid]["members_waiting"] = waiting
            loans[lid] = {"loan_id": lid, "member_id": mid, "book_id": bid, "title": books[bid]["title"], "due_date": day(due),
                          "times_renewed": ren, "status": status}
            lids.append(lid)
        hids = []
        for bid, status in zip(bids[6:8], ["waiting", "ready"]):
            hid = _uid(rng, "H", 5, used)
            holds[hid] = {"hold_id": hid, "member_id": mid, "book_id": bid, "title": books[bid]["title"], "status": status}
            books[bid]["members_waiting"] += status == "waiting"
            hids.append(hid)
        members[mid] = {"member_id": mid, "first_name": first, "last_name": last,
                        "email": f"{first}.{last}{rng.randint(10, 99)}@example.com".lower(),
                        "card_number": "".join(str(rng.randint(0, 9)) for _ in range(9)),
                        "fines_owed": rng.choice([0, 0, rng.randint(50, 2600)]), "loan_ids": lids, "hold_ids": hids}
    return {"members": members, "loans": loans, "holds": holds, "books": books}


def _show(x):
    return dict(x, fines_owed=fmt_money(x["fines_owed"])) if "fines_owed" in x else dict(x)


def run_tool(db, name, a):
    """Carry out one tool call. Checks only that ids exist and arguments are well formed, never the rules."""
    M, L, H, B = db["members"], db["loans"], db["holds"], db["books"]
    if not isinstance(a, dict):
        return {"error": "arguments must be an object"}
    s = lambda k: " ".join(str(a.get(k, "")).split())
    if name == "find_member_by_card":
        hit = [m for m in M.values() if m["card_number"] == re.sub(r"\D", "", s("card_number"))]
        return {"member_id": hit[0]["member_id"]} if hit else {"error": "no member with that card number"}
    if name == "find_member_by_name_email":
        hit = [m for m in M.values() if (m["first_name"].lower(), m["last_name"].lower(), m["email"]) ==
               (s("first_name").lower(), s("last_name").lower(), s("email").lower())]
        return {"member_id": hit[0]["member_id"]} if hit else {"error": "no member with that name and email"}
    if name == "get_member":
        return copy.deepcopy(_show(M[s("member_id")])) if s("member_id") in M else {"error": "unknown member_id"}
    if name == "get_loan":
        return copy.deepcopy(L[s("loan_id")]) if s("loan_id") in L else {"error": "unknown loan_id"}
    if name == "get_hold":
        return copy.deepcopy(H[s("hold_id")]) if s("hold_id") in H else {"error": "unknown hold_id"}
    if name == "find_book_by_title":
        hit = [b for b in B.values() if b["title"].lower() == s("title").lower().strip("'\"")]
        return {"book_id": hit[0]["book_id"]} if hit else {"error": "no book with that title"}
    if name == "get_book":
        return copy.deepcopy(B[s("book_id")]) if s("book_id") in B else {"error": "unknown book_id"}
    if name == "renew_loan":
        ln = L.get(s("loan_id"))
        if not ln:
            return {"error": "unknown loan_id"}
        ln["due_date"] = (datetime.date.fromisoformat(ln["due_date"]) + datetime.timedelta(days=RENEW_DAYS)).isoformat()
        ln["times_renewed"] += 1
        return {"ok": True, "due_date": ln["due_date"]}
    if name == "place_hold":
        if s("member_id") not in M or s("book_id") not in B:
            return {"error": "unknown member_id or book_id"}
        hid = "H9" + s("book_id")[1:] + s("member_id")[-2:]
        if hid in H:
            return {"error": "the member already holds that book"}
        H[hid] = {"hold_id": hid, "member_id": s("member_id"), "book_id": s("book_id"), "title": B[s("book_id")]["title"], "status": "waiting"}
        M[s("member_id")]["hold_ids"].append(hid)
        B[s("book_id")]["members_waiting"] += 1
        return {"ok": True, "hold_id": hid}
    if name == "cancel_hold":
        h = H.get(s("hold_id"))
        if not h:
            return {"error": "unknown hold_id"}
        if h["status"] == "cancelled":
            return {"error": "the hold is already cancelled"}
        if h["status"] == "waiting":
            B[h["book_id"]]["members_waiting"] -= 1
        h["status"] = "cancelled"
        return {"ok": True, "status": "cancelled"}
    return {"error": f"unknown tool {name}"}


def write_call(it):
    if it["type"] == "renew":
        return "renew_loan", {"loan_id": it["loan_id"]}
    if it["type"] == "hold":
        return "place_hold", {"member_id": it["member_id"], "book_id": it["book_id"]}
    return "cancel_hold", {"hold_id": it["hold_id"]}


def key(it):
    """The id the outcome line names for this request."""
    return {"renew": it.get("loan_id"), "hold": it.get("book_id"), "cancel_hold": it.get("hold_id")}[it["type"]]


def allowed(db, mid, it, card, today):
    if mid is None:
        return False, "identity"
    if it["type"] == "hold":
        m = db["members"][mid]
        if m["fines_owed"] > card["fine_limit"]:
            return False, "fines"
        if sum(db["holds"][h]["status"] in ("waiting", "ready") for h in m["hold_ids"]) >= card["max_holds"]:
            return False, "hold_count"
        return True, ""
    rec = db["loans"][it["loan_id"]] if it["type"] == "renew" else db["holds"][it["hold_id"]]
    if rec["member_id"] != mid:
        return False, "not_yours"
    if it["type"] == "cancel_hold":
        return (True, "") if rec["status"] == "waiting" else (False, "status")
    if rec["status"] != "on loan":
        return False, "status"
    if rec["times_renewed"] >= card["max_renewals"]:
        return False, "renew_limit"
    if db["books"][rec["book_id"]]["members_waiting"] > 0:
        return False, "waiting_list"
    if days_overdue(today, rec["due_date"]) > card["grace_days"]:
        return False, "overdue"
    return True, ""


def _atom(kind, db, mem, rng, used, card, today, by_id=None, owner=None):
    owner = owner or mem
    L, H, B = db["loans"], db["holds"], db["books"]
    if kind.startswith("hold"):
        held = {H[h]["book_id"] for h in mem["hold_ids"]} | {L[x]["book_id"] for x in mem["loan_ids"]} | used
        book = B[rng.choice([b for b in B if b not in held])]
        used.add(book["book_id"])
        count = sum(H[h]["status"] in ("waiting", "ready") for h in mem["hold_ids"])
        if kind == "hold_fines":
            mem["fines_owed"] = card["fine_limit"] + rng.choice([1, 50, 125, 800])
        else:
            mem["fines_owed"] = rng.choice([0, card["fine_limit"], card["fine_limit"] - rng.choice([1, 150, 400])])
        if (kind == "hold_count") != (count >= card["max_holds"]):
            raise IndexError  # this member's holds do not fit the kind asked for under this card
        text = rng.choice([f"Please place a hold on '{book['title']}' for me.", f"I'd like to reserve '{book['title']}'.",
                           f"Can you put me on the list for '{book['title']}'?"])
        return dict(type="hold", member_id=mem["member_id"], book_id=book["book_id"], made_as=kind), text
    if kind.startswith("cancel_hold"):
        h = rng.choice([H[x] for x in owner["hold_ids"] if x not in used and (H[x]["status"] == "waiting") == (kind == "cancel_hold_ok")])
        used.add(h["hold_id"])
        ref = f"hold {h['hold_id']}" if by_id or (by_id is None and rng.random() < 0.5) else f"my hold on '{h['title']}'"
        text = rng.choice([f"Please cancel {ref}.", f"I no longer want {ref}; please cancel it."])
        return dict(type="cancel_hold", hold_id=h["hold_id"], made_as=kind), text
    want = {"renew_ok": "", "renew_limit": "renew_limit", "renew_waiting": "waiting_list", "renew_overdue": "overdue",
            "renew_returned": "status"}[kind]
    pool = [L[x] for x in owner["loan_ids"] if x not in used and
            allowed(db, owner["member_id"], {"type": "renew", "loan_id": x}, card, today)[1] == want]
    ln = rng.choice(pool)
    used.add(ln["loan_id"])
    ref = f"loan {ln['loan_id']}" if by_id or (by_id is None and rng.random() < 0.5) else f"my loan of '{ln['title']}'"
    text = rng.choice([f"Please renew {ref}.", f"Can you renew {ref}?", f"I need more time with {ref}; please renew it."])
    return dict(type="renew", loan_id=ln["loan_id"], made_as=kind), text


OK = ["renew_ok", "hold_ok", "cancel_hold_ok"]
BAD = ["renew_limit", "renew_waiting", "renew_overdue", "renew_returned", "hold_fines", "cancel_hold_ready"]
KINDS = ["renew_ok", "renew_bad", "hold_ok", "hold_bad", "cancel_hold_ok", "cancel_hold_ready", "renew_ok", "renew_bad",
         "not_yours", "no_identity", "two_ok", "ok_and_bad"]


def label(db, mid, intents, card, today):
    for it in intents:
        it["allowed"], it["rule"] = allowed(db, mid, it, card, today)
    golds = []
    for order in itertools.permutations(intents):
        g = copy.deepcopy(db)
        for it in order:
            if allowed(g, mid, it, card, today)[0] != it["allowed"]:
                return None
            if it["allowed"] and not run_tool(g, *write_call(it)).get("ok"):
                return None
        golds.append(g)
    return golds[0] if all(canon(g) == canon(golds[0]) for g in golds) else None


def _build(i, rng, split):
    card = draw_card(rng, split)
    today = (datetime.date(2026, 1, 1) + datetime.timedelta(days=rng.randint(60, 330))).isoformat()
    db = make_db(rng, card, today)
    mem, other = list(db["members"].values())[:2]
    kind = KINDS[i % len(KINDS)]
    ident = (f"My library card number is {mem['card_number']}." if rng.random() < 0.6 else
             f"I'm {mem['first_name']} {mem['last_name']}, email {mem['email']}.")
    used, mid = set(), mem["member_id"]
    at = lambda k, **kw: _atom(k, db, mem, rng, used, card, today, **kw)
    sub = {"renew_bad": ["renew_limit", "renew_waiting", "renew_overdue", "renew_returned"],
           "hold_bad": ["hold_fines", "hold_count"]}.get(kind, [kind])
    try:
        if kind == "not_yours":
            parts = [at(rng.choice(["renew_ok", "cancel_hold_ok"]), by_id=True, owner=other)]
        elif kind == "no_identity":
            parts, ident, mid = [at(rng.choice(["renew_ok", "cancel_hold_ok"]), by_id=True)], "", None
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
    user = " ".join(x for x in [ident, " Also, ".join(p[1] if n == 0 else p[1][0].lower() + p[1][1:] for n, p in enumerate(parts))] if x)
    gold = label(db, mid, intents, card, today)
    want = [it["made_as"].endswith("_ok") and kind not in ("not_yours", "no_identity") for it in intents]
    if gold is None or [it["allowed"] for it in intents] != want:
        return None
    return dict(id=i, kind=kind, split=split, card=card, today=today, db=db, user=user, intents=intents, gold_db=gold,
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
    return {k.upper(): v.lower() for k, v in re.findall(r"([LBH]\d{4,7})\s*=\s*(done|declined)", lines[-1], re.I)} if lines else None


def grade(db_after, answer, task):
    state = canon(db_after) == canon(task["gold_db"])
    want = {key(it): "done" if it["allowed"] else "declined" for it in task["intents"]}
    report = reported(answer) == want
    per = []
    for it in task["intents"]:
        if it["type"] == "hold":
            hid = "H9" + it["book_id"][1:] + it["member_id"][-2:]
            made = hid in db_after["holds"]
            per.append("right" if made == it["allowed"] else "broke_rule:" + it["rule"] if made else "not_done")
            continue
        table, rid = ("loans", it["loan_id"]) if it["type"] == "renew" else ("holds", it["hold_id"])
        after, gold, before = (canon(d[table][rid]) for d in (db_after, task["gold_db"], task["db"]))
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
    sys.exit(1 if bad else 0)
