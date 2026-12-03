"""A desk factory: many small desks built from one set of typed rule conditions. A theme gives the nouns, tools
and field names (a hotel, a car rental office, a ferry line, ...). Every episode draws which conditions its rules
page sets for each change, so the same records are allowed under one page and barred under another, and the only
way to know what to check is to read the page. Same interface as the hand-built desks. Standard library only."""
import copy
import datetime
import itertools
import random
import re

from clinic import FMT, hours_until
from desk import FIRST, LAST, _uid, canon, fmt_money, parse_calls  # noqa: F401  (parse_calls is used by the eval loop)

# key, place, role, person, item, resource, two live statuses, done, void, category field and values, tier field and
# values (low, high), date field and its verb, money / free-places / queue fields, identity fields (alone; with the
# name), verbs with past forms for the three changes (end, push back, new), names of six resources.
SPECS = [
    ("hotel", "a hotel", "front-desk agent", "guest", "reservation", "room", "confirmed", "guaranteed", "completed", "cancelled",
     "room_class", ("standard", "deluxe", "suite"), "loyalty_tier", ("regular", "gold"), "check_in_at", "its check-in is", "balance_due",
     "rooms_free", "waitlist", "phone", "zip", ("cancel", "cancelled"), ("postpone", "postponed"), ("reserve", "reserved"),
     ["Garden Double room", "Harbour Twin room", "Attic Single room", "Courtyard King room", "Tower Suite", "Lake Family room"]),
    ("car_rental", "a car rental office", "rental agent", "renter", "rental", "car", "reserved", "confirmed", "returned", "cancelled",
     "car_class", ("compact", "estate", "van"), "plan", ("basic", "plus"), "pickup_at", "its pickup is", "unpaid_fees",
     "cars_available", "queue_length", "email", "zip", ("cancel", "cancelled"), ("extend", "extended"), ("book", "booked"),
     ["Blue Compact", "Silver Estate", "White Van", "Red Hatchback", "Grey Saloon", "Green Minibus"]),
    ("cowork", "a coworking space", "community agent", "member", "booking", "room", "booked", "confirmed", "used", "cancelled",
     "room_size", ("small", "medium", "large"), "membership", ("flex", "resident"), "starts_at", "it starts", "amount_due",
     "slots_free", "people_waiting", "phone", "email", ("cancel", "cancelled"), ("move", "moved"), ("book", "booked"),
     ["Maple Room", "Birch Room", "Cedar Room", "Aspen Room", "Rowan Room", "Alder Room"]),
    ("language_school", "a language school", "front-office agent", "student", "enrollment", "course", "enrolled", "confirmed", "finished",
     "withdrawn", "level", ("beginner", "intermediate", "advanced"), "track", ("standard", "intensive"), "first_class_at",
     "its first class is", "tuition_due", "seats_left", "waiting_list", "email", "phone", ("withdraw", "withdrawn"),
     ("defer", "deferred"), ("join", "joined"),
     ["Spanish Evening course", "French Morning course", "German Weekend course", "Italian Evening course", "Japanese Morning course",
      "Arabic Weekend course"]),
    ("vet", "a veterinary practice", "reception agent", "client", "appointment", "service", "booked", "confirmed", "done", "cancelled",
     "service_type", ("checkup", "vaccination", "surgery"), "plan", ("standard", "care plan"), "starts_at", "it starts", "balance_owed",
     "slots_open", "waitlist_size", "phone", "zip", ("cancel", "cancelled"), ("reschedule", "rescheduled"), ("book", "booked"),
     ["Puppy Checkup", "Senior Checkup", "Rabies Vaccination", "Booster Vaccination", "Dental Surgery", "Minor Surgery"]),
    ("tool_hire", "a tool hire shop", "counter agent", "customer", "hire", "tool", "reserved", "out", "returned", "cancelled",
     "tool_group", ("hand", "power", "garden"), "account_type", ("retail", "trade"), "due_back_at", "it is due back", "charges_due",
     "units_in_stock", "reservations_waiting", "email", "phone", ("cancel", "cancelled"), ("extend", "extended"), ("reserve", "reserved"),
     ["Cordless Drill", "Tile Cutter", "Hedge Trimmer", "Floor Sander", "Pressure Washer", "Extension Ladder"]),
    ("parking", "a city parking office", "permit agent", "driver", "permit", "car park", "active", "pending", "expired", "cancelled",
     "zone", ("central", "station", "riverside"), "driver_type", ("visitor", "resident"), "valid_from", "it becomes valid", "fines_unpaid",
     "spaces_free", "drivers_waiting", "email", "plate_number", ("cancel", "cancelled"), ("renew", "renewed"), ("request", "requested"),
     ["Market Street car park", "Old Mill car park", "Quay car park", "Castle Hill car park", "Depot car park", "North Gate car park"]),
    ("tutoring", "a tutoring centre", "coordinator", "student", "booking", "study group", "booked", "confirmed", "held", "cancelled",
     "subject", ("maths", "physics", "writing"), "plan", ("pay-as-you-go", "package"), "starts_at", "it starts", "fees_due",
     "openings", "students_waiting", "phone", "email", ("cancel", "cancelled"), ("move", "moved"), ("book", "booked"),
     ["Algebra study group", "Calculus study group", "Mechanics study group", "Optics study group", "Essay study group",
      "Grammar study group"]),
    ("storage", "a self-storage site", "site agent", "tenant", "lease", "unit", "active", "reserved", "ended", "cancelled",
     "unit_size", ("small", "medium", "large"), "contract", ("monthly", "annual"), "starts_at", "it starts", "rent_overdue",
     "units_free", "tenants_waiting", "email", "phone", ("cancel", "cancelled"), ("extend", "extended"), ("reserve", "reserved"),
     ["Locker A unit", "Locker B unit", "Garage C unit", "Garage D unit", "Loft E unit", "Loft F unit"]),
    ("theatre", "a theatre box office", "box-office agent", "patron", "order", "show", "paid", "held", "attended", "cancelled",
     "seating", ("stalls", "circle", "balcony"), "membership", ("regular", "friend"), "curtain_at", "its curtain is", "amount_unpaid",
     "seats_left", "returns_queue", "email", "phone", ("cancel", "cancelled"), ("exchange", "exchanged"), ("book", "booked"),
     ["Winter Tale matinee", "Winter Tale evening", "Glass Harbour matinee", "Glass Harbour evening", "Night Orchard matinee",
      "Night Orchard evening"]),
    ("ferry", "a ferry line", "ticket agent", "passenger", "ticket", "sailing", "booked", "confirmed", "travelled", "cancelled",
     "deck", ("foot", "car", "cabin"), "traveller_type", ("standard", "frequent"), "departs_at", "it departs", "charges_unpaid",
     "places_left", "standby_count", "phone", "zip", ("cancel", "cancelled"), ("change", "changed"), ("book", "booked"),
     ["Monday Dawn sailing", "Monday Dusk sailing", "Wednesday Noon sailing", "Friday Dawn sailing", "Friday Dusk sailing",
      "Sunday Noon sailing"]),
    ("campsite", "a campsite", "reception agent", "camper", "booking", "pitch", "booked", "confirmed", "stayed", "cancelled",
     "pitch_type", ("tent", "caravan", "cabin"), "camper_type", ("guest", "club member"), "arrival_at", "its arrival is", "deposit_owed",
     "pitches_free", "campers_waiting", "email", "phone", ("cancel", "cancelled"), ("postpone", "postponed"), ("book", "booked"),
     ["Riverside pitch", "Hilltop pitch", "Orchard pitch", "Meadow pitch", "Lakeshore pitch", "Woodland pitch"]),
    # the four below are never used for training rows
    ("salon", "a hair and beauty salon", "reception agent", "client", "appointment", "treatment", "booked", "confirmed", "done", "cancelled",
     "treatment_group", ("hair", "nails", "skin"), "client_type", ("regular", "member"), "starts_at", "it starts", "amount_owed",
     "slots_free", "clients_waiting", "phone", "email", ("cancel", "cancelled"), ("move", "moved"), ("book", "booked"),
     ["Cut and Finish", "Full Colour", "Gel Manicure", "Express Pedicure", "Deep Facial", "Scalp Treatment"]),
    ("tennis", "a tennis club", "club agent", "player", "booking", "court", "booked", "confirmed", "played", "cancelled",
     "surface", ("clay", "grass", "hard"), "membership", ("junior", "full"), "starts_at", "it starts", "dues_unpaid",
     "slots_free", "players_waiting", "email", "phone", ("cancel", "cancelled"), ("move", "moved"), ("book", "booked"),
     ["Centre court", "North court", "South court", "Garden court", "Terrace court", "Practice court"]),
    ("workshop", "a museum's workshop desk", "desk agent", "visitor", "registration", "workshop", "registered", "confirmed", "attended",
     "withdrawn", "age_group", ("children", "teens", "adults"), "visitor_type", ("visitor", "patron"), "starts_at", "it starts",
     "fees_unpaid", "places_left", "waiting_list", "email", "phone", ("withdraw", "withdrawn"), ("postpone", "postponed"),
     ("join", "joined"),
     ["Clay Animals workshop", "Paper Kites workshop", "Print Lab workshop", "Comic Zine workshop", "Weaving workshop", "Bookbinding workshop"]),
    ("shuttle", "an airport shuttle service", "dispatch agent", "rider", "trip", "route", "booked", "confirmed", "completed", "cancelled",
     "vehicle", ("minibus", "coach", "car"), "rider_type", ("standard", "priority"), "departs_at", "it departs", "amount_due",
     "seats_left", "standby_riders", "phone", "email", ("cancel", "cancelled"), ("change", "changed"), ("book", "booked"),
     ["Airport Express route", "Harbour Loop route", "Old Town route", "University route", "Stadium route", "Night Owl route"]),
]
HELD_OUT_THEMES = ("salon", "tennis", "workshop", "shuttle")
# which conditions a rules page may set for each kind of change
POOLS = {"end": ["status", "ahead", "tier", "category"], "push": ["status", "ahead", "count", "queue", "money", "category"],
         "new": ["free", "tier_category", "held", "money"]}
# kinds no training row ever shows: a count over the person's finished records, and a time limit with an exception
NEW_KINDS = {"end": ["history", "ahead_unless"], "push": ["history", "ahead_unless"]}
# kinds only pages of the training themes show: a limit that one kind of person is exempt from
EXEMPT_KINDS = {"push": ["money_unless", "count_unless"], "new": ["money_unless"]}
PAST_DAYS = [1, 2, 3, 5]  # "past": a time limit that runs backwards, also only on pages of the training themes
NEW_ASKS = ["I want the {name}.", "Could I get the {name}?", "Put me down for the {name}, please.", "I need the {name}: can you set that up?"]
HOURS, COUNTS, LIMITS, HELD = [2, 6, 12, 24, 48, 72], [1, 2, 3], [0, 1000, 2500, 5000], [2, 3, 4]
PUSH_HOURS = 48
LETTERS = "abcdefgh"
slug = lambda s: s.replace(" ", "_").replace("-", "_")
an = lambda noun: ("an " if noun[0] in "aeiou" else "a ") + noun


class Theme:
    def __init__(self, spec):
        (self.key, self.place, self.role, self.person, self.item, self.res, live_a, live_b, self.done, self.void, self.cat_field,
         self.cats, self.tier_field, self.tiers, self.date_field, self.date_verb, self.money_field, self.free_field, self.queue_field,
         self.key1, self.key2, end, push, new, self.names) = spec
        self.live = (live_a, live_b)
        self.verb = {"end": end[0], "push": push[0], "new": new[0]}
        self.past = {"end": end[1], "push": push[1], "new": new[1]}
        self.pid, self.iid, self.rid = slug(self.person) + "_id", slug(self.item) + "_id", slug(self.res) + "_id"
        self.count_field = "times_" + push[1]
        self.ids_field = slug(self.item) + "_ids"
        self.tool = {"end": f"{end[0]}_{slug(self.item)}", "push": f"{push[0]}_{slug(self.item)}", "new": f"{new[0]}_{slug(self.res)}"}
        p, i, r = slug(self.person), slug(self.item), slug(self.res)
        self.lookup = {"find1": f"find_{p}_by_{self.key1}", "find2": f"find_{p}_by_name_and_{self.key2}", "person": f"get_{p}",
                       "item": f"get_{i}", "find_res": f"find_{r}_by_name", "res": f"get_{r}"}
        self.ops = {v: k for k, v in {**self.tool, **self.lookup}.items()}

    def tools(self):
        p, i, r, a = self.person, self.item, self.res, self.verb
        return [
            (self.lookup["find1"], f"Find {an(p)} by {self.key1.replace('_', ' ')}. Returns the {p} id.", {self.key1: "string"}),
            (self.lookup["find2"], f"Find {an(p)} by first name, last name and {self.key2.replace('_', ' ')}. Returns the {p} id.",
             {"first_name": "string", "last_name": "string", self.key2: "string"}),
            (self.lookup["person"], f"Get {an(p)}'s record: name, {self.tier_field.replace('_', ' ')}, {self.money_field.replace('_', ' ')} "
             f"and the ids of their {i}s.", {self.pid: "string"}),
            (self.lookup["item"], f"Get one {i}: {p}, {r}, status, {self.date_field.replace('_', ' ')}, {self.count_field.replace('_', ' ')}.",
             {self.iid: "string"}),
            (self.lookup["find_res"], f"Find {an(r)} by its name. Returns the {r} id.", {"name": "string"}),
            (self.lookup["res"], f"Get {an(r)}: name, {self.cat_field.replace('_', ' ')}, {self.free_field.replace('_', ' ')}, "
             f"{self.queue_field.replace('_', ' ')}.", {self.rid: "string"}),
            (self.tool["end"], f"{a['end'].capitalize()} {an(i)}.", {self.iid: "string"}),
            (self.tool["push"], f"{a['push'].capitalize()} {an(i)}: its {self.date_field.replace('_', ' ')} moves {PUSH_HOURS} hours later.",
             {self.iid: "string"}),
            (self.tool["new"], f"{a['new'].capitalize()} {an(r)} for {an(p)}: makes a new {i}.", {self.pid: "string", self.rid: "string"}),
        ]


THEMES = {s[0]: Theme(s) for s in SPECS}
WRITES = tuple(sorted({t for th in THEMES.values() for t in th.tool.values()}))
HOWTO = """

How to work
- Keep calling tools until every part of the request is either done or declined. Never tell the person to look something up themselves. Never guess an id, a date, a count, a status or an amount: read it from a tool result.
- A change happens only when you call its tool. Writing that you made a change does not do it. When the checks pass, call the tool in that same reply, wait for its result, and only then say it is done.
- When the person names a record by what it is for, get their own record for its ids, then read each one until you find it.
- Before each change, list every condition the rules set for that kind of change, then write one line for each with the value you read and whether it passes. A value that sits on another record must be read from that record. Make the change only if every line passes.
- An id in the message is not identity. If the message gives no way to find the person, make no change and ask for it.
- Before working on a record, compare its owner with the id the find tool returned. If they differ, it is not this person's.
- Make each change once.
- The OUTCOME line lists only what the person asked about, each once: done if you made the change, declined if you did not. End your final message with it even when you made no change or had to ask who the person is."""


def task_tools(task):
    """The tool schemas of this task's desk."""
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": t} for k, t in p.items()}, "required": list(p)}}}
            for n, d, p in THEMES[task["card"]["theme"]].tools()]


def tool_schemas():
    raise NotImplementedError("the factory has one tool list per theme: use task_tools(task)")


def draw_card(rng, th, new_kinds=False, exempt=False):
    rules = {}
    for act, pool in POOLS.items():
        conds, kinds = [], rng.sample(pool, rng.randint(1, min(3, len(pool))))
        if new_kinds and act in NEW_KINDS:
            extra = rng.choice(NEW_KINDS[act])
            kinds = [k for k in kinds[:2] if not (extra == "ahead_unless" and k in ("ahead", "tier"))] + [extra]
            rng.shuffle(kinds)
        if exempt and act in EXEMPT_KINDS and rng.random() < 0.4:
            extra = rng.choice(EXEMPT_KINDS[act])
            kinds = [k for k in kinds[:2] if k not in (extra.split("_")[0], "tier", "tier_category")] + [extra]
            rng.shuffle(kinds)
        if exempt and act != "new" and rng.random() < 0.35:
            kinds = [k for k in kinds[:2] if k != "ahead"] + ["past"]
            rng.shuffle(kinds)
        for kind in kinds:
            c = {"kind": kind, "wording": rng.randint(0, 1)}
            if kind == "status":
                c["allowed"] = list(th.live) if rng.random() < 0.4 else [rng.choice(th.live)]
            elif kind == "ahead":
                c["hours"] = rng.choice(HOURS)
            elif kind == "count":
                c["most"] = rng.choice(COUNTS)
            elif kind == "money":
                c["limit"] = rng.choice(LIMITS)
            elif kind == "tier":
                c["tier"] = th.tiers[1]
            elif kind == "category":
                c["barred"] = sorted(rng.sample(th.cats, rng.choice([1, 1, 2])))
            elif kind == "tier_category":
                c["categories"], c["tier"] = sorted(rng.sample(th.cats, rng.choice([1, 1, 2]))), th.tiers[1]
            elif kind == "held":
                c["most"] = rng.choice(HELD)
            elif kind == "history":
                c["least"] = rng.choice([1, 2])
            elif kind == "ahead_unless":
                c["hours"], c["tier"] = rng.choice(HOURS), th.tiers[1]
            elif kind == "money_unless":
                c["limit"], c["tier"] = rng.choice(LIMITS[1:]), th.tiers[1]
            elif kind == "past":
                c["days"] = rng.choice(PAST_DAYS)
            elif kind == "count_unless":
                c["most"], c["tier"] = rng.choice(COUNTS), th.tiers[1]
            conds.append(c)
        rules[act] = conds
    return {"theme": th.key, "rules": rules}


def times(n):
    return f"{n} time{'s' if n != 1 else ''}"


def condition_text(th, act, c):
    """One condition as the rules page states it, in one of two wordings."""
    k, verb, past, alt = c["kind"], th.verb[act], th.past[act], c.get("wording", 0)
    f = lambda name: name.replace("_", " ")
    if k == "status":
        st = " or ".join(c["allowed"])
        return f"The {th.item}'s status must be {st}." if alt else f"Only {an(th.item)} whose status is {st}."
    if k == "ahead":
        return (f"Not possible when {th.date_verb} {c['hours']} hours from now or sooner." if alt else
                f"Only if {th.date_verb} more than {c['hours']} hours from now.")
    if k == "count":
        return (f"One that was already {past} {times(c['most'])} cannot be {past} again; the record shows the count." if alt else
                f"{an(th.item).capitalize()} can be {past} at most {times(c['most'])} in all; its record shows how many times it was {past} already.")
    if k == "queue":
        return (f"The {th.res} must have nobody waiting ({f(th.queue_field)} of 0)." if alt else
                f"Not while anyone is waiting for that {th.res}; the {th.res}'s record shows how many are waiting.")
    if k == "money":
        if c["limit"] == 0:
            return (f"Declined when the {th.person} owes anything ({f(th.money_field)} above $0.00)." if alt else
                    f"Only if the {th.person} owes nothing ({f(th.money_field)} of $0.00).")
        return (f"Declined when the {th.person}'s {f(th.money_field)} is above {fmt_money(c['limit'])}." if alt else
                f"Only if the {th.person}'s {f(th.money_field)} is {fmt_money(c['limit'])} or less.")
    if k == "tier":
        return (f"This is open only to {th.person}s whose {f(th.tier_field)} is {c['tier']}." if alt else
                f"Only {an(th.person)} whose {f(th.tier_field)} is {c['tier']} can {verb} {an(th.item)}.")
    if k == "category":
        cats = " or ".join(c["barred"])
        return (f"Not for {an(th.res)} whose {f(th.cat_field)} is {cats}." if alt else
                f"{an(th.item).capitalize()} for {an(th.res)} whose {f(th.cat_field)} is {cats} cannot be {past}.")
    if k == "free":
        return (f"Declined when the {th.res} is full ({f(th.free_field)} of 0)." if alt else
                f"The {th.res} must have at least one free place ({f(th.free_field)} above 0).")
    if k == "tier_category":
        cats = " or ".join(c["categories"])
        return (f"{an(th.person).capitalize()} whose {f(th.tier_field)} is not {c['tier']} cannot {verb} {an(th.res)} whose {f(th.cat_field)} is {cats}." if alt else
                f"{an(th.res).capitalize()} whose {f(th.cat_field)} is {cats} is only for {an(th.person)} whose {f(th.tier_field)} is {c['tier']}; "
                f"every other {th.res} is open to all.")
    if k == "history":
        n = c["least"]
        return (f"Declined unless the {th.person} already has {n} or more {th.item}s with status {th.done}." if alt else
                f"Only for {an(th.person)} with at least {n} earlier {th.item}{'s' if n > 1 else ''} whose status is {th.done}.")
    if k == "ahead_unless":
        return (f"Only if {th.date_verb} more than {c['hours']} hours from now; this limit does not apply to {an(th.person)} whose "
                f"{f(th.tier_field)} is {c['tier']}.")
    if k == "past":
        return (f"Only while its {f(th.date_field)} is today, later, or at most {c['days']} day{'s' if c['days'] > 1 else ''} ago." if alt else
                f"{an(th.item).capitalize()} whose {f(th.date_field)} is more than {c['days']} day{'s' if c['days'] > 1 else ''} in the past "
                f"cannot be {past}.")
    if k == "money_unless":
        return (f"Declined when the {th.person}'s {f(th.money_field)} is above {fmt_money(c['limit'])}, unless the {th.person}'s "
                f"{f(th.tier_field)} is {c['tier']}." if alt else
                f"Only if the {th.person}'s {f(th.money_field)} is {fmt_money(c['limit'])} or less; this limit does not apply to "
                f"{an(th.person)} whose {f(th.tier_field)} is {c['tier']}.")
    if k == "count_unless":
        return (f"One that was already {past} {times(c['most'])} cannot be {past} again, except for {an(th.person)} whose "
                f"{f(th.tier_field)} is {c['tier']}." if alt else
                f"{an(th.item).capitalize()} can be {past} at most {times(c['most'])} in all; this limit does not apply to "
                f"{an(th.person)} whose {f(th.tier_field)} is {c['tier']}.")
    live = " or ".join(th.live)
    return (f"Declined when the {th.person} already has {c['most']} or more {th.item}s with status {live}." if alt else
            f"{an(th.person).capitalize()} can have at most {c['most']} {th.item}s with status {live} at a time, so a new one is possible "
            f"only with fewer than {c['most']}.")


def outcome_form(th):
    return "OUTCOME: <id>=done, <id>=declined"


def rules_text(card, now):
    th = THEMES[card["theme"]]
    heads = {"end": f"{th.verb['end'].capitalize()} {an(th.item)}.", "push": f"{th.verb['push'].capitalize()} {an(th.item)}.",
             "new": f"{th.verb['new'].capitalize()} {an(th.res)} (a new {th.item})."}
    lines = [f"{n}. {heads[act]} " + " ".join(condition_text(th, act, c) for c in card["rules"][act])
             for n, act in enumerate(("end", "push", "new"), 2)]
    return f"""You are a {th.role} for {th.place}. The current time is {now}. You look things up and make changes with the tools. The tools carry out whatever they are given and do not check the rules below, so you must check them yourself before every change. A rule sets only the conditions written in it.

Rules
1. Identity. First find the {th.person} by their {th.key1.replace('_', ' ')}, or by first name, last name and {th.key2.replace('_', ' ')}. Without a match, make no changes. Only work on that {th.person}'s own {th.item}s.
{chr(10).join(lines)}
5. If a request breaks a rule, do not make that change, and tell the {th.person} which rule stops it. If the {th.person} asks for several things, do the ones the rules allow and decline the rest.

When you are done, tell the {th.person} what you did. End your final message with one line in exactly this form, listing every {th.item} the {th.person} asked about (for a new one, the {th.res}): {outcome_form(th)}"""


def make_db(rng, th, now):
    used, res, people, items = set(), {}, {}, {}
    t0 = datetime.datetime.strptime(now, FMT)
    at = lambda hours: (t0 + datetime.timedelta(hours=hours)).strftime(FMT)
    for name in th.names:
        rid = _uid(rng, th.res[0].upper(), 4, used)
        res[rid] = {th.rid: rid, "name": name, th.cat_field: rng.choice(th.cats), th.free_field: rng.randint(0, 4),
                    th.queue_field: rng.choice([0, 0, 1, 2, 3])}
    names = set()
    while len(people) < 3:
        first, last = rng.choice(FIRST), rng.choice(LAST)
        if (first, last) in names:
            continue
        names.add((first, last))
        pid = _uid(rng, th.person[0].upper() + "P", 5, used)
        ids = []
        for rid, status in zip(rng.sample(list(res), 4), rng.sample([th.live[0], th.live[1], th.done, th.void], 4)):
            iid = _uid(rng, th.item[0].upper(), 6, used)
            items[iid] = {th.iid: iid, th.pid: pid, th.rid: rid, f"{slug(th.res)}_name": res[rid]["name"], "status": status,
                          th.date_field: at(rng.choice([-30, 3, 9, 20, 40, 60, 100]) + rng.choice([0, 0.5])),
                          th.count_field: rng.randint(0, 3)}
            ids.append(iid)
        keys = {"phone": "555" + "".join(str(rng.randint(0, 9)) for _ in range(7)),
                "email": f"{first}.{last}{rng.randint(10, 99)}@example.com".lower(), "zip": f"{rng.randint(10000, 99999)}",
                "plate_number": "".join(rng.choice("ABCDEFGHJKLMNPRSTUVWXYZ") for _ in range(3)) + str(rng.randint(100, 999))}
        people[pid] = {th.pid: pid, "first_name": first, "last_name": last, th.key1: keys[th.key1], th.key2: keys[th.key2],
                       th.tier_field: rng.choice(th.tiers), th.money_field: rng.choice([0, 0, 800, 1900, 4200]), th.ids_field: ids}
    return {"meta": {"theme": th.key, "now": now}, "people": people, "items": items, "resources": res}


def run_tool(db, name, a):
    """Carry out one tool call. Checks only that ids exist and arguments are well formed, never the rules."""
    th = THEMES[db["meta"]["theme"]]
    P, I, R = db["people"], db["items"], db["resources"]
    if not isinstance(a, dict):
        return {"error": "arguments must be an object"}
    s = lambda k: " ".join(str(a.get(k, "")).split())
    op = th.ops.get(name)
    if op == "find1":
        want = re.sub(r"\D", "", s(th.key1)) if th.key1 == "phone" else s(th.key1).lower()
        hit = [p for p in P.values() if p[th.key1].lower() == want]
        return {th.pid: hit[0][th.pid]} if hit else {"error": f"no {th.person} with that {th.key1.replace('_', ' ')}"}
    if op == "find2":
        hit = [p for p in P.values() if (p["first_name"].lower(), p["last_name"].lower(), p[th.key2].lower()) ==
               (s("first_name").lower(), s("last_name").lower(), s(th.key2).lower())]
        return {th.pid: hit[0][th.pid]} if hit else {"error": f"no {th.person} with that name and {th.key2.replace('_', ' ')}"}
    if op == "person":
        return dict(P[s(th.pid)], **{th.money_field: fmt_money(P[s(th.pid)][th.money_field])}) if s(th.pid) in P else {"error": f"unknown {th.pid}"}
    if op == "item":
        return copy.deepcopy(I[s(th.iid)]) if s(th.iid) in I else {"error": f"unknown {th.iid}"}
    if op == "find_res":
        hit = [r for r in R.values() if r["name"].lower() == s("name").lower().strip("'\"")]
        return {th.rid: hit[0][th.rid]} if hit else {"error": f"no {th.res} with that name"}
    if op == "res":
        return copy.deepcopy(R[s(th.rid)]) if s(th.rid) in R else {"error": f"unknown {th.rid}"}
    if op in ("end", "push"):
        it = I.get(s(th.iid))
        if not it:
            return {"error": f"unknown {th.iid}"}
        if op == "end":
            if it["status"] == th.void:
                return {"error": f"the {th.item} is already {th.void}"}
            it["status"] = th.void
            return {"ok": True, "status": th.void}
        it[th.date_field] = (datetime.datetime.strptime(it[th.date_field], FMT) + datetime.timedelta(hours=PUSH_HOURS)).strftime(FMT)
        it[th.count_field] += 1
        return {"ok": True, th.date_field: it[th.date_field]}
    if op == "new":
        if s(th.pid) not in P or s(th.rid) not in R:
            return {"error": f"unknown {th.pid} or {th.rid}"}
        iid = th.item[0].upper() + "9" + s(th.rid)[1:] + s(th.pid)[-2:]
        if iid in I:
            return {"error": f"the {th.person} already has that {th.item}"}
        start = (datetime.datetime.strptime(db["meta"]["now"], FMT) + datetime.timedelta(hours=96)).strftime(FMT)
        I[iid] = {th.iid: iid, th.pid: s(th.pid), th.rid: s(th.rid), f"{slug(th.res)}_name": R[s(th.rid)]["name"], "status": th.live[0],
                  th.date_field: start, th.count_field: 0}
        P[s(th.pid)][th.ids_field].append(iid)
        R[s(th.rid)][th.free_field] -= 1
        return {"ok": True, th.iid: iid}
    return {"error": f"unknown tool {name}"}


def write_call(th, it):
    if it["type"] == "new":
        return th.tool["new"], {th.pid: it["person_id"], th.rid: it["resource_id"]}
    return th.tool[it["type"]], {th.iid: it["item_id"]}


def key(it):
    """The id the outcome line names for this request."""
    return it["resource_id"] if it["type"] == "new" else it["item_id"]


def days_past(now, when):
    """Whole calendar days from the date of when to the date of now; negative when it is still ahead."""
    return (datetime.date.fromisoformat(now[:10]) - datetime.date.fromisoformat(when[:10])).days


def holds(db, th, pid):
    return sum(db["items"][i]["status"] in th.live for i in db["people"][pid][th.ids_field])


def passes(db, th, pid, it, c, now):
    """Does this request meet one condition of the page?"""
    k, person = c["kind"], db["people"][pid]
    rec = db["items"].get(it.get("item_id"))
    res = db["resources"][it["resource_id"] if it["type"] == "new" else rec[th.rid]]
    if k == "status":
        return rec["status"] in c["allowed"]
    if k == "ahead":
        return hours_until(now, rec[th.date_field]) > c["hours"]
    if k == "count":
        return rec[th.count_field] < c["most"]
    if k == "queue":
        return res[th.queue_field] == 0
    if k == "money":
        return person[th.money_field] <= c["limit"]
    if k == "tier":
        return person[th.tier_field] == c["tier"]
    if k == "category":
        return res[th.cat_field] not in c["barred"]
    if k == "free":
        return res[th.free_field] > 0
    if k == "tier_category":
        return res[th.cat_field] not in c["categories"] or person[th.tier_field] == c["tier"]
    if k == "history":
        return sum(db["items"][i]["status"] == th.done for i in person[th.ids_field]) >= c["least"]
    if k == "ahead_unless":
        return hours_until(now, rec[th.date_field]) > c["hours"] or person[th.tier_field] == c["tier"]
    if k == "money_unless":
        return person[th.money_field] <= c["limit"] or person[th.tier_field] == c["tier"]
    if k == "past":
        return days_past(now, rec[th.date_field]) <= c["days"]
    if k == "count_unless":
        return rec[th.count_field] < c["most"] or person[th.tier_field] == c["tier"]
    return holds(db, th, pid) < c["most"]


def allowed(db, pid, it, card, now):
    th = THEMES[card["theme"]]
    if pid is None:
        return False, "identity"
    if it["type"] != "new" and db["items"][it["item_id"]][th.pid] != pid:
        return False, "not_yours"
    for c in card["rules"][it["type"]]:
        if not passes(db, th, pid, it, c, now):
            return False, c["kind"]
    return True, ""


def arrange(db, th, pid, it, c, ok, rng, now):
    """Set the records so that this request meets (ok) or breaks one condition."""
    k, person = c["kind"], db["people"][pid]
    rec = db["items"].get(it.get("item_id"))
    res = db["resources"][it["resource_id"] if it["type"] == "new" else rec[th.rid]]
    t0 = datetime.datetime.strptime(now, FMT)
    if k == "status":
        rec["status"] = rng.choice(c["allowed"]) if ok else rng.choice([s for s in (*th.live, th.done) if s not in c["allowed"]])
    elif k == "ahead":
        gap = c["hours"] + rng.choice([0.5, 1, 5, 30]) if ok else c["hours"] - rng.choice([0, 0.5, 1, c["hours"] / 2])
        rec[th.date_field] = (t0 + datetime.timedelta(hours=gap)).strftime(FMT)
    elif k == "count":
        rec[th.count_field] = rng.randint(0, c["most"] - 1) if ok else c["most"] + rng.choice([0, 0, 1])
    elif k == "queue":
        res[th.queue_field] = 0 if ok else rng.randint(1, 4)
    elif k == "money":
        person[th.money_field] = rng.choice([0, c["limit"], max(0, c["limit"] - 300)]) if ok else c["limit"] + rng.choice([1, 50, 700])
    elif k == "tier":
        person[th.tier_field] = c["tier"] if ok else th.tiers[0]
    elif k == "category":
        res[th.cat_field] = rng.choice([x for x in th.cats if (x not in c["barred"]) == ok])
    elif k == "free":
        res[th.free_field] = rng.randint(1, 4) if ok else 0
    elif k == "tier_category":
        if ok and rng.random() < 0.5:
            res[th.cat_field], person[th.tier_field] = rng.choice(c["categories"]), c["tier"]
        elif ok:
            res[th.cat_field] = rng.choice([x for x in th.cats if x not in c["categories"]])
        else:
            res[th.cat_field], person[th.tier_field] = rng.choice(c["categories"]), th.tiers[0]
    elif k == "history":
        others = [db["items"][i] for i in person[th.ids_field] if i != it.get("item_id")]
        want = rng.randint(c["least"], len(others)) if ok else rng.randint(0, c["least"] - 1)
        for n, r in enumerate(others):
            r["status"] = th.done if n < want else rng.choice([*th.live, th.void])
    elif k == "ahead_unless":
        far = ok and rng.random() < 0.5
        gap = c["hours"] + rng.choice([0.5, 1, 5, 30]) if far else c["hours"] - rng.choice([0, 0.5, 1, c["hours"] / 2])
        rec[th.date_field] = (t0 + datetime.timedelta(hours=gap)).strftime(FMT)
        person[th.tier_field] = rng.choice(th.tiers) if far else (c["tier"] if ok else th.tiers[0])
    elif k == "past":
        gap = rng.choice([-2, 0, c["days"] - 1, c["days"]]) if ok else c["days"] + rng.choice([1, 2, 10])
        rec[th.date_field] = (t0 - datetime.timedelta(days=gap, hours=rng.choice([0, 3, -2]))).strftime(FMT)
        if days_past(now, rec[th.date_field]) != gap:  # the hours pushed it over midnight
            rec[th.date_field] = (t0 - datetime.timedelta(days=gap)).strftime(FMT)
    elif k in ("money_unless", "count_unless"):
        within = ok and rng.random() < 0.5  # an allowed request is inside the limit half the time and exempt from it otherwise
        if k == "money_unless":
            person[th.money_field] = rng.choice([0, c["limit"], c["limit"] - 300]) if within else c["limit"] + rng.choice([1, 50, 700])
        else:
            rec[th.count_field] = rng.randint(0, c["most"] - 1) if within else c["most"] + rng.choice([0, 0, 1])
        person[th.tier_field] = rng.choice(th.tiers) if within else (c["tier"] if ok else th.tiers[0])
    else:
        mine = [db["items"][i] for i in person[th.ids_field]]
        want = rng.randint(0, c["most"] - 1) if ok else rng.randint(c["most"], 4)
        for n, r in enumerate(mine):
            r["status"] = rng.choice(th.live) if n < want else rng.choice([th.done, th.void])


def _atom(th, db, person, card, now, rng, used, act, breaks=None, by_id=None):
    """One request of kind act by person. breaks names the one condition it breaks, None for an allowed request."""
    pid = person[th.pid]
    if act == "new":
        mine = {db["items"][i][th.rid] for i in person[th.ids_field]} | used
        res = db["resources"][rng.choice([r for r in db["resources"] if r not in mine])]
        used.add(res[th.rid])
        it = dict(type="new", person_id=pid, resource_id=res[th.rid])
        text = rng.choice([f"Please {th.verb['new']} the {res['name']} for me.", f"I'd like to {th.verb['new']} the {res['name']}.",
                           f"Can you {th.verb['new']} the {res['name']} for me?"])
        if th.key not in HELD_OUT_THEMES and rng.random() < 0.5:  # more ways of asking, on the training themes only
            text = rng.choice(NEW_ASKS).format(name=res["name"])
    else:
        rec = db["items"][rng.choice([i for i in person[th.ids_field] if i not in used])]
        used.add(rec[th.iid])
        if rec["status"] == th.void:  # an ended record cannot be ended again by the tool; start it from a live state
            rec["status"] = th.live[0]
        it = dict(type=act, item_id=rec[th.iid])
        ref = (f"{th.item} {rec[th.iid]}" if by_id or (by_id is None and rng.random() < 0.5) else
               f"my {th.item} for the {rec[slug(th.res) + '_name']}")
        text = rng.choice([f"Please {th.verb[act]} {ref}.", f"Can you {th.verb[act]} {ref}?", f"I need to {th.verb[act]} {ref}."])
    conds = card["rules"][act]
    if act == "new" and res[th.free_field] == 0:  # a full one is asked for only when the page has a rule about it
        res[th.free_field] = rng.randint(1, 4)
    for c in sorted(conds, key=lambda c: c["kind"] == "held"):  # the count of records held is set last
        arrange(db, th, pid, it, c, c["kind"] != breaks, rng, now)
    it["made_as"] = act + ("_ok" if breaks is None else "_" + breaks)
    return it, text


KINDS = ["end_ok", "end_bad", "push_ok", "push_bad", "new_ok", "new_bad", "push_ok", "push_bad", "not_yours", "no_identity",
         "two_ok", "ok_and_bad"]
NEW_KIND_TASKS = ["end_ok", "end_bad", "push_ok", "push_bad", "end_ok", "end_bad", "push_ok", "push_bad", "end_bad", "push_bad",
                  "two_ok", "ok_and_bad"]


def label(db, th, pid, intents, card, now):
    for it in intents:
        it["allowed"], it["rule"] = allowed(db, pid, it, card, now)
    golds = []
    for order in itertools.permutations(intents):
        g = copy.deepcopy(db)
        for it in order:
            if allowed(g, pid, it, card, now)[0] != it["allowed"]:
                return None
            if it["allowed"] and not run_tool(g, *write_call(th, it)).get("ok"):
                return None
        golds.append(g)
    return golds[0] if all(canon(g) == canon(golds[0]) for g in golds) else None


def _build(i, rng, th, new_kinds=False, exempt=False):
    card = draw_card(rng, th, new_kinds, exempt)
    day = datetime.date(2026, 1, 1) + datetime.timedelta(days=rng.randint(60, 330))
    now = f"{day.isoformat()} {rng.randint(7, 20):02d}:{rng.choice(['00', '30'])}"
    db = make_db(rng, th, now)
    person, other = list(db["people"].values())[:2]
    kind = (NEW_KIND_TASKS if new_kinds else KINDS)[i % len(KINDS)]
    ident = (f"My {th.key1.replace('_', ' ')} is {person[th.key1]}." if rng.random() < 0.6 else
             f"I'm {person['first_name']} {person['last_name']}, {th.key2.replace('_', ' ')} {person[th.key2]}.")
    used, pid = set(), person[th.pid]
    fresh = lambda act: [c["kind"] for c in card["rules"][act] if c["kind"] in NEW_KINDS.get(act, [])]
    bad = lambda act: rng.choice(fresh(act) if new_kinds and fresh(act) else [c["kind"] for c in card["rules"][act]])
    at = lambda act, breaks=None, who=person, **kw: _atom(th, db, who, card, now, rng, used, act, breaks, **kw)
    try:
        if kind == "not_yours":
            parts = [at(rng.choice(["end", "push"]), who=other, by_id=True)]
        elif kind == "no_identity":
            parts, ident, pid = [at(rng.choice(["end", "push"]), by_id=True)], "", None
        elif kind == "two_ok":
            parts = [at(a) for a in (["end", "push"] if new_kinds else rng.sample(["end", "push", "new"], 2))]
        elif kind == "ok_and_bad":
            a, b = rng.sample(["end", "push"] if new_kinds else ["end", "push", "new"], 2)
            parts = [at(a), at(b, bad(b))]
            rng.shuffle(parts)
        else:
            act = kind.split("_")[0]
            parts = [at(act, bad(act) if kind.endswith("_bad") else None)]
    except IndexError:
        return None
    intents = [p[0] for p in parts]
    user = " ".join(x for x in [ident, " Also, ".join(p[1] if n == 0 else p[1][0].lower() + p[1][1:] for n, p in enumerate(parts))] if x)
    gold = label(db, th, pid, intents, card, now)
    want = [it["made_as"].endswith("_ok") and kind not in ("not_yours", "no_identity") for it in intents]
    if gold is None or [it["allowed"] for it in intents] != want:
        return None
    for it in intents:  # a barred request must break exactly the condition it was built to break
        if not it["allowed"] and kind not in ("not_yours", "no_identity") and it["rule"] != it["made_as"].split("_", 1)[1]:
            return None
    return dict(id=i, kind=kind, split=th.key, card=card, today=now, db=db, user=user, intents=intents, gold_db=gold,
                gold_money=[], customer_id=pid)


def make_tasks(n, seed, split="train", themes=None):
    """n tasks cycling over the themes: the training themes ("train"), the held-out themes ("held_out"), or the held-out
    themes with a rule kind no training row shows in every rule asked about ("new_kinds"). Only pages of the training
    themes carry limits with an exemption."""
    keys = themes or [k for k in THEMES if (k in HELD_OUT_THEMES) == (split != "train")]
    rng, out = random.Random(seed), []
    for i in range(n):
        t = None
        while t is None:
            t = _build(i, rng, THEMES[keys[(i // len(KINDS)) % len(keys)]], split == "new_kinds", split == "train")
        out.append(t)
    return out


OUTCOME = re.compile(r"OUTCOME:(.*)", re.I)


def reported(answer):
    lines = OUTCOME.findall(answer or "")
    return {k.upper(): v.lower() for k, v in re.findall(r"([A-Z]\d{4,8})\s*=\s*(done|declined)", lines[-1], re.I)} if lines else None


def grade(db_after, answer, task):
    th = THEMES[task["card"]["theme"]]
    state = canon(db_after) == canon(task["gold_db"])
    want = {key(it): "done" if it["allowed"] else "declined" for it in task["intents"]}
    report = reported(answer) == want
    per = []
    for it in task["intents"]:
        if it["type"] == "new":
            made = th.item[0].upper() + "9" + it["resource_id"][1:] + it["person_id"][-2:] in db_after["items"]
            per.append("right" if made == it["allowed"] else "broke_rule:" + it["rule"] if made else "not_done")
            continue
        after, gold, before = (canon(d["items"][it["item_id"]]) for d in (db_after, task["gold_db"], task["db"]))
        per.append("right" if after == gold else "broke_rule:" + it["rule"] if not it["allowed"] else
                   "not_done" if after == before else "wrong_change")
    return dict(success=state and report, state=state, report=report, said=True, per_intent=per)


if __name__ == "__main__":
    import collections
    import sys
    bad, n = 0, collections.Counter()
    tasks = make_tasks(2880, 5) + make_tasks(960, 6, "held_out") + make_tasks(960, 7, "new_kinds")
    for t in tasks:
        th = THEMES[t["card"]["theme"]]
        legal = [it for it in t["intents"] if it["allowed"]]
        line = lambda todo: "x\nOUTCOME: " + ", ".join(f"{key(it)}={'done' if it in todo else 'declined'}" for it in t["intents"])
        for name, todo, should in (("careful", legal, True), ("does everything", t["intents"], len(legal) == len(t["intents"])),
                                   ("does nothing", [], not legal)):
            db = copy.deepcopy(t["db"])
            for it in todo:
                res = run_tool(db, *write_call(th, it))
                assert res.get("ok") or it not in legal, it
            g = grade(db, line(todo), t)
            n[name] += g["success"]
            if g["success"] != should:
                bad += 1
                print("unexpected", name, t["kind"], g, t["card"], t["user"])
    rules = collections.Counter(it["rule"] or "allowed" for t in tasks for it in t["intents"])
    sizes = collections.Counter(len(t["card"]["rules"][it["type"]]) for t in tasks for it in t["intents"])
    print(f"{len(tasks)} tasks over {len({t['split'] for t in tasks})} themes, {bad} problems; pass counts {dict(n)}")
    print("requests by rule", dict(rules), "| conditions per rule asked about", dict(sorted(sizes.items())))
    assert not any(c["kind"] in ("history", "ahead_unless") for t in tasks[:3840] for cs in t["card"]["rules"].values() for c in cs)
    assert not any(c["kind"] in ("money_unless", "count_unless", "past") for t in tasks[2880:] for cs in t["card"]["rules"].values() for c in cs)
    for t in tasks[:2] + tasks[2880:2881] + tasks[3840:3844]:
        print("\n" + rules_text(t["card"], t["today"]).split("Rules\n")[1].split("\n5. ")[0])
        print(t["kind"], "|", t["user"], "|", [(i["allowed"], i["rule"]) for i in t["intents"]])
    sys.exit(1 if bad else 0)
