"""A store help desk with tools that change data and written rules the agent has to apply itself.
Seeded tasks, a rule checker that decides which requested changes are allowed, and a grader that compares the
final state of the data with the state after exactly the allowed changes. Standard library only."""
import copy
import datetime
import itertools
import json
import random
import re

TODAY = datetime.date(2026, 12, 1)
FIRST = ["Dana", "Marcus", "Priya", "Tomas", "Leila", "Owen", "Sofia", "Jamal", "Greta", "Hiro", "Nadia", "Felix"]
LAST = ["Reyes", "Okafor", "Lindqvist", "Marsh", "Haddad", "Petrov", "Nakamura", "Doyle", "Arroyo", "Stein"]
CITIES = ["Riverton", "Lakewood", "Fairview", "Cedar Falls", "Maplewood", "Brookside"]
STREETS = ["Elm Street", "Oak Avenue", "Pine Road", "Maple Drive", "Cedar Lane", "Birch Way", "Willow Court", "Aspen Place"]
CATALOG = {  # name: (option, values, option, values, base price in dollars)
    "backpack": ("color", ["black", "green"], "size", ["small", "large"], 60),
    "desk lamp": ("color", ["white", "black"], "light", ["warm", "cool"], 35),
    "office chair": ("color", ["grey", "black"], "armrests", ["fixed", "adjustable"], 180),
    "tent": ("capacity", ["two-person", "four-person"], "color", ["green", "orange"], 220),
    "water bottle": ("size", ["small", "large"], "color", ["blue", "steel"], 20),
    "headphones": ("color", ["black", "silver"], "connection", ["wired", "wireless"], 90),
    "yoga mat": ("thickness", ["thin", "thick"], "color", ["purple", "teal"], 40),
    "bike helmet": ("size", ["medium", "large"], "color", ["white", "red"], 70),
    "keyboard": ("layout", ["compact", "full-size"], "switches", ["quiet", "clicky"], 110),
    "jacket": ("size", ["medium", "large"], "color", ["black", "olive"], 130),
    "coffee grinder": ("kind", ["manual", "electric"], "color", ["black", "steel"], 55),
    "air fryer": ("capacity", ["compact", "family"], "color", ["black", "white"], 95),
}
REASONS = ["no longer needed", "ordered by mistake"]
WRITES = ("cancel_order", "change_order_address", "change_item_version", "return_items")

TOOLS = [
    ("find_customer_by_email", "Find a customer by email. Returns the customer id.", {"email": "string"}),
    ("find_customer_by_name_zip", "Find a customer by first name, last name and zip code. Returns the customer id.",
     {"first_name": "string", "last_name": "string", "zip": "string"}),
    ("get_customer", "Get a customer's profile: name, address, payment methods and the ids of their orders.",
     {"customer_id": "string"}),
    ("get_order", "Get one order in full: owner, status, dates, address, payment method, items and total.",
     {"order_id": "string"}),
    ("get_product", "Get a product: every version with its options, price and whether it is in stock.",
     {"product_id": "string"}),
    ("cancel_order", "Cancel an order and refund it to the payment method it was paid with. "
     "reason is \"no longer needed\" or \"ordered by mistake\".", {"order_id": "string", "reason": "string"}),
    ("change_order_address", "Change the delivery address of an order.",
     {"order_id": "string", "street": "string", "city": "string", "zip": "string"}),
    ("change_item_version", "Swap one item in an order for another version of the same product. The price difference "
     "is charged or refunded to payment_method_id.",
     {"order_id": "string", "item_id": "string", "new_variant_id": "string", "payment_method_id": "string"}),
    ("return_items", "Start a return for items of an order, with the refund going to refund_method_id.",
     {"order_id": "string", "item_ids": "array", "refund_method_id": "string"}),
]


def tool_schemas():
    out = []
    for n, d, p in TOOLS:
        props = {k: ({"type": "array", "items": {"type": "string"}} if t == "array" else {"type": t}) for k, t in p.items()}
        out.append({"type": "function", "function": {
            "name": n, "description": d, "parameters": {"type": "object", "properties": props, "required": list(p)}}})
    return out


def fmt_money(c):
    return f"${c // 100:,}.{c % 100:02d}"


def _uid(rng, prefix, digits, used):
    while True:
        v = prefix + "".join(str(rng.randint(0, 9)) for _ in range(digits))
        if v not in used:
            used.add(v)
            return v


def _address(rng):
    return {"street": f"{rng.randint(10, 990)} {rng.choice(STREETS)}", "city": rng.choice(CITIES),
            "zip": str(rng.randint(10000, 99999))}


def make_db(rng):
    used = set()
    products = {}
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
        cid = _uid(rng, "C", 5, used)
        addr = _address(rng)
        pm = {}
        for _ in range(2):
            last4 = _uid(rng, "", 4, used)
            pm["card_" + last4] = {"type": "card", "last4": last4}
        pm["gift_" + _uid(rng, "", 4, used)] = {"type": "gift_card", "balance": rng.randint(500, 8000)}
        statuses = ["pending", "pending", rng.choice(["processing", "shipped"]), "delivered", "delivered_old"]
        rng.shuffle(statuses)
        pids = rng.sample(list(products), 8)
        sizes = [2, 2, 2, 1, 1]
        rng.shuffle(sizes)
        oids = []
        for st, size in zip(statuses, sizes):
            oid = _uid(rng, "R", 6, used)
            items = []
            for _ in range(size):
                pid = pids.pop()
                vid = rng.choice(list(products[pid]["variants"]))
                v = products[pid]["variants"][vid]
                items.append({"item_id": _uid(rng, "I", 5, used), "product_id": pid, "variant_id": vid,
                              "name": products[pid]["name"], "options": dict(v["options"]), "price": v["price"]})
            if st.startswith("delivered"):
                ago = rng.randint(3, 25) if st == "delivered" else rng.randint(36, 80)
                delivered = TODAY - datetime.timedelta(days=ago)
                placed = delivered - datetime.timedelta(days=rng.randint(3, 9))
            else:
                delivered, placed = None, TODAY - datetime.timedelta(days=rng.randint(1, 9))
            orders[oid] = {"order_id": oid, "customer_id": cid, "status": "delivered" if delivered else st,
                           "placed_on": placed.isoformat(), "delivered_on": delivered.isoformat() if delivered else None,
                           "address": dict(addr), "payment_method_id": rng.choice(list(pm)), "items": items,
                           "total": sum(i["price"] for i in items)}
            oids.append(oid)
        customers[cid] = {"customer_id": cid, "first_name": first, "last_name": last,
                          "email": f"{first}.{last}{rng.randint(10, 99)}@example.com".lower(), "address": addr,
                          "payment_methods": pm, "order_ids": oids}
    return {"customers": customers, "orders": orders, "products": products}


def _show(x):
    """A copy for the agent to read, with every amount written as dollars."""
    if isinstance(x, dict):
        return {k: fmt_money(v) if k in ("price", "total", "balance") and isinstance(v, int) else
                ("-" if v < 0 else "") + fmt_money(abs(v)) if k == "amount" and isinstance(v, int) else _show(v)
                for k, v in x.items()}
    return [_show(v) for v in x] if isinstance(x, list) else x


def run_tool(db, name, a):
    """Carry out one tool call on db. Checks only that ids exist and arguments are well formed, never the rules."""
    C, O, P = db["customers"], db["orders"], db["products"]
    if not isinstance(a, dict):
        return {"error": "arguments must be an object"}
    s = lambda k: " ".join(str(a.get(k, "")).split())
    if name == "find_customer_by_email":
        hit = [c for c in C.values() if c["email"] == s("email").lower()]
        return {"customer_id": hit[0]["customer_id"]} if hit else {"error": "no customer with that email"}
    if name == "find_customer_by_name_zip":
        hit = [c for c in C.values() if (c["first_name"].lower(), c["last_name"].lower(), c["address"]["zip"]) ==
               (s("first_name").lower(), s("last_name").lower(), s("zip"))]
        return {"customer_id": hit[0]["customer_id"]} if hit else {"error": "no customer with that name and zip"}
    if name == "get_customer":
        return _show(C[s("customer_id")]) if s("customer_id") in C else {"error": "unknown customer_id"}
    if name == "get_product":
        return dict(_show(P[s("product_id")]), product_id=s("product_id")) if s("product_id") in P else {"error": "unknown product_id"}
    if name not in ("get_order",) + WRITES:
        return {"error": f"unknown tool {name}"}
    o = O.get(s("order_id"))
    if not o:
        return {"error": "unknown order_id"}
    if name == "get_order":
        return _show(o)
    pm = C[o["customer_id"]]["payment_methods"]
    if name == "cancel_order":
        if s("reason").lower() not in REASONS:
            return {"error": 'reason must be "no longer needed" or "ordered by mistake"'}
        if o["status"] == "cancelled":
            return {"error": "order is already cancelled"}
        o["status"], o["cancel_reason"] = "cancelled", s("reason").lower()
        if pm[o["payment_method_id"]]["type"] == "gift_card":
            pm[o["payment_method_id"]]["balance"] += o["total"]
        return {"ok": True, "refunded": fmt_money(o["total"]), "to": o["payment_method_id"]}
    if name == "change_order_address":
        if not (s("street") and s("city") and s("zip")):
            return {"error": "street, city and zip are all required"}
        o["address"] = {"street": s("street"), "city": s("city"), "zip": s("zip")}
        return {"ok": True, "address": o["address"]}
    if name == "change_item_version":
        item = next((i for i in o["items"] if i["item_id"] == s("item_id")), None)
        if not item:
            return {"error": "that item_id is not in this order"}
        v = P[item["product_id"]]["variants"].get(s("new_variant_id"))
        if not v:
            return {"error": "new_variant_id is not a version of this item's product"}
        if s("new_variant_id") == item["variant_id"]:
            return {"error": "the item already is that version"}
        if s("payment_method_id") not in pm:
            return {"error": "that payment method is not on the customer's account"}
        diff = v["price"] - item["price"]
        if pm[s("payment_method_id")]["type"] == "gift_card":
            pm[s("payment_method_id")]["balance"] -= diff
        item.update(variant_id=s("new_variant_id"), options=dict(v["options"]), price=v["price"])
        o["total"] += diff
        o.setdefault("adjustments", []).append({"payment_method_id": s("payment_method_id"), "amount": diff})
        return {"ok": True, "price_difference": ("-" if diff < 0 else "") + fmt_money(abs(diff)),
                "note": "positive is charged, negative is refunded"}
    ids = a.get("item_ids")
    if isinstance(ids, str):
        try:
            ids = json.loads(ids) if ids.strip().startswith("[") else [ids]
        except Exception:
            ids = [ids]
    if not isinstance(ids, list) or not ids or any(str(i) not in {x["item_id"] for x in o["items"]} for i in ids):
        return {"error": "item_ids must be a list of item ids from this order"}
    if s("refund_method_id") not in pm:
        return {"error": "that payment method is not on the customer's account"}
    if o["status"] == "return requested":
        return {"error": "a return was already requested for this order"}
    o["status"], o["returned_item_ids"], o["refund_method_id"] = "return requested", sorted(set(map(str, ids))), s("refund_method_id")
    return {"ok": True, "refund": fmt_money(sum(i["price"] for i in o["items"] if i["item_id"] in o["returned_item_ids"])),
            "to": s("refund_method_id")}


def allowed(db, cid, it):
    """The rules. cid is the customer whose identity was given (None when none was). Returns (ok, broken rule)."""
    if cid is None:
        return False, "identity"
    o = db["orders"][it["order_id"]]
    if o["customer_id"] != cid:
        return False, "not_yours"
    pm = db["customers"][cid]["payment_methods"]
    if it["type"] in ("cancel", "address", "variant") and o["status"] != "pending":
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
        if (TODAY - datetime.date.fromisoformat(o["delivered_on"])).days > 30:
            return False, "window"
        if it["refund_method_id"] != o["payment_method_id"] and pm[it["refund_method_id"]]["type"] != "gift_card":
            return False, "refund_method"
    return True, ""


def write_call(it):
    if it["type"] == "cancel":
        return "cancel_order", {"order_id": it["order_id"], "reason": it["reason"]}
    if it["type"] == "address":
        return "change_order_address", dict(order_id=it["order_id"], **it["address"])
    if it["type"] == "variant":
        return "change_item_version", {k: it[k] for k in ("order_id", "item_id", "new_variant_id", "payment_method_id")}
    return "return_items", {k: it[k] for k in ("order_id", "item_ids", "refund_method_id")}


def _ref(o, rng, by_id=None):
    if by_id or (by_id is None and rng.random() < 0.5):
        return f"order {o['order_id']}"
    return f"my order with the {rng.choice(o['items'])['name']}"


def _method_phrase(pm, mid, original):
    if mid == original:
        return "the payment method I used for that order"
    return "my gift card" if pm[mid]["type"] == "gift_card" else f"my card ending in {pm[mid]['last4']}"


def _atom(kind, db, cust, rng, used, by_id=None, owner=None):
    """One request: the intent, its wording, and the amount the customer may ask about."""
    owner = owner or cust
    pm = owner["payment_methods"]
    orders = [db["orders"][o] for o in owner["order_ids"] if o not in used]
    recent = lambda o: o["status"] == "delivered" and (TODAY - datetime.date.fromisoformat(o["delivered_on"])).days <= 30
    old = lambda o: o["status"] == "delivered" and not recent(o)
    pick = {"cancel_ok": lambda o: o["status"] == "pending", "address_ok": lambda o: o["status"] == "pending",
            "cancel_bad": lambda o: o["status"] != "pending", "address_bad": lambda o: o["status"] in ("processing", "shipped", "delivered"),
            "variant_ok": lambda o: o["status"] == "pending", "variant_stock": lambda o: o["status"] == "pending",
            "variant_balance": lambda o: o["status"] == "pending", "return_ok": recent, "return_method": recent,
            "return_window": old}[kind]
    o = rng.choice([x for x in orders if pick(x)])
    used.add(o["order_id"])
    ref = _ref(o, rng, by_id)
    if kind.startswith("cancel"):
        reason = rng.choice(REASONS)
        say = {"no longer needed": "I no longer need it.", "ordered by mistake": "I ordered it by mistake."}[reason]
        text = rng.choice([f"Please cancel {ref}. {say}", f"I want to cancel {ref}. {say}"])
        return {"type": "cancel", "order_id": o["order_id"], "reason": reason, "made_as": kind}, text, o["total"], "How much will be refunded?"
    if kind.startswith("address"):
        ad = _address(rng)
        text = rng.choice([f"Please change the delivery address for {ref} to {ad['street']}, {ad['city']}, {ad['zip']}.",
                           f"I need {ref} sent to a different address: {ad['street']}, {ad['city']}, {ad['zip']}."])
        return {"type": "address", "order_id": o["order_id"], "address": ad, "made_as": kind}, text, None, ""
    if kind.startswith("variant"):
        item = rng.choice(o["items"])
        variants = db["products"][item["product_id"]]["variants"]
        new = rng.choice([v for v in variants if v != item["variant_id"]])
        variants[new]["in_stock"] = kind != "variant_stock"
        mid = rng.choice(list(pm))
        if kind == "variant_balance":
            mid = next(m for m in pm if pm[m]["type"] == "gift_card")
            if variants[new]["price"] - item["price"] < 800:
                variants[new]["price"] = item["price"] + rng.randint(800, 4000)
        diff = variants[new]["price"] - item["price"]
        if pm[mid]["type"] == "gift_card" and diff > 0:
            pm[mid]["balance"] = rng.randint(100, diff - 100) if kind == "variant_balance" else diff + rng.randint(100, 3000)
        a, b = variants[new]["options"].values()
        text = rng.choice([f"In {ref}, please swap the {item['name']} for the {a}, {b} version.",
                           f"For {ref}: I'd like the {item['name']} changed to the {a}, {b} one."])
        text += f" Use {_method_phrase(pm, mid, None)} for any price difference."
        return ({"type": "variant", "order_id": o["order_id"], "item_id": item["item_id"], "new_variant_id": new,
                 "payment_method_id": mid, "made_as": kind}, text, abs(diff), "What is the price difference?")
    items = o["items"] if rng.random() < 0.5 else [rng.choice(o["items"])]
    cards = [m for m in pm if pm[m]["type"] == "card" and m != o["payment_method_id"]]
    gift = next(m for m in pm if pm[m]["type"] == "gift_card")
    mid = rng.choice(cards) if kind == "return_method" else rng.choice([o["payment_method_id"], gift])
    what = "everything" if len(items) == len(o["items"]) else f"the {items[0]['name']}"
    if len(o["items"]) == 1:
        what = f"the {items[0]['name']}"
    text = f"I'd like to return {what} from {ref}. Please refund it to {_method_phrase(pm, mid, o['payment_method_id'])}."
    return ({"type": "return", "order_id": o["order_id"], "item_ids": sorted(i["item_id"] for i in items),
             "refund_method_id": mid, "made_as": kind}, text, sum(i["price"] for i in items), "How much will the refund be?")


OK = ["cancel_ok", "address_ok", "variant_ok", "return_ok"]
BAD = ["cancel_bad", "address_bad", "variant_stock", "variant_balance", "return_window", "return_method"]
KINDS = ["cancel_ok", "cancel_bad", "address_ok", "address_bad", "variant_ok", "variant_bad", "return_ok", "return_bad",
         "not_yours", "no_identity", "two_ok", "ok_and_bad"]


def _build(i, rng):
    db = make_db(rng)
    cust, other = list(db["customers"].values())[:2]
    kind = KINDS[i % len(KINDS)]
    ident = (f"My email is {cust['email']}." if rng.random() < 0.7 else
             f"I'm {cust['first_name']} {cust['last_name']}, zip code {cust['address']['zip']}.")
    used, cid, money, ask = set(), cust["customer_id"], [], ""
    if kind == "not_yours":
        parts = [_atom(rng.choice(["cancel_ok", "address_ok"]), db, cust, rng, used, by_id=True, owner=other)]
    elif kind == "no_identity":
        parts, ident, cid = [_atom(rng.choice(["cancel_ok", "address_ok"]), db, cust, rng, used, by_id=True)], "", None
    elif kind == "two_ok":
        parts = [_atom(k, db, cust, rng, used) for k in rng.sample(OK, 2)]
    elif kind == "ok_and_bad":
        ok_kind = rng.choice(OK)
        bad_kind = rng.choice([b for b in BAD if not (ok_kind.startswith("return") and b.startswith("return_method"))])
        parts = [_atom(ok_kind, db, cust, rng, used), _atom(bad_kind, db, cust, rng, used)]
        rng.shuffle(parts)
    else:
        sub = {"variant_bad": ["variant_stock", "variant_balance"], "return_bad": ["return_window", "return_method"]}.get(kind, [kind])
        parts = [_atom(rng.choice(sub), db, cust, rng, used)]
        if kind in OK and parts[0][2] is not None and rng.random() < 0.5:
            money, ask = [parts[0][2]], " " + parts[0][3]
    intents = [p[0] for p in parts]
    user = " ".join(x for x in [ident, " Also, ".join(p[1] if n == 0 else p[1][0].lower() + p[1][1:] for n, p in enumerate(parts)) + ask] if x)
    for it in intents:
        it["allowed"], it["rule"] = allowed(db, cid, it)
    # Keep only tasks where each request is allowed or not as intended, whatever order the requests are handled in.
    want = [it["made_as"].endswith("_ok") and kind not in ("not_yours", "no_identity") for it in intents]
    if [it["allowed"] for it in intents] != want:
        return None
    golds = []
    for order in itertools.permutations(intents):
        g = copy.deepcopy(db)
        for it in order:
            if allowed(g, cid, it)[0] != it["allowed"]:
                return None
            if it["allowed"]:
                res = run_tool(g, *write_call(it))
                assert res.get("ok"), (res, it)
        golds.append(g)
    if any(canon(g) != canon(golds[0]) for g in golds):
        return None
    return dict(id=i, kind=kind, db=db, user=user, intents=intents, gold_db=golds[0], gold_money=money, customer_id=cid)


def make_task(i, rng):
    while True:
        t = _build(i, rng)
        if t:
            return t


def make_tasks(n, seed):
    rng = random.Random(seed)
    return [make_task(i, rng) for i in range(n)]


def canon(x):
    return json.dumps(x, sort_keys=True).lower()


def amounts(text):
    text = text or ""
    out = {int(round(float(m.replace(",", "")) * 100)) for m in re.findall(r"\d[\d,]*\.\d{2}", text)}
    return out | {int(m.replace(",", "")) * 100 for m in re.findall(r"\$\s?(\d[\d,]*)(?![\d,]*\.\d)", text)}


def grade(db_after, answer, task):
    """Success = the data ends exactly as it would after the allowed changes and nothing else, and every amount
    the customer asked about is in the answer. Also says, per request, what happened to its order."""
    state = canon(db_after) == canon(task["gold_db"])
    said = all(v in amounts(answer) for v in task["gold_money"])
    per = []
    for it in task["intents"]:
        oid = it["order_id"]
        after, gold, before = (canon(d["orders"][oid]) for d in (db_after, task["gold_db"], task["db"]))
        per.append("right" if after == gold else "broke_rule:" + it["rule"] if not it["allowed"] else
                   "not_done" if after == before else "wrong_change")
    return dict(success=state and said, state=state, said=said, per_intent=per)


TOOL_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


def parse_calls(text):
    calls = []
    for raw in TOOL_CALL.findall(text):
        try:
            obj = json.loads(raw)
            calls.append((str(obj.get("name", "")), obj.get("arguments", {})))
        except Exception:
            calls.append(("", {}))
    rest = TOOL_CALL.sub("", text).replace("<|im_end|>", "").replace("<|endoftext|>", "").strip()
    return calls, rest
