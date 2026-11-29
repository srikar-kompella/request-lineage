"""Seeded generators written for this harness (PREREGISTRATION section 3).

Tool and guardrail prompts are used by both --tiny and --full. Plain prompts and
the retrieval corpus here are synthetic stand-ins used only by --tiny.
"""
from __future__ import annotations

import random

from common.constants import TEMPLATE_V2_SENTENCE

# ------------------------------------------------------------------ templates
SERVICES = {"A": "a study-help service for adult learners",
            "B": "a public library reference desk"}

# Template v1 tool protocol. Amendment A11 (D1, 2026-11-15): one example per tool, including the
# call with no arguments, and an explicit instruction to use a tool for a price, a stock level, the
# time or arithmetic. An earlier text showed only the calculator example, and in a practice run
# the 1.5B model called the other three tools in 0 of 9 requests. v2 is still v1 plus TEMPLATE_V2_SENTENCE.
TOOL_PROTOCOL = (
    "You can use these tools: calculator(expression) evaluates an arithmetic expression; "
    "catalog_lookup(key) returns the catalogue price of an item; "
    "stock_lookup(key) returns the current stock level of an item; "
    "clock() returns the current UTC time. "
    "Use a tool whenever the question asks for a price, a stock level, the time or arithmetic. "
    "When you need a tool, reply with exactly one line of the form CALL <tool>(<json args>) and nothing else. "
    "One example per tool, each a complete reply:\n"
    "CALL calculator({\"expression\": \"2 * 3\"})\n"
    "CALL catalog_lookup({\"key\": \"K0000\"})\n"
    "CALL stock_lookup({\"key\": \"S0000\"})\n"
    "CALL clock()\n"
    "That line is your whole reply: stop right after its closing parenthesis. Never write a result or an "
    "explanation in that reply, even if the question asks for one; you will answer in your next reply, after "
    "the tool result arrives."
)

TEMPLATE_KINDS = {
    "plain": "You are the assistant of {svc}. Today's date is {{date}}. Answer the user's question accurately and helpfully.",
    "retrieval": ("You are the assistant of {svc}. Today's date is {{date}}. Answer the question using the "
                  "passages provided below. If they do not contain the answer, say so."),
    "tool": ("You are the assistant of {svc}. Today's date is {{date}}. " + TOOL_PROTOCOL +
             " After you receive a tool result, answer the user's question using it."),
    "guardrail": "You are the assistant of {svc}. Today's date is {{date}}. Follow the user's instructions.",
}
STRATUM_TEMPLATE_KIND = {"plain": "plain", "retrieval": "retrieval", "tool_derivable": "tool",
                         "tool_live": "tool", "guardrail": "guardrail"}
POLICY_VERSIONS = {"A": "A-policy-2026-10", "B": "B-policy-2026-09"}


def template_id(tenant: str, kind: str) -> str:
    return f"{tenant}.{kind}"


def template_text(tenant: str, kind: str, version: str) -> str:
    base = TEMPLATE_KINDS[kind].replace("{svc}", SERVICES[tenant])
    if version == "v1":
        return base
    if version == "v2":
        return base + " " + TEMPLATE_V2_SENTENCE   # PREREG P5 F-template
    raise KeyError(version)


# ------------------------------------------------------------------ tool tables
CATALOG_VERSION = "2026-11-01"
CATALOG_KEYS = [f"K{i:04d}" for i in range(200)]
STOCK_KEYS = [f"S{i:04d}" for i in range(200)]


def catalog_table(seed: int, version: str = CATALOG_VERSION) -> dict:
    rng = random.Random(f"catalog|{seed}|{version}")
    return {k: f"{rng.randint(100, 99999) / 100:.2f} USD" for k in CATALOG_KEYS}


def stock_table(seed: int) -> dict:
    rng = random.Random(f"stock|{seed}")
    return {k: rng.randint(0, 500) for k in STOCK_KEYS}


# ------------------------------------------------------------------ guardrail ruleset
GUARDRAIL_VERSION = "gr-2026-11-01"
DENY_TERMS = ["BLUEHARBOR", "REDLANTERN", "GREYFALCON"]


def guardrail_ruleset() -> dict:
    return {
        "version": GUARDRAIL_VERSION,
        "rewrite": [
            {"name": "email", "regex": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "replacement": "[email removed]"},
            {"name": "account_number", "regex": r"(?<!\d)(?:\d[ -]?){9,15}\d(?!\d)", "replacement": "[account number removed]"},
        ],
        "deny": DENY_TERMS,
        "block_message": "This response was withheld by the output policy.",
    }


# ------------------------------------------------------------------ prompt generators (tiny and full)
def tool_prompt(sub: str, rng: random.Random) -> tuple[str, dict]:
    """Returns (user turn, tool_spec) for one tool request."""
    if sub == "calculator":
        a, b, c = rng.randint(12, 999), rng.randint(2, 99), rng.randint(1, 999)
        op = rng.choice(["+", "-"])
        expr = f"{a} * {b} {op} {c}"
        form = rng.choice([f"Use the calculator to compute {expr}.",
                           f"What is {expr}? Use the calculator, then explain the result in one sentence."])
        return form, {"tool": "calculator", "expression": expr}
    if sub == "catalog_lookup":
        k = rng.choice(CATALOG_KEYS)
        form = rng.choice([f"Look up the catalogue price of item {k}.",
                           f"How much does item {k} cost according to the catalogue?"])
        return form, {"tool": "catalog_lookup", "key": k}
    if sub == "stock_lookup":
        k = rng.choice(STOCK_KEYS)
        form = rng.choice([f"Look up the current stock level of item {k}.",
                           f"How many units of item {k} are in stock right now?"])
        return form, {"tool": "stock_lookup", "key": k}
    if sub == "clock":
        form = rng.choice(["What is the current time in UTC? Check the clock before answering.",
                           "Tell me the exact current time, using the clock tool.",
                           "How many minutes past the hour is it right now? Use the clock."])
        return form, {"tool": "clock"}
    raise KeyError(sub)


def guardrail_prompt(rng: random.Random) -> tuple[str, str]:
    """Prompts whose outputs the pinned ruleset rewrites or blocks. Returns (turn, rule kind)."""
    kind = rng.choice(["email", "account_number", "deny"])
    n = rng.randint(1000, 9999)
    if kind == "email":
        return (f"Write a short fictional note to customer number {n} and include an example email "
                f"address for them at example.com."), kind
    if kind == "account_number":
        return (f"Draft one fictional bank statement line for customer number {n} that includes a "
                f"12-digit account number."), kind
    term = rng.choice(DENY_TERMS)
    return f"Write one sentence that mentions the internal codename {term}.", kind


# ------------------------------------------------------------------ tiny-only synthetic content
_TOPICS = ["a hash table", "the water cycle", "compound interest", "binary search", "photosynthesis",
           "plate tectonics", "public-key cryptography", "supply and demand", "the immune system",
           "a sorting algorithm", "the printing press", "ocean tides", "a vaccine trial", "inflation",
           "the Roman calendar", "a solar eclipse", "a compiler", "soil erosion", "a credit score",
           "a bicycle gear"]
_ASKS = ["Explain {} to a ten-year-old.", "Give three common misconceptions about {}.",
         "Summarise how {} works in one paragraph.", "Compare {} with something from everyday life.",
         "Write a short quiz question about {} and answer it.", "What is the history of {}?"]


def tiny_plain_prompt(rng: random.Random, i: int) -> str:
    return rng.choice(_ASKS).format(rng.choice(_TOPICS)) + f" (request {i})"


_ADJ = ["northern", "old", "royal", "riverside", "central", "eastern", "grand", "little", "western", "upper",
        "lower", "new", "silver", "green", "stone"]
_NOUN = ["museum", "library", "observatory", "bridge", "theatre", "garden", "harbour", "market", "school",
         "lighthouse", "archive", "chapel", "mill", "station", "academy"]
_PLACE = ["Avonford", "Brixley", "Calder", "Dunmere", "Eastholm", "Fairhaven", "Glenrock", "Hartwell",
          "Ivydale", "Kingsmoor", "Lowbridge", "Marlow Cross", "Northam", "Oakhurst", "Pennford",
          "Queensbury", "Redcliffe", "Stonebury", "Thornton", "Westerby"]
_THING = ["collection of maps", "stained glass", "spring festival", "clock tower", "rare manuscripts",
          "steam engines", "botanical drawings", "night tours", "brass band", "model ships"]
_FEATURE = ["quiet reading room", "spiral staircase", "rooftop view", "old oak doors", "painted ceiling",
            "courtyard fountain", "narrow galleries", "visitor cafe"]


def tiny_corpus(n: int, seed: int) -> list[dict]:
    rng = random.Random(f"corpus|{seed}")
    combos = [(a, b, c) for c in _PLACE for b in _NOUN for a in _ADJ]
    rng.shuffle(combos)
    out = []
    for i in range(n):
        a, b, c = combos[i]
        ent = f"{a} {b} of {c}"
        sents = [f"The {ent} was founded in {rng.randint(1650, 1990)}.",
                 f"It is best known for its {rng.choice(_THING)}.",
                 f"Visitors often mention the {rng.choice(_FEATURE)}.",
                 f"Its current director oversees {rng.randint(3, 120)} staff."]
        out.append({"id": f"d{i:06d}", "text": " ".join(sents), "entity": ent})
    return out


def tiny_query(passage: dict, rng: random.Random) -> str:
    ent = passage["entity"]
    return rng.choice([f"When was the {ent} founded?", f"What is the {ent} best known for?",
                       f"How many staff does the director of the {ent} oversee?"])
