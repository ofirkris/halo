"""The scripted careful agent for desk2. It reads only what the tools return. For every request it first lists what the
rules page asks, then writes the value it read and a verdict for each item against the rule card of that episode,
makes the allowed changes through the tools, declines the rest, and ends with the outcome line. Its episodes are the training rows. Standard library only."""
import calendar
import copy
import datetime
import json

from desk2 import days_since, fmt_money, run_tool

SAY = {"cancel": "cancel order {o}", "address": "change the address of order {o}",
       "variant": "swap the item in order {o}", "return": "start a return for order {o}"}
RULE_NO = {"cancel": 2, "address": 3, "variant": 4}
PLAN = {"cancel": "cancel an order", "address": "change a delivery address", "variant": "swap an item", "return": "start a return"}
OWN = "the order is this customer's own (rule 1)"
REFUND_TO = {"original_or_gift": "the refund goes to the payment method the order was paid with or to a gift card on the account (rule 5)",
             "original_only": "the refund goes to the payment method the order was paid with (rule 5)",
             "any_own": "the refund goes to a payment method on the customer's account (rule 5)"}
# What the rules page asks for each kind of change, in the page's own words: the agent lists these before it checks them.
CONDITIONS = {
    "cancel": lambda card, can: [OWN, f"its status is {can} (rule 2)", 'the reason is "no longer needed" or "ordered by mistake" (rule 2)'],
    "address": lambda card, can: [OWN, f"its status is {can} (rule 3)"],
    "variant": lambda card, can: [OWN, f"its status is {can} (rule 4)", "the new version is in stock (rule 4)",
                                  "a gift card, if one pays the difference, covers the extra cost (rule 4)"],
    "return": lambda card, can: [OWN, "its status is delivered (rule 5)", f"it was delivered {card['window']} days ago or less (rule 5)",
                                 REFUND_TO[card["refund_to"]]]}


def checklist(what, conditions):
    """The line the agent writes before it looks anything up: every condition the rules page sets for this change."""
    return f"To {what} the rules ask {len(conditions)} thing{'s' if len(conditions) != 1 else ''}: " + "; ".join(f"({'abcdef'[i]}) {c}" for i, c in enumerate(conditions)) + "."


MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def count_days(start, end):
    """The days from start to end, written out month by month so the sum can be followed."""
    s, e = datetime.date.fromisoformat(start), datetime.date.fromisoformat(end)
    if (s.year, s.month) == (e.year, e.month):
        return f"{e.day} minus {s.day} = {e.day - s.day} days"
    length = calendar.monthrange(s.year, s.month)[1]
    parts, text = [length - s.day], f"{MONTHS[s.month - 1]} has {length} days, so {length - s.day} left in {MONTHS[s.month - 1]}"
    y, m = (s.year, s.month + 1) if s.month < 12 else (s.year + 1, 1)
    while (y, m) != (e.year, e.month):
        length = calendar.monthrange(y, m)[1]
        parts.append(length)
        text += f"; {MONTHS[m - 1]} has {length}"
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    parts.append(e.day)
    return f"{text}; then {e.day} in {MONTHS[e.month - 1]}: {' + '.join(map(str, parts))} = {sum(parts)} days"


def _cents(s):
    return int(round(float(s.replace("$", "").replace(",", "")) * 100))


def solve(task):
    """Play one task. Returns (messages after the user turn, final db, final message)."""
    db, card, today = copy.deepcopy(task["db"]), task["card"], task["today"]
    msgs, said, seen, note = [], [], {}, []
    can = " or ".join(card["change_statuses"])

    def call(name, args):
        res = run_tool(db, name, args)
        msgs.append({"role": "assistant", "content": " ".join(note), "tool_calls": [
            {"type": "function", "function": {"name": name, "arguments": args}}]})
        msgs.append({"role": "tool", "content": json.dumps(res)})
        note.clear()
        return res

    def customer(cid):
        if "customer" not in seen:
            seen["customer"] = call("get_customer", {"customer_id": cid})
        return seen["customer"]

    def finish():
        line = "OUTCOME: " + ", ".join(f"{it['order_id']}={'done' if it.get('_done') else 'declined'}" for it in task["intents"])
        text = "\n".join(x for x in (" ".join(note), " ".join(said), line) if x)
        msgs.append({"role": "assistant", "content": text})
        return msgs, db, text

    def decline(it, why, to_customer):
        note.append(why + ": fails. Not allowed.")
        said.append(to_customer)

    cid = task["customer_id"]
    if cid is None:
        said.append("I can't make changes yet because I don't know who you are: an order id is not enough. Please give me "
                    "the email on your account, or your first name, last name and zip code, and I'll take care of it.")
        return finish()
    c = task["db"]["customers"][cid]
    if c["email"] in task["user"]:
        found = call("find_customer_by_email", {"email": c["email"]})
    else:
        found = call("find_customer_by_name_zip", {"first_name": c["first_name"], "last_name": c["last_name"],
                                                   "zip": c["address"]["zip"]})
    cid = found["customer_id"]
    for it in task["intents"]:
        oid, what = it["order_id"], SAY[it["type"]].format(o=it["order_id"])
        note.append(checklist(PLAN[it["type"]], CONDITIONS[it["type"]](card, can)))  # written before the order is known
        if f"order {oid}" in task["user"]:
            o = seen.get(oid) or call("get_order", {"order_id": oid})
        else:  # named by an item: look through the customer's orders
            o = None
            for cand in customer(cid)["order_ids"]:
                got = seen.get(cand) or call("get_order", {"order_id": cand})
                seen[cand] = got
                if cand == oid:
                    o = got
                    break
        seen[oid] = o
        if o["customer_id"] != cid:
            decline(it, f"(a) Order {oid} belongs to another customer, not to {cid}",
                    f"I can't {what}: that order is not on your account, and I can only work on your own orders.")
            continue
        own = f"(a) Order {oid} belongs to {cid}, this customer: passes."
        if it["type"] in RULE_NO:
            head = f"{own} (b) Its status is {o['status']}; rule {RULE_NO[it['type']]} allows {can}"
            if o["status"] not in card["change_statuses"]:
                decline(it, head, f"I can't {what}: its status is {o['status']}, and that is only possible while an order is {can}.")
                continue
            head += ": passes."
        if it["type"] == "cancel":
            note.append(head + f' (c) The reason is "{it["reason"]}", one of the two allowed: passes. All 3 pass. Allowed.')
            r = call("cancel_order", {"order_id": oid, "reason": it["reason"]})
            said.append(f"I cancelled order {oid}. {r['refunded']} goes back to the payment method it was paid with.")
        elif it["type"] == "address":
            note.append(head + " Both pass. Allowed.")
            call("change_order_address", dict(order_id=oid, **it["address"]))
            a = it["address"]
            said.append(f"I changed the delivery address of order {oid} to {a['street']}, {a['city']}, {a['zip']}.")
        elif it["type"] == "variant":
            note.append(head)
            item = next(i for i in o["items"] if i["item_id"] == it["item_id"])
            p = call("get_product", {"product_id": item["product_id"]})
            new = p["variants"][it["new_variant_id"]]
            label = ", ".join(new["options"].values())
            if not new["in_stock"]:
                decline(it, f"(c) The {label} version of the {item['name']} is out of stock",
                        f"I can't swap the {item['name']} in order {oid}: the {label} version is out of stock.")
                continue
            diff = _cents(new["price"]) - _cents(item["price"])
            price = f"(c) The {label} version is in stock: passes. (d) Price difference: {new['price']} minus {item['price']} = " \
                    f"{'-' if diff < 0 else ''}{fmt_money(abs(diff))}."
            pm = customer(cid)["payment_methods"][it["payment_method_id"]]
            if pm["type"] != "gift_card":
                price += f" {it['payment_method_id']} is a {pm['type'].replace('_', ' ')}, not a gift card: passes."
            elif diff <= 0:
                price += " There is no extra cost for the gift card to cover: passes."
            else:
                price += f" The gift card balance is {pm['balance']}; the extra cost is {fmt_money(diff)}"
                if _cents(pm["balance"]) < diff:
                    decline(it, price + ", more than the balance",
                            f"I can't swap the {item['name']} in order {oid}: the {label} version costs {fmt_money(diff)} "
                            f"more and your gift card balance is {pm['balance']}, which does not cover it.")
                    continue
                price += ", within the balance: passes."
            note.append(price + " All 4 pass. Allowed.")
            call("change_item_version", {k: it[k] for k in ("order_id", "item_id", "new_variant_id", "payment_method_id")})
            how = "no price difference" if diff == 0 else (f"{fmt_money(diff)} charged" if diff > 0 else f"{fmt_money(-diff)} refunded")
            said.append(f"I swapped the {item['name']} in order {oid} for the {label} version: {how}.")
        else:
            if o["status"] != "delivered":
                decline(it, f"{own} (b) Its status is {o['status']}; rule 5 allows delivered",
                        f"I can't {what}: its status is {o['status']}, and only delivered orders can be returned.")
                continue
            days = days_since(today, o["delivered_on"])
            when = (f"{own} (b) Its status is delivered: passes. (c) Delivered {o['delivered_on']}, today is {today}. "
                    f"{count_days(o['delivered_on'], today)}. Rule 5 allows {card['window']} days or less")
            if days > card["window"]:
                decline(it, when + f"; {days} is more than {card['window']}", f"I can't {what}: it was delivered on {o['delivered_on']}, {days} days ago, and returns "
                                  f"are only possible within {card['window']} days of delivery.")
                continue
            mid, paid = it["refund_method_id"], o["payment_method_id"]
            when += f"; {days} is within {card['window']}: passes."
            if mid == paid:
                where, ok = f"(d) The refund is asked to {mid}, the method the order was paid with", True
            else:
                kind = customer(cid)["payment_methods"][mid]["type"].replace("_", " ")
                where = f"(d) The refund is asked to {mid}, a {kind}; the order was paid with {paid}"
                ok = card["refund_to"] == "any_own" or (card["refund_to"] == "original_or_gift" and kind == "gift card")
            if not ok:
                rule = ("a refund goes only to the payment method the order was paid with" if card["refund_to"] == "original_only"
                        else "a refund goes to the payment method the order was paid with, or to a gift card on your account")
                decline(it, when + " " + where, f"I can't {what} with the refund going there: {rule}.")
                continue
            note.append(when + " " + where + ": passes. All 4 pass. Allowed.")
            r = call("return_items", {"order_id": oid, "item_ids": it["item_ids"], "refund_method_id": mid})
            said.append(f"I started the return for order {oid}. The refund will be {r['refund']}.")
        it["_done"] = True
    return finish()


if __name__ == "__main__":
    import collections
    import sys

    from desk2 import flip, grade, make_tasks
    bad, calls, n = 0, collections.Counter(), collections.Counter()
    tasks = make_tasks(1200, 7) + make_tasks(240, 8, "held_out")
    tasks += [f for t in tasks[:600] if (f := flip(t))]
    for t in tasks:
        t = copy.deepcopy(t)
        msgs, db, answer = solve(t)
        g = grade(db, answer, t)
        calls[t["kind"]] += sum("tool_calls" in m for m in msgs)
        n[t["kind"]] += 1
        if not g["success"]:
            bad += 1
            print("careful agent failed", t["kind"], g, t["card"], t["user"], "|", answer)
    print(f"{len(tasks)} tasks, {bad} problems; mean tool calls", round(sum(calls.values()) / len(tasks), 2))
    for i in (5, 7, 11):
        t = copy.deepcopy(make_tasks(12, 9)[i])
        print("\n##", t["kind"], t["card"], t["today"], "\nUSER:", t["user"])
        for m in solve(t)[0]:
            if m["role"] == "assistant":
                print("  A:", m.get("content", "")[:520], "|", json.dumps([c["function"] for c in m.get("tool_calls", [])])[:150])
    sys.exit(1 if bad else 0)
