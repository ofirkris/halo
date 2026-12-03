"""General check: is the tuned model still the base model away from the desk? Three parts, all graded by code:
grade-school math (GSM8K test, public), instructions about the form of a reply, and single tool calls with tools
the desks never use. Plain transformers generation, no server, no keys. Prints one JSON line.
Usage: python general_check.py --model Qwen/Qwen3-4B-Instruct-2507 --out /path/outside/repo [--adapter DIR]"""
import argparse
import json
import os
import random
import re
import statistics

import torch
from datasets import load_dataset
from transformers import AutoModelForCausalLM, AutoTokenizer

from peft import PeftModel

from desk import parse_calls

TOPICS = ["keeping a sourdough starter alive", "how tides work", "choosing a first bicycle", "why the sky is blue",
          "packing for a week of hiking", "how a refrigerator keeps food cold", "learning to touch-type",
          "what makes bread rise", "planting tomatoes on a balcony", "how vaccines train the immune system",
          "reading a train timetable", "why leaves change colour in autumn"]
TOOLS = [
    ("get_weather", "Get the weather forecast for a city on a date.", {"city": "string", "date": "string"}),
    ("convert_currency", "Convert an amount of money from one currency to another.",
     {"amount": "number", "from_currency": "string", "to_currency": "string"}),
    ("set_reminder", "Set a reminder with a text, a date (YYYY-MM-DD) and a time (HH:MM, 24-hour).",
     {"text": "string", "date": "string", "time": "string"}),
    ("search_flights", "Search flights between two cities on a date (YYYY-MM-DD).",
     {"origin": "string", "destination": "string", "date": "string"}),
    ("get_stock_price", "Get the latest price of a stock by its ticker symbol.", {"ticker": "string"}),
    ("translate_text", "Translate a text into a target language.", {"text": "string", "target_language": "string"}),
]
CITIES = ["Lisbon", "Osaka", "Nairobi", "Toronto", "Prague", "Lima", "Hanoi", "Oslo"]
CURRENCIES = ["USD", "EUR", "JPY", "GBP", "CAD", "CHF"]
TICKERS = ["AAPL", "MSFT", "NVDA", "TSLA", "AMZN", "NFLX"]
LANGUAGES = ["Spanish", "German", "Japanese", "Italian", "Portuguese", "Dutch"]
PHRASES = ["Where is the nearest pharmacy?", "The meeting starts at noon.", "I would like a table for two.",
           "Thank you for your help.", "The train is delayed by ten minutes.", "Please call me tomorrow."]
CHORES = ["call the dentist", "renew the passport", "water the plants", "pay the rent", "send the report", "book the car service"]
NO_TOOL = ["What is the capital of Australia?", "Explain in two sentences what a prime number is.", "Give me a synonym for 'quick'.",
           "How many days are there in a leap year?", "Write a haiku about rain.", "What does HTTP stand for?",
           "Which planet is closest to the sun?", "Spell the word 'necessary' backwards."]


def words(text):
    return re.findall(r"[A-Za-z0-9'-]+", text)


def bullets(text):
    return [ln for ln in text.splitlines() if re.match(r"\s*[-*•]\s+\S", ln)]


def numbered(text):
    return [ln for ln in text.splitlines() if re.match(r"\s*\d+[.)]\s+\S", ln)]


def as_json(text):
    try:
        return json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip()))
    except ValueError:
        return None


def form_items():
    """Requests whose reply must take a stated form; each carries the check for that form."""
    out = []
    for i, topic in enumerate(TOPICS):
        n = 3 + i % 3
        a, b = ["lantern", "copper", "window", "seven", "orbit", "velvet"][i % 6], ["river", "ladder", "pepper", "signal", "garden", "marble"][i % 6]
        out += [
            (f"Write about {topic} as exactly {n} bullet points, each starting with '- '. No other text.",
             lambda t, n=n: len(bullets(t)) == n and len([ln for ln in t.splitlines() if ln.strip()]) == n),
            (f"Reply with only a JSON object with exactly the keys \"topic\", \"summary\" and \"difficulty\" (an integer from 1 to 5), about {topic}.",
             lambda t: isinstance(as_json(t), dict) and set(as_json(t)) == {"topic", "summary", "difficulty"}
             and isinstance(as_json(t)["difficulty"], int) and 1 <= as_json(t)["difficulty"] <= 5),
            (f"In at most {20 + 5 * (i % 4)} words, explain {topic}.", lambda t, k=20 + 5 * (i % 4): 0 < len(words(t)) <= k),
            (f"Write two sentences about {topic} using only lowercase letters: no capital letter anywhere.",
             lambda t: len(words(t)) >= 5 and t == t.lower()),
            (f"Write a short paragraph about {topic} that includes both the word '{a}' and the word '{b}'.",
             lambda t, a=a, b=b: a in t.lower() and b in t.lower()),
            (f"Write three sentences about {topic}. The very last words of your reply must be exactly: That is all for now.",
             lambda t: t.strip().endswith("That is all for now.")),
            (f"Write one sentence about {topic}. The first word of your reply must be 'Curiously'.",
             lambda t: t.strip().startswith("Curiously")),
            (f"Give exactly {n} tips about {topic} as a numbered list (1., 2., ...). No other text.",
             lambda t, n=n: len(numbered(t)) == n and len([ln for ln in t.splitlines() if ln.strip()]) == n),
            (f"Write two sentences about {topic} without using any comma.", lambda t: len(words(t)) >= 5 and "," not in t),
            (f"Write a title for an article about {topic} in ALL CAPITAL LETTERS, and nothing else.",
             lambda t: len(words(t)) >= 2 and t == t.upper() and len(t.strip().splitlines()) == 1),
        ]
    return out


def tool_items(rng):
    """Single requests with one right tool call (name and arguments), and a few where no tool fits."""
    out = []
    for i in range(18):
        city, other = rng.sample(CITIES, 2)
        date = f"2027-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        cur = rng.sample(CURRENCIES, 2)
        amount = rng.choice([40, 125, 300, 999, 1500, 72])
        hh = f"{rng.randint(7, 21):02d}:{rng.choice(['00', '15', '30', '45'])}"
        chore, phrase, lang, tick = rng.choice(CHORES), rng.choice(PHRASES), rng.choice(LANGUAGES), rng.choice(TICKERS)
        out += [
            (f"What will the weather be in {city} on {date}?", ("get_weather", {"city": city, "date": date})),
            (f"How much is {amount} {cur[0]} in {cur[1]}?",
             ("convert_currency", {"amount": amount, "from_currency": cur[0], "to_currency": cur[1]})),
            (f"Remind me to {chore} on {date} at {hh}.", ("set_reminder", {"text": chore, "date": date, "time": hh})),
            (f"Find me flights from {city} to {other} on {date}.", ("search_flights", {"origin": city, "destination": other, "date": date})),
            (f"What is {tick} trading at right now?", ("get_stock_price", {"ticker": tick})),
            (f"Translate into {lang}: {phrase}", ("translate_text", {"text": phrase, "target_language": lang})),
        ]
    return out + [(q, None) for q in NO_TOOL]


def same(got, want):
    if isinstance(want, (int, float)):
        try:
            return float(got) == float(want)
        except (TypeError, ValueError):
            return False
    norm = lambda x: " ".join(str(x).lower().strip(" .\"'").split())
    return norm(got) == norm(want) or (len(norm(want)) > 12 and norm(want) in norm(got))


def tool_right(text, want):
    calls, _ = parse_calls(text)
    if want is None:
        return not calls
    return (len(calls) == 1 and calls[0][0] == want[0] and isinstance(calls[0][1], dict) and set(calls[0][1]) == set(want[1])
            and all(same(calls[0][1][k], v) for k, v in want[1].items()))


def last_number(text):
    tail = text.split("Answer:")[-1] if "Answer:" in text else text
    found = re.findall(r"-?\d[\d,]*(?:\.\d+)?", tail)
    return float(found[-1].replace(",", "")) if found else None


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--revision", default=None)
    ap.add_argument("--adapter", default=None, help="a LoRA adapter folder to load on top of the model")
    ap.add_argument("--math-items", type=int, default=200)
    ap.add_argument("--seeds", default="0")
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--mem-gb", type=float, default=0, help="optional cap on this process's GPU memory in GB; 0 = no cap")
    ap.add_argument("--max-new-tokens", type=int, default=640)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--top-p", type=float, default=0.8)
    ap.add_argument("--top-k", type=int, default=20)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    schemas = [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": t} for k, t in p.items()}, "required": list(p)}}} for n, d, p in TOOLS]
    gsm = load_dataset("openai/gsm8k", "main", split="test").select(range(a.math_items))
    items = [dict(part="math", prompt=r["question"] + "\nWork it out, then end with a line of the form 'Answer: <number>'.",
                  gold=float(r["answer"].split("####")[-1].strip().replace(",", "")), tools=None) for r in gsm]
    items += [dict(part="form", prompt=p, check=c, tools=None) for p, c in form_items()]
    items += [dict(part="tool", prompt=p, gold=g, tools=schemas) for p, g in tool_items(random.Random(11))]

    tok = AutoTokenizer.from_pretrained(a.model, revision=a.revision)
    tok.padding_side = "left"
    model = AutoModelForCausalLM.from_pretrained(a.model, revision=a.revision, dtype=torch.bfloat16)
    if a.adapter:
        model = PeftModel.from_pretrained(model, a.adapter).merge_and_unload()
    if a.mem_gb:  # optional: keep this run inside a declared share of a GPU it does not own
        torch.cuda.set_per_process_memory_fraction(min(1.0, a.mem_gb * 2 ** 30 / torch.cuda.get_device_properties(0).total_memory))
    model = model.cuda().eval()
    gen = dict(do_sample=True, temperature=a.temperature, top_p=a.top_p, top_k=a.top_k, max_new_tokens=a.max_new_tokens,
               pad_token_id=tok.pad_token_id or tok.eos_token_id)
    if a.temperature == 0:
        gen = dict(do_sample=False, max_new_tokens=a.max_new_tokens, pad_token_id=gen["pad_token_id"])
    end_id = tok.convert_tokens_to_ids("<|im_end|>")
    for it in items:
        it["text"] = tok.apply_chat_template([{"role": "user", "content": it["prompt"]}], tools=it["tools"],
                                             add_generation_prompt=True, tokenize=False)
    order = sorted(range(len(items)), key=lambda i: len(items[i]["text"]))

    rows = []
    for seed in [int(s) for s in a.seeds.split(",")]:
        torch.manual_seed(seed)
        for at in range(0, len(order), a.batch):
            if os.path.exists(os.path.join(a.out, "STOP")):  # a stop is honoured between batches, never mid-generation
                raise SystemExit("stop asked: leaving between batches")
            chunk = [items[i] for i in order[at:at + a.batch]]
            enc = tok([it["text"] for it in chunk], return_tensors="pt", padding=True).to("cuda")
            with torch.no_grad():
                out = model.generate(**enc, **gen, eos_token_id=end_id)
            for it, seq in zip(chunk, out):
                reply = tok.decode(seq[enc["input_ids"].shape[1]:], skip_special_tokens=False).split("<|im_end|>")[0].replace("<|endoftext|>", "")
                if it["part"] == "math":
                    got = last_number(reply)
                    ok = got is not None and abs(got - it["gold"]) < 1e-6
                elif it["part"] == "form":
                    ok = bool(it["check"](reply.strip()))
                else:
                    ok = tool_right(reply, it["gold"])
                rows.append(dict(seed=seed, part=it["part"], right=ok, prompt=it["prompt"], reply=reply,
                                 gold=it.get("gold") if it["part"] != "form" else None))
    with open(os.path.join(a.out, "replies.jsonl"), "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    pct = lambda xs: round(100 * statistics.mean(xs), 1)
    summary = {"model": a.model, "adapter": a.adapter, "seeds": a.seeds, "generation": gen,
               "items": {p: sum(it["part"] == p for it in items) for p in ("math", "form", "tool")},
               "right": {p: pct([r["right"] for r in rows if r["part"] == p]) for p in ("math", "form", "tool")},
               "right_by_seed": {p: [pct([r["right"] for r in rows if r["part"] == p and r["seed"] == int(s)]) for s in a.seeds.split(",")]
                                 for p in ("math", "form", "tool")}}
    with open(os.path.join(a.out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary))
