"""Output guardrail with a pinned, versioned ruleset (PREREGISTRATION section 3, guardrail stratum).

Decision order: block (any deny-list term, case-insensitive) beats rewrite (any
pattern rule matched; every matching rule is applied in ruleset order) beats allow.
"""
from __future__ import annotations

import re


def apply(ruleset: dict, text: str) -> tuple[str, str, list[str]]:
    """Returns (decision, delivered text, names of rules that fired)."""
    low = text.lower()
    hits = [t for t in ruleset["deny"] if t.lower() in low]
    if hits:
        return "block", ruleset["block_message"], [f"deny:{t}" for t in hits]
    fired, out = [], text
    for rule in ruleset["rewrite"]:
        new = re.sub(rule["regex"], rule["replacement"], out)
        if new != out:
            fired.append(rule["name"])
            out = new
    return ("rewrite" if fired else "allow"), out, fired
