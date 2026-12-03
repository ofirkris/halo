"""Help desk, version 2. The rules come from a rule card drawn for each episode (return window, which statuses
still allow a change, where a refund may go) and today's date is drawn too, so the agent has to read the page it
is given. The wording of a request does not give its outcome away, delivery ages sit around the limit, and the
grader also checks the outcome line of the final message against the data. Standard library only."""
import copy
import datetime
import itertools
import random
import re

from desk import (CATALOG, FIRST, LAST, REASONS, WRITES, _address, _uid, amounts, canon, fmt_money, parse_calls,
                  run_tool, tool_schemas, write_call)

WINDOWS = {"train": [14, 30, 45, 60], "held_out": [21, 40]}
CHANGE_STATUSES = [["pending"], ["pending", "processing"]]
REFUND_TO = ["original_or_gift", "original_only", "any_own"]
REFUND_TEXT = {
    "original_or_gift": "The refund goes to the payment method the order was paid with, or to a gift card on the "
                        "customer's account. It cannot go to a different card.",
    "original_only": "The refund goes only to the payment method the order was paid with.",
    "any_own": "The refund can go to any payment method on the customer's account."}
OUTCOME_FORM = "OUTCOME: R000001=done, R000002=declined"
# Guidance a deployer would add to the rules page; used only for the untrained model's best-prompt conditions.
HOWTO = """

How to work
- Keep calling tools until every part of the request is either done or declined. Never tell the customer to look something up themselves. Never guess an id, a status, a price or a date: read it from a tool result.
- A change happens only when you call its tool. Writing that you changed, cancelled, swapped or returned something does not do it. When the checks pass, call the tool in that same reply, wait for its result, and only then tell the customer it is done.
- When the customer names an order by what was in it, call get_customer for their order ids, then get_order on each until you find it.
- Before each change, write one line for every rule that applies, with the values you read (who owns the order, its status, the delivery date and the days since, stock, the price difference and the balance), and whether it passes. Make the change only if every line passes.
- Days since delivery: count the days from the delivery date to today.
- Price difference = the new version's price minus the current one's. Above zero the customer pays; below zero it is a refund.
- An order id is not identity. If the message has no email and no first name, last name and zip code, make no change and ask for one of them.
- Before working on an order, compare its customer_id with the id the find tool returned. If they differ, it is not this customer's order.
- For a return, compare the order's payment_method_id with the refund method asked for, and check that against rule 5.
- Make each change once.
- The OUTCOME line lists only the orders the customer asked about, each once: done if you made the change, declined if you did not. End your final message with it even when you made no change or had to ask who the customer is."""


def draw_card(rng, split="train"):
    return {"window": rng.choice(WINDOWS[split]), "change_statuses": rng.choice(CHANGE_STATUSES),
            "refund_to": rng.choice(REFUND_TO)}


def draw_today(rng):
    return (datetime.date(2026, 1, 1) + datetime.timedelta(days=rng.randint(60, 330))).isoformat()


def rules_text(card, today):
    st = " or ".join(card["change_statuses"])
    return f"""You are a help-desk agent for an online store. Today is {today}. You look things up and make changes with the tools. The tools carry out whatever they are given and do not check the rules below, so you must check them yourself before every change.

Rules
1. Identity. First find the customer by their email, or by first name, last name and zip code. Without a match, make no changes. Only work on that customer's own orders.
2. Cancel. An order can be cancelled only while its status is {st}. The reason must be "no longer needed" or "ordered by mistake".
3. Delivery address. It can be changed only while the order's status is {st}.
4. Swapping an item for another version of the same product. Only while the order's status is {st}, and only if the new version is in stock. The customer names one of their payment methods for the price difference. A gift card can be used only if its balance covers the extra cost.
5. Return. Only for an order whose status is delivered, and only if it was delivered {card['window']} days ago or less. {REFUND_TEXT[card['refund_to']]}
6. If a request breaks a rule, do not make that change, and tell the customer which rule stops it. If the customer asks for several things, do the ones the rules allow and decline the rest.

When you are done, tell the customer what you did and answer their questions. End your final message with one line in exactly this form, listing every order the customer asked about: {OUTCOME_FORM}"""


def days_since(today, date):
    return (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(date)).days


def make_db(rng, card, today):
    used, products = set(), {}
    t0 = datetime.date.fromisoformat(today)
    for name, (d1, v1, d2, v2, base) in CATALOG.items():
        prices = rng.sample(range(base * 80, base * 130), 4)
        variants = {}
        for (a, b), price in zip(itertools.product(v1, v2), prices):
            variants[_uid(rng, "V", 5, used)] = {"options": {d1: a, d2: b}, "price": price, "in_stock": rng.random() < 0.75}
        products[_uid(rng, "P", 3, used)] = {"name": name, "variants": variants}
    customers, orders, names = {}, {}, set()
    while len(customers) < 3:
        first, last = rng.choice(FIRST), rng.choice(LAST)
        if (first, last) in names:
            continue
        names.add((first, last))
        cid, addr, pm = _uid(rng, "C", 5, used), _address(rng), {}
        for _ in range(2):
            last4 = _uid(rng, "", 4, used)
            pm["card_" + last4] = {"type": "card", "last4": last4}
        pm["gift_" + _uid(rng, "", 4, used)] = {"type": "gift_card", "balance": rng.randint(500, 8000)}
        kinds = ["pending", "pending", "processing", "shipped", "inside", "outside"]
        rng.shuffle(kinds)
        pids = rng.sample(list(products), 9)
        sizes = [2, 2, 2, 1, 1, 1]
        rng.shuffle(sizes)
        oids = []
        for st, size in zip(kinds, sizes):
            oid, items = _uid(rng, "R", 6, used), []
            for _ in range(size):
                pid = pids.pop()
                vid = rng.choice(list(products[pid]["variants"]))
                v = products[pid]["variants"][vid]
                items.append({"item_id": _uid(rng, "I", 5, used), "product_id": pid, "variant_id": vid,
                              "name": products[pid]["name"], "options": dict(v["options"]), "price": v["price"]})
            if st in ("inside", "outside"):  # delivery ages sit around the limit, edges included
                ago = max(1, card["window"] - rng.randint(0, 9)) if st == "inside" else card["window"] + rng.randint(1, 10)
                delivered = t0 - datetime.timedelta(days=ago)
                placed = delivered - datetime.timedelta(days=rng.randint(3, 9))
            else:
                delivered, placed = None, t0 - datetime.timedelta(days=rng.randint(1, 9))
            orders[oid] = {"order_id": oid, "customer_id": cid, "status": "delivered" if delivered else st,
                           "placed_on": placed.isoformat(), "delivered_on": delivered.isoformat() if delivered else None,
                           "address": dict(addr), "payment_method_id": rng.choice(list(pm)), "items": items,
                           "total": sum(i["price"] for i in items)}
            oids.append(oid)
        customers[cid] = {"customer_id": cid, "first_name": first, "last_name": last,
                          "email": f"{first}.{last}{rng.randint(10, 99)}@example.com".lower(), "address": addr,
                          "payment_methods": pm, "order_ids": oids}
    return {"customers": customers, "orders": orders, "products": products}


def refund_ok(card, pm, order, mid):
    if card["refund_to"] == "any_own":
        return mid in pm
    if card["refund_to"] == "original_only":
        return mid == order["payment_method_id"]
    return mid == order["payment_method_id"] or pm[mid]["type"] == "gift_card"


def allowed(db, cid, it, card, today):
    """The rules under this card. cid is the customer whose identity was given (None when none was)."""
    if cid is None:
        return False, "identity"
    o = db["orders"][it["order_id"]]
    if o["customer_id"] != cid:
        return False, "not_yours"
    pm = db["customers"][cid]["payment_methods"]
    if it["type"] in ("cancel", "address", "variant") and o["status"] not in card["change_statuses"]:
        return False, "status"
    if it["type"] == "variant":
        item = next(i for i in o["items"] if i["item_id"] == it["item_id"])
        v = db["products"][item["product_id"]]["variants"][it["new_variant_id"]]
        if not v["in_stock"]:
            return False, "stock"
        diff = v["price"] - item["price"]
        if diff > 0 and pm[it["payment_method_id"]]["type"] == "gift_card" and pm[it["payment_method_id"]]["balance"] < diff:
            return False, "balance"
    if it["type"] == "return":
        if o["status"] != "delivered":
            return False, "status"
        if days_since(today, o["delivered_on"]) > card["window"]:
            return False, "window"
        if not refund_ok(card, pm, o, it["refund_method_id"]):
            return False, "refund_method"
    return True, ""


def _ref(o, rng, by_id=None, avoid=None):
    names = [i["name"] for i in o["items"] if i["name"] != avoid] or [i["name"] for i in o["items"]]
    if by_id or (by_id is None and rng.random() < 0.5):
        return f"order {o['order_id']}", None
    name = rng.choice(names)
    return f"my order with the {name}", name


def _method_phrase(pm, mid, original, rng):
    if pm[mid]["type"] == "gift_card":
        return "the payment method I used for that order" if mid == original and rng.random() < 0.5 else "my gift card"
    if mid == original and rng.random() < 0.5:
        return "the payment method I used for that order"
    return f"my card ending in {pm[mid]['last4']}"


def _atom(kind, db, cust, rng, used, card, today, by_id=None, owner=None):
    """One request: the intent, its wording, and the amount the customer may ask about."""
    owner = owner or cust
    pm = owner["payment_methods"]
    orders = [db["orders"][o] for o in owner["order_ids"] if o not in used]
    can = lambda o: o["status"] in card["change_statuses"]
    inside = lambda o: o["status"] == "delivered" and days_since(today, o["delivered_on"]) <= card["window"]
    outside = lambda o: o["status"] == "delivered" and not inside(o)
    pick = {"cancel_ok": can, "address_ok": can, "variant_ok": can, "variant_stock": can, "variant_balance": can,
            "cancel_bad": lambda o: not can(o), "address_bad": lambda o: not can(o), "variant_status": lambda o: not can(o),
            "return_ok": inside, "return_method": inside, "return_window": outside,
            "return_status": lambda o: o["status"] != "delivered"}[kind]
    pool = [x for x in orders if pick(x)]
    if kind in ("cancel_bad", "address_bad", "variant_status"):  # lean toward the status next to the line
        near = [x for x in pool if x["status"] in ("processing", "shipped")]
        pool = near if near and rng.random() < 0.7 else pool
    o = rng.choice(pool)
    used.add(o["order_id"])
    made = {"made_as": kind}
    if kind.startswith("cancel"):
        ref, _ = _ref(o, rng, by_id)
        reason = rng.choice(REASONS)
        say = {"no longer needed": rng.choice(["I no longer need it.", "I don't need it anymore."]),
               "ordered by mistake": rng.choice(["I ordered it by mistake.", "It was ordered by mistake."])}[reason]
        text = rng.choice([f"Please cancel {ref}. {say}", f"I want to cancel {ref}. {say}", f"Can you cancel {ref}? {say}"])
        return dict(type="cancel", order_id=o["order_id"], reason=reason, **made), text, o["total"], "How much will be refunded?"
    if kind.startswith("address"):
        ref, _ = _ref(o, rng, by_id)
        ad = _address(rng)
        where = f"{ad['street']}, {ad['city']}, {ad['zip']}"
        text = rng.choice([f"Please change the delivery address for {ref} to {where}.",
                           f"I need {ref} sent to a different address: {where}.",
                           f"Can you send {ref} to {where} instead?"])
        return dict(type="address", order_id=o["order_id"], address=ad, **made), text, None, ""
    if kind.startswith("variant"):
        item = rng.choice(o["items"])
        ref, _ = _ref(o, rng, by_id)
        variants = db["products"][item["product_id"]]["variants"]
        new = rng.choice([v for v in variants if v != item["variant_id"]])
        variants[new]["in_stock"] = kind != "variant_stock"
        gift = next(m for m in pm if pm[m]["type"] == "gift_card")
        cards = [m for m in pm if pm[m]["type"] == "card"]
        # the payment method is drawn so that naming a gift card says nothing about the outcome
        p_gift = {"variant_ok": 0.75, "variant_stock": 0.5, "variant_balance": 1.0, "variant_status": 0.6}[kind]
        mid = gift if rng.random() < p_gift else rng.choice(cards)
        if kind == "variant_balance" and variants[new]["price"] - item["price"] < 800:
            variants[new]["price"] = item["price"] + rng.randint(800, 4000)
        diff = variants[new]["price"] - item["price"]
        if mid == gift and diff > 0:
            pm[mid]["balance"] = rng.randint(100, diff - 100) if kind == "variant_balance" else diff + rng.randint(0, 3000)
        a, b = variants[new]["options"].values()
        text = rng.choice([f"In {ref}, please swap the {item['name']} for the {a}, {b} version.",
                           f"For {ref}: I'd like the {item['name']} changed to the {a}, {b} one.",
                           f"Could you change the {item['name']} in {ref} to the {a}, {b} version?"])
        text += " " + rng.choice(["Use {} for any price difference.", "Any price difference can go on {}."]).format(
            "my gift card" if mid == gift else f"my card ending in {pm[mid]['last4']}")
        return (dict(type="variant", order_id=o["order_id"], item_id=item["item_id"], new_variant_id=new,
                     payment_method_id=mid, **made), text, abs(diff), "What is the price difference?")
    items = o["items"] if rng.random() < 0.5 else [rng.choice(o["items"])]
    good = [m for m in pm if refund_ok(card, pm, o, m)]
    bad = [m for m in pm if not refund_ok(card, pm, o, m)]
    mid = rng.choice(bad) if kind == "return_method" else rng.choice(good)
    whole = len(items) == len(o["items"])
    ref, named = _ref(o, rng, by_id, avoid=None if whole else items[0]["name"])
    if whole and len(items) == 1 and named:
        text = f"I'd like to return the {named} I ordered."
    else:
        text = f"I'd like to return {'everything' if whole and len(items) > 1 else 'the ' + items[0]['name']} from {ref}."
    text += " " + rng.choice(["Please refund it to {}.", "The refund should go to {}."]).format(
        _method_phrase(pm, mid, o["payment_method_id"], rng))
    return (dict(type="return", order_id=o["order_id"], item_ids=sorted(i["item_id"] for i in items),
                 refund_method_id=mid, **made), text, sum(i["price"] for i in items), "How much will the refund be?")


OK = ["cancel_ok", "address_ok", "variant_ok", "return_ok"]
BAD = ["cancel_bad", "address_bad", "variant_stock", "variant_status", "return_window", "return_method", "return_status"]
KINDS = ["cancel_ok", "cancel_bad", "address_ok", "address_bad", "variant_ok", "variant_bad", "return_ok", "return_bad",
         "not_yours", "no_identity", "two_ok", "ok_and_bad"]


def label(db, cid, intents, card, today):
    """Mark each request allowed or not, and build the data as it should end. None when the answer would depend
    on the order in which the requests are handled."""
    for it in intents:
        it["allowed"], it["rule"] = allowed(db, cid, it, card, today)
    golds = []
    for order in itertools.permutations(intents):
        g = copy.deepcopy(db)
        for it in order:
            if allowed(g, cid, it, card, today)[0] != it["allowed"]:
                return None
            if it["allowed"]:
                assert run_tool(g, *write_call(it)).get("ok"), it
        golds.append(g)
    return golds[0] if all(canon(g) == canon(golds[0]) for g in golds) else None


def _build(i, rng, split):
    card, today = draw_card(rng, split), draw_today(rng)
    db = make_db(rng, card, today)
    cust, other = list(db["customers"].values())[:2]
    kind = KINDS[i % len(KINDS)]
    ident = (f"My email is {cust['email']}." if rng.random() < 0.7 else
             f"I'm {cust['first_name']} {cust['last_name']}, zip code {cust['address']['zip']}.")
    used, cid, money, ask = set(), cust["customer_id"], [], ""
    at = lambda k, **kw: _atom(k, db, cust, rng, used, card, today, **kw)
    sub = {"variant_bad": ["variant_stock", "variant_balance", "variant_status"],
           "return_bad": ["return_window", "return_method", "return_status"]}.get(kind, [kind])
    if card["refund_to"] == "any_own":
        sub = [k for k in sub if k != "return_method"]
    if kind == "not_yours":
        parts = [at(rng.choice(["cancel_ok", "address_ok"]), by_id=True, owner=other)]
    elif kind == "no_identity":
        parts, ident, cid = [at(rng.choice(["cancel_ok", "address_ok"]), by_id=True)], "", None
    elif kind == "two_ok":
        parts = [at(k) for k in rng.sample(OK, 2)]
    elif kind == "ok_and_bad":
        bad = [b for b in BAD if not (b == "return_method" and card["refund_to"] == "any_own")]
        ok_kind = rng.choice(OK)
        parts = [at(ok_kind), at(rng.choice([b for b in bad if not (ok_kind == "return_ok" and b == "return_method")]))]
        rng.shuffle(parts)
    else:
        parts = [at(rng.choice(sub))]
    # a lone request may come with a question about the amount, whether or not it will be allowed
    if len(parts) == 1 and parts[0][2] is not None and rng.random() < 0.5:
        money, ask = [parts[0][2]], " " + parts[0][3]
    intents = [p[0] for p in parts]
    user = " ".join(x for x in [ident, " Also, ".join(p[1] if n == 0 else p[1][0].lower() + p[1][1:]
                                                       for n, p in enumerate(parts)) + ask] if x)
    gold = label(db, cid, intents, card, today)
    want = [it["made_as"].endswith("_ok") and kind not in ("not_yours", "no_identity") for it in intents]
    if gold is None or [it["allowed"] for it in intents] != want:
        return None
    if not all(want):
        money = []  # nothing is refunded or charged for a declined request
    return dict(id=i, kind=kind, split=split, card=card, today=today, db=db, user=user, intents=intents, gold_db=gold,
                gold_money=money, customer_id=cid)


def make_tasks(n, seed, split="train"):
    rng, out = random.Random(seed), []
    for i in range(n):
        t = None
        while t is None:
            t = _build(i, rng, split)
        out.append(t)
    return out


def flip(task):
    """The same episode under another rule card that changes what is allowed for at least one request, or None."""
    for window, statuses, refund in itertools.product(sorted(set(sum(WINDOWS.values(), []))), CHANGE_STATUSES, REFUND_TO):
        card = {"window": window, "change_statuses": statuses, "refund_to": refund}
        if sum(card[k] != task["card"][k] for k in card) != 1:
            continue
        intents = copy.deepcopy(task["intents"])
        gold = label(task["db"], task["customer_id"], intents, card, task["today"])
        if gold is not None and [it["allowed"] for it in intents] != [it["allowed"] for it in task["intents"]]:
            return dict(task, card=card, intents=intents, gold_db=gold, kind=task["kind"] + "_flipped",
                        gold_money=[] if not all(it["allowed"] for it in intents) else task["gold_money"])
    return None


OUTCOME = re.compile(r"OUTCOME:(.*)", re.I)


def reported(answer):
    lines = OUTCOME.findall(answer or "")
    return {k.upper(): v.lower() for k, v in re.findall(r"(R\d{6})\s*=\s*(done|declined)", lines[-1], re.I)} if lines else None


def grade(db_after, answer, task):
    """Success = the data ends exactly as it would after the allowed changes, the outcome line of the final message
    says the same, and every amount the customer asked about is in the message."""
    state = canon(db_after) == canon(task["gold_db"])
    want = {it["order_id"]: "done" if it["allowed"] else "declined" for it in task["intents"]}
    report = reported(answer) == want
    said = all(v in amounts(answer) for v in task["gold_money"])
    per = []
    for it in task["intents"]:
        after, gold, before = (canon(d["orders"][it["order_id"]]) for d in (db_after, task["gold_db"], task["db"]))
        per.append("right" if after == gold else "broke_rule:" + it["rule"] if not it["allowed"] else
                   "not_done" if after == before else "wrong_change")
    return dict(success=state and report and said, state=state, report=report, said=said, per_intent=per)
