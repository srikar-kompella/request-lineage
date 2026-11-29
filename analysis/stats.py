"""Small statistics used by analyse_lineage.py. Standard library only.

Definitions (reproduce.py implements the same definitions with its own code):
  wilson(k, n)   Wilson score interval at 95 percent, z = 1.959963984540054 (the 0.975
                 quantile of the standard normal). n = 0 gives (None, None).
  median(xs)     middle value; mean of the two middle values when len(xs) is even.
  p99(xs)        nearest rank: the ceil(0.99 * n)-th smallest value (1-based).
"""
from __future__ import annotations

import math

Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple[float | None, float | None]:
    if n <= 0:
        return None, None
    if k < 0 or k > n:
        raise ValueError(f"wilson: k={k} outside 0..n={n}")
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = (z / denom) * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    lo = 0.0 if k == 0 else max(0.0, centre - half)
    hi = 1.0 if k == n else min(1.0, centre + half)
    return lo, hi


def proportion(k: int, n: int) -> dict:
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "p": (k / n) if n else None, "lo": lo, "hi": hi}


def finite(xs) -> list[float]:
    """Floats from xs, skipping blanks and anything not finite. Sorting a list that holds
    NaN gives a silently wrong order, so every ordering operation goes through this."""
    out = []
    for x in xs:
        if x is None or x == "":
            continue
        v = float(x)
        if math.isfinite(v):
            out.append(v)
    return out


def mean(xs) -> float | None:
    v = finite(xs)
    return sum(v) / len(v) if v else None


def median(xs) -> float | None:
    v = sorted(finite(xs))
    n = len(v)
    if not n:
        return None
    m = n // 2
    return v[m] if n % 2 else (v[m - 1] + v[m]) / 2


def p99(xs) -> float | None:
    v = sorted(finite(xs))
    if not v:
        return None
    rank = (99 * len(v) + 99) // 100        # ceil(0.99 n) in integer arithmetic
    return v[rank - 1]


def fmt(x) -> str:
    """Cell text for a CSV: blank for None, integers as integers, floats to 6 decimals."""
    if x is None:
        return ""
    if isinstance(x, bool):
        return "1" if x else "0"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, float):
        if not math.isfinite(x):
            raise ValueError("non-finite value in a table")
        return f"{x:.6f}"
    return str(x)


def pct(p) -> str:
    """A proportion for report text, three decimals, or 'n/a'."""
    return "n/a" if p is None else f"{p:.3f}"


def ci_text(prop: dict) -> str:
    if prop["n"] == 0:
        return "n/a (n = 0)"
    return f"{prop['p']:.3f} (95% CI {prop['lo']:.3f} to {prop['hi']:.3f}, n = {prop['n']})"


def ci_short(prop: dict) -> str:
    """Compact form for tables in report text: p [lo, hi; n]."""
    if not prop["n"]:
        return "n/a [n=0]"
    return f"{prop['p']:.3f} [{prop['lo']:.3f}, {prop['hi']:.3f}; n={prop['n']}]"
