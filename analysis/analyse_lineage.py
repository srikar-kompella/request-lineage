"""Pre-registered analysis of the lineage experiment: rules P0 to P6 and M-real, applied as
PREREGISTRATION.md section 4 writes them (amendments A1 to A8 included).

    python3 analysis/analyse_lineage.py --run-dir R [--out DIR] [--erase-user-dir R2] [--erase-tenant-dir R3]

Written before any model output exists. Every verdict function below quotes its rule; a
rule that fails produces the alternative statement the plan names, never a softened claim.

Inputs (scorer outputs and summary files only; never raw/, records/ or replay rows):
  R/scores/<arm>.csv, p0_<arm>.csv, bytes_<arm>.csv, stores_bytes.json, random_pairs_<arm>.csv
  R/ledger/main/<tier>/ingest_cost.json      hash-chain cost
  R/inject/p6_summary.json                   tamper evidence
  R/replay/<arm>/_<shard>.shares.jsonl       which figures share a replay (the share logs)
  R_erase_user/, R_erase_tenant/             erasure.json and scores/p3*.csv of the erased copies
                                             (or R/erase_user/, R/erase_tenant/ in a fetched run)
Outputs, in --out (default R/scores/analysis): verdicts.json, report.txt, one CSV per table.
Exit code 0 when every input a rule needs was present (whatever the verdicts), 2 when one is missing.
The random-pair files are a reported quantity no verdict depends on: a missing one is listed at the top of
the report and in verdicts.json (reported_inputs_missing) but does not change the exit code.

Conventions (README.md in this directory states them in full):
  proportions carry k, n, p and the Wilson 95 percent interval; OR-sem at a threshold counts
  a row as passing when its cosine is at least the threshold, and a row that was not
  generated (no cosine) as failing; PR and OR-exact rows with a blank value are left out of n.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

from analysis import stats as S  # noqa: E402
from common.arms import REPLAY_ORDER  # noqa: E402
from common.constants import (ALL_TIERS, CONTENT_ELEMENTS, LADDER, OR_SEM_COSINE, OR_SEM_COSINE_ALSO,  # noqa: E402
                              P0_C_DET_MIN, P0_C_REAL_MIN, P1_DECOMP_TOLERANCE, P1_FACTOR, P1_TOOL_MIN_CALLED,
                              P2_T0_MEAN_MAX_BYTES,
                              P6_MUTATIONS, STRATA, T1_C_DIFF_FLAG, TIER_ELEMENTS)

# ------------------------------------------------------------------ fixed vocabulary
STRATA_ORDER = list(STRATA)                        # plain, retrieval, tool_derivable, tool_live, guardrail
TOOL_STRATA = ["tool_derivable", "tool_live"]
SINGLE_CALL_STRATA = ["plain", "retrieval", "guardrail"]   # PREREG section 11, change 3
THRESHOLDS = sorted([OR_SEM_COSINE, *OR_SEM_COSINE_ALSO])  # 0.80, 0.90, 0.95
SEM = {t: f"or_sem{int(round(t * 100))}" for t in THRESHOLDS}
SEM_MAIN = SEM[OR_SEM_COSINE]
PROP_METRICS = ["pr", "or_exact", "or_delivered", "guardrail_match"] + [SEM[t] for t in THRESHOLDS] + ["capped"]
MEAN_METRICS = ["edit_sim", "cos", "regen_token_share", "decision_path_completeness"]
GAP_METRICS = ["pr", "or_exact"] + [SEM[t] for t in THRESHOLDS]
EXACT_METRICS = {"or_exact", "or_delivered"}        # suppressed for M-real when c_real < 0.90
P0_WITHIN = ["a1_a2", "a1_a3", "a2_a3"]
P0_ACROSS = ["a1_b1", "a1_c1", "b1_c1"]
P0_ARMS = ["p0_det", "p0_real"]
SMOKE_P0_ARMS = ["consistency_det", "consistency_real"]
BYTES_ARMS = ["main", "p4"]
RANDOM_PAIR_ARMS = ["main", "main_real"]
REAL_ARMS = {"main_real", "f_hardware_real", "r_conc_real", "seqref_real", "seqref_real_nopc"}
ERASURE_CONDITIONS = ["user", "tenant"]
ELEMENT_WORDS = {"user_turn": "the user's turn", "prompt_vars": "rendered template variables",
                 "passages": "retrieved passages", "tool_result": "tool results"}

P5_ARMS = [  # (arm, tier, baseline arm, baseline tier): gap to pins honoured, paired on request id
    ("f_model", "t0u", "main", "t0u"), ("f_corpus", "t0u", "main", "t0u"),
    ("f_corpus", "t0u@e05", "main", "t0u"), ("f_corpus", "t0u@e20", "main", "t0u"),
    ("f_template", "t0u", "main", "t0u"), ("f_all", "t0u", "main", "t0u"),
    ("f_hardware", "t0u", "main", "t0u"), ("f_hardware_real", "t0u", "main_real", "t0u")]
P5_ILLUSTRATIVE = {"f_corpus", "f_template", "f_all"}     # P5: author-chosen edits
P5B_ARMS = [  # against the greedy sequential baseline of the same model (A10 D2: seqref, seqref_real)
    ("r_conc", "t0u", "seqref", "t0u"), ("r_conc", "t1", "seqref", "t1"),
    ("r_conc_real", "t0u", "seqref_real", "t0u"), ("r_conc_real", "t1", "seqref_real", "t1"),
    ("r_seed", "t0u", "seqref", "t0u"), ("r_seed", "t1", "seqref", "t1"),
    # A11 (D6): prefix caching off, reported next to seqref_real. A12 (D1): its T1 figure is also the
    # cache-state control of the P5b attribution for M-real.
    ("seqref_real_nopc", "t0u", "seqref_real", "t0u"), ("seqref_real_nopc", "t1", "seqref_real", "t1")]
DIAGNOSTIC_ARMS = {"seqref_real_nopc"}
R_CONC_MODEL = {"r_conc": "det", "r_conc_real": "real"}      # A10 D2: judged against 0.9 x that model's own c
# A11 (D5): the one-at-a-time (default mode, layout a) reference of the same model, which decides the
# attribution branch, and the tier P5b is evaluated on (T1: the prompt is held, only the engine differs).
R_CONC_REFERENCE = {"r_conc": "seqref", "r_conc_real": "seqref_real"}
P5B_TIER = "t1"
# A12 (D1): batching is named only if every control of the same model reaches 0.9 x that model's c on T1:
# (i) the one-at-a-time reference (above); (ii) the order control, first-call outputs of that reference's
# capture against the R-conc one-at-a-time replay over requests whose first-call prompt digest is equal
# (scores/order_control_<arm>.csv); (iii) where the model has one, the reference repeated with prefix
# caching off. Otherwise nothing is attributed to batching and the scope sentence drops "one-at-a-time or".
R_CONC_CACHE_CONTROL = {"r_conc_real": "seqref_real_nopc"}
M_DET_RULES = ["P1", "P2", "P3", "P4", "P5 (M-det arms)", "P5b (M-det arms and the scope rule)", "P6"]
SCOPE_TEXT = "one-at-a-time or batch-invariant capture"     # A10 D2; A12 D1: only when batching is attributed
SCOPE_TEXT_BI = "batch-invariant capture"                   # A12 D1: every other triggered case

RULE_TEXT = {
    "P0": "If `c_det` < 0.99 the determinism setup is wrong: every M-det result of that run is void [...] "
          "If `c_real` < 0.90, M-real is reported on OR-sem only and the abstract says so.",
    "P1": "The claim \"identifiers and versions plus the user's turn reconstruct the output\" is made for a "
          "stratum only if its OR-exact on T0u is at least 0.9 x `c_det`.",
    "P1_ladder": "its minimal content is the first rung at which OR-exact reaches 0.9 x `c_det`. [Amendment A10, D3: "
                 "minimal content is not cumulative; it is the tested tier with the smallest mean stored bytes (record "
                 "plus encrypted content) whose OR-exact reaches 0.9 x c_det, and the headline is the union of the "
                 "minimal element sets.]",
    "P1_decomp": "For single-call strata, OR-exact should equal PR x `c_det` within 2 points. If it does not, "
                 "the paper does not present reconstruction as \"lineage times engine consistency\" and reports "
                 "measured OR only.",
    "P2": "\"The metadata tier is small enough to keep for the statutory period\" is written only if T0's mean "
          "is at most 4 KB per request. Otherwise the measured figure is stated without the sentence. [Amendment A10, "
          "D1: 4 KB is 4,096 bytes, and both sizes of the T0 record, the canonical-JSON stored row and the "
          "OTLP-protobuf form from the Go processor, must have a mean of at most 4,096.]",
    "P3": "Paired on request ids: PR and OR-exact of the surviving requests must be unchanged from their own "
          "pre-erasure values. [...] A failure is reported as a defect of the design.",
    "P4": "All figures reported for both partitions. No threshold.",
    "P5": "No threshold. The template and corpus edits are author-chosen and the arm is labelled illustrative "
          "of direction.",
    "P5b": "If R-conc's OR-exact is below 0.9 x `c_det`, the paper states that exact replay of production "
           "traffic needs the batching condition recorded or controlled, and the abstract's exact-match figure "
           "is scoped to sequential capture. [Amendment A10, D2: each model's R-conc is judged against 0.9 x that "
           "model's own c (c_det for M-det, c_real for M-real); the scope sentence reads \"one-at-a-time or "
           "batch-invariant capture\". Amendment A11, D5: evaluated on T1 rows; the failure is attributed to "
           "batching only if the one-at-a-time reference of the same model reaches 0.9 x c on T1; if the reference "
           "is itself below it, the report states that default mode did not reproduce across containers even one "
           "request at a time, that exact replay was obtained only in batch-invariant mode, and that the failure is "
           "not attributed to batching. Amendment A12, D1: batching is named only if every one-at-a-time control "
           "of the same model reaches 0.9 x c on T1: the reference, the order control (first-call outputs of the "
           "reference's capture against the R-conc one-at-a-time replay, equal prompts) and, for M-real, the "
           "reference with prefix caching off. Otherwise the report states that default-mode serving was not "
           "exactly reproducible across request order and cache state, attributes nothing to batching, and scopes "
           "the exact-match figure to batch-invariant capture. The control figures are reported in every case.]",
    "P6": "1,000 seeded in-place edits to stored records; detection rate by the commitments. Expected 100 %. "
          "Reported as a check.",
}


def exact(x) -> Fraction:
    """A constant as the decimal the plan writes (0.9 is 9/10, not the nearest binary float)."""
    return Fraction(str(x))


def ratio(p: dict) -> Fraction:
    return Fraction(p["k"], p["n"])


# ------------------------------------------------------------------ inputs
def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class Inputs:
    """Everything the analysis reads. A missing file is recorded, never silently skipped."""

    def __init__(self, run: Path, erase_dirs: dict[str, Path]):
        self.run, self.erase_dirs = run, erase_dirs
        self.missing: list[str] = []
        sc = run / "scores"
        self.scores = {a: self._csv(sc / f"{a}.csv") for a in REPLAY_ORDER}
        self.p0 = {a: self._csv(sc / f"p0_{a}.csv") for a in P0_ARMS}
        self.smoke_p0 = {a: read_csv(sc / f"p0_{a}.csv") for a in SMOKE_P0_ARMS if (sc / f"p0_{a}.csv").exists()}
        self.bytes = {a: self._csv(sc / f"bytes_{a}.csv") for a in BYTES_ARMS}
        # A12 (D1): the order control of P5b, one row per request (analysis.score.order_control)
        self.order = {a: self._csv(sc / f"order_control_{a}.csv") for a in R_CONC_REFERENCE}
        # A reported quantity, not a rule input: when missing it is listed, but no verdict depends on it.
        self.missing_reported: list[str] = []
        self.random = {}
        for a in RANDOM_PAIR_ARMS:
            f = sc / f"random_pairs_{a}.csv"
            self.random[a] = read_csv(f) if f.exists() else None
            if not f.exists():
                self.missing_reported.append(self._rel(f))
        self.stores_bytes = self._json(sc / "stores_bytes.json")
        # Go processor parity: reported beside P2; the OTLP sizes P2 needs are in bytes_main.csv
        f = sc / "go_parity_main.json"
        self.go_parity = read_json(f) if f.exists() else None
        if not f.exists():
            self.missing_reported.append(self._rel(f))
        self.p6 = self._json(run / "inject" / "p6_summary.json")
        self.chain = {}
        for t in ("t0", "t0u", "t1", "t2"):
            self.chain[t] = self._json(run / "ledger" / "main" / t / "ingest_cost.json")
        self.erasure, self.p3, self.p3gen = {}, {}, {}
        for cond in ERASURE_CONDITIONS:
            d = erase_dirs[cond]
            self.erasure[cond] = self._json(d / "erasure.json")
            self.p3[cond] = self._csv(d / "scores" / "p3.csv")
            self.p3gen[cond] = self._csv(d / "scores" / f"p3_{cond}.csv")
        self.shares = []
        for f in sorted((run / "replay").glob("*/_*.shares.jsonl")):
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.shares.append(json.loads(line))
        if not (run / "replay").exists():
            self.missing.append("replay/ (share logs)")
        meta = sc / "main.meta.json"
        self.embedder = read_json(meta).get("embedder", "") if meta.exists() else ""
        self.smoke = bool(self.smoke_p0)

    def _rel(self, p: Path) -> str:
        for base, label in [(self.run, "R")] + [(d, f"R_erase_{c}") for c, d in self.erase_dirs.items()]:
            try:
                return f"{label}/{p.relative_to(base).as_posix()}"
            except ValueError:
                continue
        return p.name

    def _csv(self, p: Path):
        if not p.exists():
            self.missing.append(self._rel(p))
            return None
        return read_csv(p)

    def _json(self, p: Path):
        if not p.exists():
            self.missing.append(self._rel(p))
            return None
        return read_json(p)


# ------------------------------------------------------------------ per-row metrics
def bern(rows: list[dict], col: str) -> dict:
    vals = [r[col] for r in rows if r[col] in ("0", "1")]
    return S.proportion(sum(1 for v in vals if v == "1"), len(vals))


def sem(rows: list[dict], threshold: float) -> dict:
    scored = [r for r in rows if r["or_exact"] in ("0", "1")]
    k = sum(1 for r in scored if r["cos"] != "" and float(r["cos"]) >= threshold)
    return S.proportion(k, len(scored))


def metric(rows: list[dict], m: str) -> dict:
    for t, name in SEM.items():
        if m == name:
            return sem(rows, t)
    return bern(rows, m)


def tier_key(t: str):
    return (ALL_TIERS.index(t), "") if t in ALL_TIERS else (len(ALL_TIERS), t)


def groups(rows: list[dict]) -> list[tuple[str, str, list[dict]]]:
    """(stratum, split, rows): all requests, each stratum, and for the tool strata the splits
    A8 (3) asks for: by tool_called_capture, by tool_kind (blank = none: no call at capture),
    and by the request's designed tool (column sub)."""
    unknown = sorted({r["stratum"] for r in rows} - set(STRATA_ORDER))
    if unknown:
        raise ValueError(f"unknown strata in score rows: {unknown}")
    out = [("all", "", rows)]
    for st in STRATA_ORDER:
        sr = [r for r in rows if r["stratum"] == st]
        if not sr:
            continue
        out.append((st, "", sr))
        if st in TOOL_STRATA:
            for v in ("1", "0"):
                g = [r for r in sr if r["tool_called_capture"] == v]
                if g:
                    out.append((st, f"called={v}", g))
            for k in sorted({r["tool_kind"] or "none" for r in sr}):
                out.append((st, f"tool_kind={k}", [r for r in sr if (r["tool_kind"] or "none") == k]))
            for s in sorted({r["sub"] for r in sr}):
                out.append((st, f"sub={s}", [r for r in sr if r["sub"] == s]))
    return out


def prop_cols(prefix: str, p: dict | None) -> dict:
    p = p or {"k": None, "n": None, "p": None, "lo": None, "hi": None}
    return {f"{prefix}_{x}": p[x] for x in ("k", "n", "p", "lo", "hi")}


PROP_SUFFIXES = ("k", "n", "p", "lo", "hi")


def summary_cols() -> list[str]:
    cols = []
    for m in PROP_METRICS:
        cols += [f"{m}_{x}" for x in PROP_SUFFIXES]
    for m in MEAN_METRICS:
        cols += [f"{m}_mean", f"{m}_n"]
    return cols


def summarise(rows: list[dict], suppress_exact: bool = False) -> dict:
    out = {}
    for m in PROP_METRICS:
        out.update(prop_cols(m, None if (suppress_exact and m in EXACT_METRICS) else metric(rows, m)))
    for m in MEAN_METRICS:
        vals = S.finite(r[m] for r in rows)
        out[f"{m}_mean"] = S.mean(vals)
        out[f"{m}_n"] = len(vals)
    return out


STRATA_COLS = ["arm", "tier", "stratum", "split", "n_rows", "suppressed"] + summary_cols()


def strata_table(arm: str, rows: list[dict], suppress_exact: bool = False) -> list[dict]:
    out = []
    by_tier = defaultdict(list)
    for r in rows:
        by_tier[r["tier"]].append(r)
    for tier in sorted(by_tier, key=tier_key):
        for st, split, g in groups(by_tier[tier]):
            row = {"arm": arm, "tier": tier, "stratum": st, "split": split, "n_rows": len(g),
                   "suppressed": "or_exact,or_delivered: c_real < 0.90 (P0)" if suppress_exact else ""}
            row.update(summarise(g, suppress_exact))
            out.append(row)
    return out


ATTR_COLS = ["arm", "tier", "stratum", "split", "kind", "value", "count", "of_n", "share"]


def attribution_table(arm: str, rows: list[dict]) -> list[dict]:
    """first_failing_element over PR failures; or_failure_attribution over OR failures with PR 1."""
    out = []
    by_tier = defaultdict(list)
    for r in rows:
        by_tier[r["tier"]].append(r)
    for tier in sorted(by_tier, key=tier_key):
        for st, split, g in groups(by_tier[tier]):
            for kind, sel in (("first_failing_element", lambda r: r["pr"] == "0"),
                              ("or_failure_attribution", lambda r: r["or_failure_attribution"] != "")):
                fails = [r for r in g if sel(r)]
                c = Counter(r[kind] or "(blank)" for r in fails)
                for v in sorted(c):
                    out.append({"arm": arm, "tier": tier, "stratum": st, "split": split, "kind": kind,
                                "value": v, "count": c[v], "of_n": len(fails), "share": c[v] / len(fails)})
    return out


GAP_COLS = (["arm", "tier", "baseline_arm", "baseline_tier", "stratum", "split", "n_rows", "n_paired", "suppressed"]
            + [f"{side}_{m}_{x}" for m in GAP_METRICS for side in ("arm", "base") for x in PROP_SUFFIXES]
            + [f"gap_{m}" for m in GAP_METRICS])


def gap_table(arm: str, tier: str, rows: list[dict], barm: str, btier: str, brows: list[dict],
              suppress_exact: bool) -> list[dict]:
    """Paired on request id: groups are formed on the arm's rows, then each row is paired with
    the baseline row of the same request. gap = arm proportion - baseline proportion."""
    base = {r["request_id"]: r for r in brows if r["tier"] == btier}
    arows = [r for r in rows if r["tier"] == tier]
    out = []
    for st, split, g in groups(arows):
        pg = [r for r in g if r["request_id"] in base]
        bg = [base[r["request_id"]] for r in pg]
        row = {"arm": arm, "tier": tier, "baseline_arm": barm, "baseline_tier": btier, "stratum": st,
               "split": split, "n_rows": len(g), "n_paired": len(pg),
               "suppressed": "or_exact: c_real < 0.90 (P0)" if suppress_exact else ""}
        for m in GAP_METRICS:
            if suppress_exact and m in EXACT_METRICS:
                a = b = None
            else:
                a, b = metric(pg, m), metric(bg, m)
            row.update(prop_cols(f"arm_{m}", a))
            row.update(prop_cols(f"base_{m}", b))
            row[f"gap_{m}"] = (a["p"] - b["p"]) if (a and b and a["p"] is not None and b["p"] is not None) else None
        out.append(row)
    return out


def cell(table: list[dict], **key) -> dict | None:
    for r in table:
        if all(r.get(k) == v for k, v in key.items()):
            return r
    return None


def pcell(row: dict | None, m: str) -> dict:
    if row is None:
        return {"k": None, "n": 0, "p": None, "lo": None, "hi": None}
    return {x: row[f"{m}_{x}"] for x in PROP_SUFFIXES}


def ci(row, m) -> str:
    p = pcell(row, m)
    if not p["n"]:
        return "n/a (n = 0)"
    return S.ci_text(p)


# ------------------------------------------------------------------ P0
P0_COLS = ["arm", "quantity", "k", "n", "p", "lo", "hi", "n_requests", "container_violations", "containers"]
# A10 (D5): c is reported per container pair with its own interval; the pooled c keeps the plan's
# definition (mean pairwise exact match across containers) and carries no pooled interval, because
# the three comparisons of one request are not independent.
P0_FIRST_CALL_NOTE = ("P0 measures the first model call of each request (A8 (6)); for two-call (tool) requests "
                      "exact-match claims are bounded by c per call, not by c for the whole request (A10 D5).")


def p0_groups(rows: list[dict]) -> list[tuple[str, str, str]]:
    """Container groups (A, B, C task ids) in sorted order; P0 runs one group per shard."""
    return sorted({(r["task_a"], r["task_b"], r["task_c"]) for r in rows})


def p0_summary(arm: str, rows: list[dict]) -> list[dict]:
    viol = sum(1 for r in rows if not (r["task_a"] and r["task_b"] and r["task_c"])
               or len({r["task_a"], r["task_b"], r["task_c"]}) != 3)
    out = []

    def pooled(rs, cols):
        vals = [r[c] for r in rs for c in cols if r[c] in ("0", "1")]
        return S.proportion(sum(1 for v in vals if v == "1"), len(vals))

    base = dict(n_requests=len(rows), container_violations=viol, containers="")
    for q in P0_WITHIN + P0_ACROSS:           # one comparison per request: each with its own interval
        out.append(dict(arm=arm, quantity=q, **pooled(rows, [q]), **base))
    out.append(dict(arm=arm, quantity="c_within", **pooled(rows, P0_WITHIN), **base))
    c = pooled(rows, P0_ACROSS)
    out.append(dict(arm=arm, quantity="c", **dict(c, lo=None, hi=None), **base))
    groups = p0_groups(rows)
    for gi, (ta, tb, tc) in enumerate(groups, 1):      # every actual pair of containers, own interval
        g = [r for r in rows if (r["task_a"], r["task_b"], r["task_c"]) == (ta, tb, tc)]
        for q, pair in (("a1_b1", (ta, tb)), ("a1_c1", (ta, tc)), ("b1_c1", (tb, tc))):
            out.append(dict(arm=arm, quantity=f"{q}@g{gi}", **pooled(g, [q]), n_requests=len(g),
                            container_violations=viol, containers="|".join(pair)))
    return out


def pooled_text(p: dict) -> str:
    if not p or not p["n"]:
        return "n/a (n = 0)"
    return f"{p['p']:.3f} (k = {p['k']} of n = {p['n']} pair comparisons; pooled, no interval: A10 D5)"


def verdict_p0(inp: Inputs) -> tuple[dict, list[dict], list[str]]:
    table = []
    for a in P0_ARMS:
        if inp.p0[a] is not None:
            table += p0_summary(a, inp.p0[a])
    for a, rows in inp.smoke_p0.items():
        table += p0_summary(a, rows)
    c = {a: cell(table, arm=a, quantity="c") for a in P0_ARMS}
    cw = {a: cell(table, arm=a, quantity="c_within") for a in P0_ARMS}
    det, real = c["p0_det"], c["p0_real"]
    v = {"rule": RULE_TEXT["P0"], "c_det": det["p"] if det else None, "c_real": real["p"] if real else None,
         "c_within_det": cw["p0_det"]["p"] if cw["p0_det"] else None,
         "c_within_real": cw["p0_real"]["p"] if cw["p0_real"] else None,
         "threshold_det": P0_C_DET_MIN, "threshold_real": P0_C_REAL_MIN}
    lines = []
    if det is None or det["n"] == 0:
        v["gate"] = "missing"
        v["m_det_void"] = True
        lines.append("P0 GATE NOT APPLIED: the M-det consistency data (scores/p0_p0_det.csv) is missing or empty. "
                     "No M-det result of this run is interpreted.")
    elif ratio(det) < exact(P0_C_DET_MIN):
        v["gate"] = "fail"
        v["m_det_void"] = True
        lines.append(f"P0 GATE FAILED: c_det = {pooled_text(det)} < {P0_C_DET_MIN}. Rule: '{RULE_TEXT['P0'].split(' [...] ')[0]}'. "
                     "Every M-det result of this run is void, the setup must be fixed and the run repeated whole. "
                     f"Void and not interpreted below: {', '.join(M_DET_RULES)}.")
    else:
        v["gate"] = "pass"
        v["m_det_void"] = False
        lines.append(f"P0 gate passed: c_det = {pooled_text(det)} >= {P0_C_DET_MIN} (mean pairwise exact match over the "
                     f"A1-B1, A1-C1 and B1-C1 pairs). The paper may interpret M-det results; every exact-match claim on "
                     f"M-det is bounded by c_det = {det['p']:.3f}.")
    if real is None or real["n"] == 0:
        v["m_real_or_sem_only"] = True
        v["m_real_status"] = "missing"
        lines.append("P0 for M-real is missing: c_real is unknown, so no exact-match figure on M-real is reported "
                     "(OR-sem only).")
    elif ratio(real) < exact(P0_C_REAL_MIN):
        v["m_real_or_sem_only"] = True
        v["m_real_status"] = "or_sem_only"
        lines.append(f"c_real = {pooled_text(real)} < {P0_C_REAL_MIN}: M-real is reported on OR-sem only and the "
                     "abstract must say so. OR-exact columns of every M-real table are suppressed.")
    else:
        v["m_real_or_sem_only"] = False
        v["m_real_status"] = "exact_reportable"
        lines.append(f"c_real = {pooled_text(real)} >= {P0_C_REAL_MIN}: M-real is reported on OR-exact and OR-sem; "
                     f"every exact-match claim on M-real is bounded by c_real = {real['p']:.3f}.")
    lines.append(P0_FIRST_CALL_NOTE)
    for a in P0_ARMS:
        if cw[a] is not None:
            lines.append(f"  {a}: c = {pooled_text(c[a])}; per container pair, each with its own interval: " + ", ".join(
                f"{q} {S.ci_short(cell(table, arm=a, quantity=q))}" for q in P0_ACROSS)
                + f"; within container A: c_within = {S.ci_text(cw[a])}, " + ", ".join(
                f"{q} {S.ci_short(cell(table, arm=a, quantity=q))}" for q in P0_WITHIN))
            grp = [r for r in table if r["arm"] == a and "@g" in r["quantity"]]
            if len({r["quantity"].split("@")[1] for r in grp}) > 1:
                lines.append(f"  {a} by container group: " + ", ".join(
                    f"{r['quantity']} {S.ci_short(r)}" for r in grp))
            viol = cell(table, arm=a, quantity="c")["container_violations"]
            if viol:
                lines.append(f"  WARNING {a}: {viol} requests whose A, B and C runs do not carry three distinct "
                             "container ids; c is then not a cross-container figure.")
    for a in inp.smoke_p0:
        lines.append(f"  {a} (smoke consistency check, not a result): c = {pooled_text(cell(table, arm=a, quantity='c'))}")
    v["sentences"] = {"gate": lines[0], "m_real": lines[1], "first_call": P0_FIRST_CALL_NOTE}
    v["container_violations"] = {a: cell(table, arm=a, quantity="c")["container_violations"]
                                 for a in P0_ARMS if c[a] is not None}
    return v, table, lines


# ------------------------------------------------------------------ P1
# After amendment A10 (D3) minimal content is not cumulative: a failing stratum's minimal content
# is the tested tier (LADDER: T0u, every T0u+E tier, T1) with the smallest mean stored bytes
# (record plus encrypted content, over that stratum's requests) whose OR-exact reaches 0.9 x c_det;
# ties go to the earlier tier in LADDER. The headline is the union of the minimal element sets,
# with the stored bytes of the tier holding exactly that union when such a tier was run.
# A11 (D2): a tool stratum is evaluated on its requests that called a tool at capture (evaluated_on
# "called=1"), the requests that called none are reported beside it (not_called_*), and the stratum is
# not evaluable when fewer than P1_TOOL_MIN_CALLED requests called a tool.
P1_RULE_COLS = ["stratum", "evaluated_on", "n_requests", "n_tool_called", "evaluable", "c_det", "threshold",
                "t0u_or_exact_k", "t0u_or_exact_n", "t0u_or_exact_p",
                "t0u_or_exact_lo", "t0u_or_exact_hi",
                "not_called_t0u_or_exact_k", "not_called_t0u_or_exact_n", "not_called_t0u_or_exact_p",
                "not_called_t0u_or_exact_lo", "not_called_t0u_or_exact_hi",
                "holds", "minimal_tier", "minimal_elements",
                "element_named", "minimal_stored_bytes_mean", "t0u_top_failing_element"]
P1_LADDER_COLS = ["stratum", "tier", "evaluated_on", "elements", "or_exact_k", "or_exact_n", "or_exact_p", "or_exact_lo", "or_exact_hi",
                  "threshold", "reaches", "stored_bytes_mean", "bytes_n"]
P1_DECOMP_COLS = ["stratum", "pr_p", "or_exact_p", "c_det", "pr_times_c_det", "diff", "tolerance", "within",
                  "single_call_rows", "rows"]
P1_HEAD_COLS = ["union_elements", "union_tier", "strata_with_minimal", "strata_without_minimal", "strata_not_evaluable",
                "union_stored_bytes_mean", "union_record_plus_plain_bytes_mean", "t2_bytes_mean",
                "union_over_t2", "n_requests"]
P1_T1T2_COLS = ["tier", "reported_output_reproduction", "label", "measured_or_exact_k", "measured_or_exact_n",
                "measured_or_exact_p", "diff", "flag_threshold", "flagged"]
ALL_CONTENT = "all content (T1)"


def tier_elements(tier: str | None) -> list[str] | str | None:
    return None if tier is None else TIER_ELEMENTS[tier]


def elements_text(elements) -> str:
    """'user_turn+tool_result', or 'all content (T1)'."""
    if elements is None:
        return ""
    return ALL_CONTENT if elements == "all" else "+".join(elements)


def element_named(tier: str | None) -> str:
    """What the minimal tier holds beyond the user's turn, i.e. what had to be held as content."""
    e = tier_elements(tier)
    if e is None or tier == "t0u":
        return ""
    if e == "all":
        return ALL_CONTENT
    return "+".join(x for x in e if x != "user_turn")


def named_words(named: str) -> str:
    if named == ALL_CONTENT:
        return "all content (T1)"
    return " and ".join(ELEMENT_WORDS.get(x, x) for x in named.split("+") if x)


def union_of(element_sets: list) -> list[str] | str | None:
    """Union of minimal element sets, in the order of CONTENT_ELEMENTS; 'all' if any set is T1's."""
    if not element_sets:
        return None
    if any(e == "all" for e in element_sets):
        return "all"
    have = {x for e in element_sets for x in e}
    return [x for x in CONTENT_ELEMENTS if x in have]


def tier_holding(elements) -> str | None:
    """The run tier whose content is exactly this element set (T1 for 'all'), or None."""
    if elements is None:
        return None
    for t in LADDER:
        e = TIER_ELEMENTS[t]
        if (e == "all" and elements == "all") or (e != "all" and elements != "all" and set(e) == set(elements)):
            return t
    return None


def stored_mean(brows: list[dict], tier: str, stratum: str | None = None,
                ids: set[str] | None = None) -> tuple[Fraction | None, int]:
    """Mean stored bytes of a tier; `ids` restricts it to those requests (A11 D2: the tool strata are
    judged on the requests that called a tool at capture, so their bytes are those requests' bytes)."""
    xs = [byte_value(r, "stored_bytes") for r in brows
          if r["tier"] == tier and (stratum is None or r["stratum"] == stratum)
          and (ids is None or r["request_id"] in ids)]
    return (Fraction(sum(xs), len(xs)) if xs else None), len(xs)


def p1_split(stratum: str) -> str:
    """The rows a stratum's P1 verdict is judged on: all of them, or (A11 D2) for a tool stratum the
    requests that called a tool at capture."""
    return "called=1" if stratum in TOOL_STRATA else ""


def tool_called_ids(rows: list[dict], stratum: str, called: str = "1") -> set[str]:
    return {r["request_id"] for r in rows if r["stratum"] == stratum and r["tool_called_capture"] == called}


def verdict_p1(inp: Inputs, c_det: float | None, c_frac: Fraction | None, void: bool) -> tuple[dict, dict]:
    """Threshold comparisons are exact (rational arithmetic on the counts), so a stratum that sits
    exactly on 0.9 x c_det is decided by the rule's 'at least', not by binary rounding. Byte
    comparisons between tiers are exact too (rational means of integer byte counts)."""
    rows = inp.scores["main"]
    brows = inp.bytes["main"] or []
    tables = {"p1_strata": strata_table("main", rows), "p1_attribution": attribution_table("main", rows)}
    st_tab = tables["p1_strata"]
    thr = P1_FACTOR * c_det if c_det is not None else None
    thr_frac = exact(P1_FACTOR) * c_frac if c_frac is not None else None
    rule_rows, ladder_rows, decomp_rows = [], [], []
    strata_v = {}
    for st in STRATA_ORDER:
        split = p1_split(st)
        ids = tool_called_ids(rows, st) if split else None
        n_called = len(ids) if split else None
        n_requests = len({r["request_id"] for r in rows if r["stratum"] == st})
        # A11 (D2): fewer than P1_TOOL_MIN_CALLED requests of a tool stratum called a tool: not evaluable
        evaluable = (not split) or n_called >= P1_TOOL_MIN_CALLED
        t0u = pcell(cell(st_tab, tier="t0u", stratum=st, split=split), "or_exact")
        not_called = pcell(cell(st_tab, tier="t0u", stratum=st, split="called=0"), "or_exact") if split else None
        holds = None if (not evaluable or thr_frac is None or not t0u["n"]) else ratio(t0u) >= thr_frac
        reaching, bytes_missing = [], []
        for tier in LADDER:
            p = pcell(cell(st_tab, tier=tier, stratum=st, split=split), "or_exact")
            reaches = None if (not evaluable or thr_frac is None or not p["n"]) else ratio(p) >= thr_frac
            bm, bn = stored_mean(brows, tier, st, ids)
            ladder_rows.append(dict(stratum=st, tier=tier, evaluated_on=split or "all",
                                    elements=elements_text(TIER_ELEMENTS[tier]),
                                    **{f"or_exact_{x}": p[x] for x in PROP_SUFFIXES}, threshold=thr,
                                    reaches=reaches, stored_bytes_mean=None if bm is None else float(bm), bytes_n=bn))
            if reaches and tier != "t0u":
                if bm is None:
                    bytes_missing.append(tier)
                else:
                    reaching.append((bm, LADDER.index(tier), tier))
        if holds is None:
            minimal = None
        elif holds:
            minimal = "t0u"
        elif bytes_missing:
            minimal = None            # the smallest tier cannot be decided without its byte figures
        else:
            minimal = min(reaching)[2] if reaching else None
        mbytes = stored_mean(brows, minimal, st, ids)[0] if minimal else None
        fails = [r for r in rows if r["tier"] == "t0u" and r["stratum"] == st and r["pr"] == "0"
                 and (ids is None or r["request_id"] in ids)]
        top = Counter(r["first_failing_element"] for r in fails).most_common()
        top_el = top[0][0] if top else ""
        rule_rows.append(dict(stratum=st, evaluated_on=split or "all", n_requests=n_requests,
                              n_tool_called="" if n_called is None else n_called, evaluable=evaluable,
                              c_det=c_det, threshold=thr,
                              **{f"t0u_or_exact_{x}": t0u[x] for x in PROP_SUFFIXES},
                              **{f"not_called_t0u_or_exact_{x}": ("" if not_called is None else not_called[x])
                                 for x in PROP_SUFFIXES},
                              holds=holds, minimal_tier=minimal or "", minimal_elements=elements_text(tier_elements(minimal)),
                              element_named=element_named(minimal),
                              minimal_stored_bytes_mean=None if mbytes is None else float(mbytes),
                              t0u_top_failing_element=top_el))
        strata_v[st] = {"t0u_or_exact": t0u, "holds": holds, "minimal_tier": minimal,
                        "minimal_elements": elements_text(tier_elements(minimal)), "element_named": element_named(minimal),
                        "bytes_missing": bytes_missing, "evaluated_on": split or "all", "evaluable": evaluable,
                        "n_requests": n_requests, "n_tool_called": n_called, "not_called_t0u_or_exact": not_called,
                        "ids": ids}
    # headline: the union of the minimal element sets over strata (D3); not-evaluable tool strata
    # (A11 D2) are excluded and named
    not_eval = [st for st in STRATA_ORDER if not strata_v[st]["evaluable"]]
    with_min = [st for st in STRATA_ORDER if strata_v[st]["minimal_tier"]]
    without = [st for st in STRATA_ORDER if not strata_v[st]["minimal_tier"] and strata_v[st]["evaluable"]]
    union = union_of([TIER_ELEMENTS[strata_v[st]["minimal_tier"]] for st in with_min])
    union_tier = tier_holding(union)
    head = {"union_elements": elements_text(union), "union_tier": union_tier or "",
            "strata_with_minimal": ";".join(with_min), "strata_without_minimal": ";".join(without),
            "strata_not_evaluable": ";".join(not_eval),
            "union_stored_bytes_mean": None, "union_record_plus_plain_bytes_mean": None, "t2_bytes_mean": None,
            "union_over_t2": None, "n_requests": None}
    if union_tier:
        u = [r for r in brows if r["tier"] == union_tier]
        t2 = [r for r in brows if r["tier"] == "t2"]
        if u and t2:
            head["union_stored_bytes_mean"] = S.mean(byte_value(r, "stored_bytes") for r in u)
            head["union_record_plus_plain_bytes_mean"] = S.mean(
                int(r["record_bytes"]) + int(r["content_plain_bytes"]) for r in u)
            head["t2_bytes_mean"] = S.mean(byte_value(r, "stored_bytes") for r in t2)
            head["union_over_t2"] = head["union_stored_bytes_mean"] / head["t2_bytes_mean"]
            head["n_requests"] = len(u)
    # decomposition check, single-call strata
    for st in SINGLE_CALL_STRATA:
        c = cell(st_tab, tier="t0u", stratum=st, split="")
        pr, orx = pcell(c, "pr"), pcell(c, "or_exact")
        srows = [r for r in rows if r["tier"] == "t0u" and r["stratum"] == st]
        prod = pr["p"] * c_det if (pr["p"] is not None and c_det is not None) else None
        diff = (orx["p"] - prod) if (prod is not None and orx["p"] is not None) else None
        within = None if diff is None else abs(ratio(orx) - ratio(pr) * c_frac) <= exact(P1_DECOMP_TOLERANCE)
        decomp_rows.append({"stratum": st, "pr_p": pr["p"], "or_exact_p": orx["p"], "c_det": c_det,
                            "pr_times_c_det": prod, "diff": diff, "tolerance": P1_DECOMP_TOLERANCE,
                            "within": within, "single_call_rows": sum(1 for r in srows if r["n_calls_capture"] == "1"),
                            "rows": len(srows)})
    decomp_ok = all(r["within"] for r in decomp_rows) if decomp_rows else False
    # D4 (A10): T1 and T2 output reproduction is reported as c from P0 and as measured by their own
    # replay; a difference above 2 points is flagged (exact arithmetic on the counts).
    t1t2 = []
    for t in ("t1", "t2"):
        p = pcell(cell(st_tab, tier=t, stratum="all", split=""), "or_exact")
        diff = (p["p"] - c_det) if (p["p"] is not None and c_det is not None) else None
        flagged = None if diff is None else abs(ratio(p) - c_frac) > exact(T1_C_DIFF_FLAG)
        t1t2.append({"tier": t, "reported_output_reproduction": c_det,
                     "label": "c from P0 (T1 and T2 rebuild the stored prompt)",
                     "measured_or_exact_k": p["k"], "measured_or_exact_n": p["n"], "measured_or_exact_p": p["p"],
                     "diff": diff, "flag_threshold": T1_C_DIFF_FLAG, "flagged": flagged})
    tables.update(p1_rule=rule_rows, p1_ladder=ladder_rows, p1_decomposition=decomp_rows, p1_headline=[head],
                  p1_t1t2=t1t2)

    # sentences
    sent = {}
    for st in STRATA_ORDER:
        sv = strata_v[st]
        t0u = sv["t0u_or_exact"]
        on = ""
        if sv["evaluated_on"] != "all":
            on = (f" Judged on the {sv['n_tool_called']} of {sv['n_requests']} requests that called a tool at capture "
                  f"(A11 D2).")
        if void:
            sent[st] = f"P1 [{st}]: void under P0; no claim."
        elif not sv["evaluable"]:
            sent[st] = (f"P1 [{st}]: not evaluable: only {sv['n_tool_called']} of {sv['n_requests']} requests called a "
                        f"tool at capture, fewer than {P1_TOOL_MIN_CALLED} (A11 D2). No claim either way; the stratum "
                        f"is excluded from the minimal-content union.")
        elif sv["holds"] is None:
            sent[st] = f"P1 [{st}]: not evaluable (no T0u OR-exact rows); no claim."
        elif sv["holds"]:
            sent[st] = (f"P1 [{st}]: the claim holds. OR-exact on T0u = {S.ci_text(t0u)} >= 0.9 x c_det = {thr:.3f}."
                        f"{on} The paper may state that identifiers and versions plus the user's turn reconstruct the "
                        f"output for {st} requests" + (" that called a tool." if on else "."))
        else:
            m = sv["minimal_tier"]
            base = (f"P1 [{st}]: the claim fails. OR-exact on T0u = {S.ci_text(t0u)} < 0.9 x c_det = {thr:.3f}.{on} "
                    f"The paper may not state that identifiers and versions plus the user's turn reconstruct the "
                    f"output for {st} requests. ")
            if m:
                mp = pcell(cell(st_tab, tier=m, stratum=st, split=p1_split(st)), "or_exact")
                mb = stored_mean(brows, m, st, sv["ids"])[0]
                base += (f"It must name {named_words(element_named(m))} as the element that had to be held as "
                         f"content: the minimal content is tier {m} ({sv['minimal_elements']}), the tested tier with "
                         f"the smallest mean stored bytes ({float(mb):.0f} per request in this stratum) whose OR-exact "
                         f"reaches the threshold ({S.ci_text(mp)}).")
            elif sv["bytes_missing"]:
                base += ("Tiers reach the threshold (" + ", ".join(sv["bytes_missing"]) + ") but their byte figures "
                         "are missing, so the minimal content cannot be decided.")
            else:
                base += ("No tested tier, T1 included, reaches the threshold: the stratum has no minimal content set "
                         "and the paper must say so.")
            sent[st] = base
        if not void and sv["evaluated_on"] != "all":
            nc = sv["not_called_t0u_or_exact"]
            n_nc = sv["n_requests"] - sv["n_tool_called"]
            sent[f"{st} (no tool call)"] = (
                f"P1 [{st}, no tool call at capture]: {n_nc} requests; OR-exact on T0u = "
                + (S.ci_text(nc) if nc and nc["n"] else "n/a") + ". Reported on its own line; not part of the "
                "stratum's verdict (A11 D2).")
    if void:
        sent["headline"] = "P1 headline: void under P0."
        sent["decomposition"] = "P1 decomposition check: void under P0."
        sent["t1_reproduction"] = "P1 T1 and T2 output reproduction: void under P0."
    else:
        if union is None:
            h = "P1 headline: no stratum has a minimal content set; there is no union to state."
        elif union_tier and head["union_stored_bytes_mean"] is not None:
            h = (f"P1 headline: the union of the minimal sets is {elements_text(union)} (held exactly by tier "
                 f"{union_tier}), {head['union_stored_bytes_mean']:.0f} bytes per request stored (record plus "
                 f"encrypted content) against {head['t2_bytes_mean']:.0f} for T2 (ratio {head['union_over_t2']:.3f}, "
                 f"n = {head['n_requests']}).")
        elif union_tier:
            h = (f"P1 headline: the union of the minimal sets is {elements_text(union)} (tier {union_tier}); its byte "
                 "figures are missing.")
        else:
            h = (f"P1 headline: the union of the minimal sets is {elements_text(union)}; no tier holding exactly that "
                 "union was run, so it is reported without a stored-bytes figure.")
        if without:
            h += (f" Strata without a minimal set ({', '.join(without)}) are outside the union, so the headline "
                  "covers only the other strata and the paper must say so.")
        if not_eval:
            h += (f" Not evaluable, because fewer than {P1_TOOL_MIN_CALLED} of their requests called a tool at capture "
                  f"(A11 D2): {', '.join(not_eval)}. The union excludes them, makes no claim about them, and the paper "
                  "must say so.")
        sent["headline"] = h
        if decomp_ok:
            sent["decomposition"] = ("P1 decomposition check passed on every single-call stratum (|OR-exact - PR x "
                                     "c_det| <= 0.02): the paper may present reconstruction as lineage times engine "
                                     "consistency for single-call strata. " + "; ".join(
                                         f"{r['stratum']} diff {r['diff']:+.3f}" for r in decomp_rows))
        else:
            sent["decomposition"] = ("P1 decomposition check failed or was not evaluable on at least one single-call "
                                     "stratum: the paper does not present reconstruction as \"lineage times engine "
                                     "consistency\" and reports measured OR only. " + "; ".join(
                                         f"{r['stratum']} diff " + ("n/a" if r["diff"] is None else f"{r['diff']:+.3f}")
                                         for r in decomp_rows))
        bits = []
        for r in t1t2:
            if r["flagged"] is None:
                bits.append(f"{r['tier'].upper()}: measured OR-exact n/a, c from P0 "
                            + ("n/a" if c_det is None else f"{c_det:.3f}"))
            else:
                bits.append(f"{r['tier'].upper()}: c from P0 = {c_det:.3f}, measured OR-exact of the {r['tier']} replay "
                            f"= {r['measured_or_exact_p']:.3f} (n = {r['measured_or_exact_n']}), difference "
                            f"{r['diff']:+.3f}" + (" FLAGGED: above 2 points" if r["flagged"] else ""))
        sent["t1_reproduction"] = ("P1 T1 and T2 output reproduction, reported both ways (A10 D4): " + "; ".join(bits)
                                   + ".")
    v = {"rule": RULE_TEXT["P1"], "status": "void" if void else "evaluated", "c_det": c_det, "threshold": thr,
         "strata": {st: {k: x for k, x in sv.items() if k != "ids"} for st, sv in strata_v.items()},
         "headline": head, "decomposition_presented": (not void) and decomp_ok,
         "decomposition": decomp_rows, "sentences": sent}
    return v, tables


# ------------------------------------------------------------------ P2
P2_BYTES_COLS = ["arm", "tier", "quantity", "n", "mean", "median", "p99", "per_million_mean"]
P2_CHAIN_COLS = ["tier", "n_appends", "seconds", "ms_per_append", "commitment_bytes", "merkle_every",
                 "commitments_per_million", "commitment_bytes_per_million"]
P2_STORES_COLS = ["store", "bytes"]
BYTE_QUANTITIES = ["record_bytes", "otlp_proto_bytes", "content_blob_bytes", "content_plain_bytes", "stored_bytes"]
OTLP_NOTE = ("the OTLP-protobuf size is the record as the Go processor emits it (an ExportTraceServiceRequest), which "
             "includes trace and span ids, the instrumentation scope and service.name (A10 D7)")


def byte_value(r: dict, q: str) -> int | None:
    if q == "stored_bytes":
        return int(r["record_bytes"]) + int(r["content_blob_bytes"])
    return None if r.get(q, "") == "" else int(r[q])


def bytes_rows(arm: str, rows: list[dict]) -> list[dict]:
    out = []
    by_tier = defaultdict(list)
    for r in rows:
        by_tier[r["tier"]].append(r)
    for t in sorted(by_tier, key=tier_key):
        for q in BYTE_QUANTITIES:
            xs = [x for x in (byte_value(r, q) for r in by_tier[t]) if x is not None]
            m = S.mean(xs)
            out.append({"arm": arm, "tier": t, "quantity": q, "n": len(xs), "mean": m, "median": S.median(xs),
                        "p99": S.p99(xs), "per_million_mean": m * 1e6 if m is not None else None})
    return out


def verdict_p2(inp: Inputs, void: bool) -> tuple[dict, dict]:
    btab = bytes_rows("main", inp.bytes["main"] or [])
    chain = []
    for t, c in inp.chain.items():
        if c is None:
            continue
        secs = c["t_end"] - c["t_start"]
        chain.append({"tier": t, "n_appends": c["n_appends"], "seconds": secs,
                      "ms_per_append": secs * 1000.0 / c["n_appends"] if c["n_appends"] else None,
                      "commitment_bytes": c["commitment_bytes"], "merkle_every": c["merkle_every"],
                      "commitments_per_million": 1e6 / c["merkle_every"],
                      "commitment_bytes_per_million": 1e6 / c["merkle_every"] * c["commitment_bytes"]})
    stores = [{"store": k, "bytes": v} for k, v in sorted((inp.stores_bytes or {}).items())]
    t0 = cell(btab, tier="t0", quantity="record_bytes")
    t0o = cell(btab, tier="t0", quantity="otlp_proto_bytes")
    t0c = cell(btab, tier="t0", quantity="content_blob_bytes")
    mean_t0 = t0["mean"] if t0 else None
    mean_otlp = t0o["mean"] if t0o else None
    rows0 = [r for r in (inp.bytes["main"] or []) if r["tier"] == "t0"]
    js = [int(r["record_bytes"]) for r in rows0]
    ot = [int(r["otlp_proto_bytes"]) for r in rows0 if r.get("otlp_proto_bytes", "") != ""]
    otlp_complete = bool(rows0) and len(ot) == len(rows0)
    json_ok = None if not js else Fraction(sum(js), len(js)) <= P2_T0_MEAN_MAX_BYTES
    otlp_ok = Fraction(sum(ot), len(ot)) <= P2_T0_MEAN_MAX_BYTES if otlp_complete else None
    # D1: the sentence needs both means at most 4,096; a size above it decides alone, a missing size blocks it
    if json_ok is None:
        holds = None
    elif json_ok is False or otlp_ok is False:
        holds = False
    elif otlp_ok is None:
        holds = None
    else:
        holds = True
    gp = inp.go_parity or {}
    v = {"rule": RULE_TEXT["P2"], "status": "void" if void else "evaluated", "t0_mean_bytes": mean_t0,
         "t0_otlp_mean_bytes": mean_otlp, "t0_otlp_n": len(ot), "t0_n": len(rows0),
         "threshold_bytes": P2_T0_MEAN_MAX_BYTES, "holds": holds, "json_holds": json_ok, "otlp_holds": otlp_ok,
         "t0_content_bytes_mean": t0c["mean"] if t0c else None, "go_parity_status": gp.get("status", "missing")}
    sizes = (f"canonical JSON mean {mean_t0:.1f} bytes (median {t0['median']:.0f}, p99 {t0['p99']:.0f}, n = {t0['n']})"
             if mean_t0 is not None else "canonical JSON n/a")
    sizes += (f"; OTLP protobuf mean {mean_otlp:.1f} bytes (median {t0o['median']:.0f}, p99 {t0o['p99']:.0f}, "
              f"n = {t0o['n']})" if mean_otlp is not None else "; OTLP protobuf n/a")
    if void:
        s = "P2: void under P0; no sentence."
    elif holds is None and json_ok is None:
        s = "P2: not evaluable (no T0 byte rows); the sentence is not written."
    elif holds is None:
        s = (f"P2: T0 per request: {sizes}. The OTLP-protobuf size is missing for {len(rows0) - len(ot)} of "
             f"{len(rows0)} T0 records (Go processor not run, or its record differs from the reference: parity "
             f"status {gp.get('status', 'missing')}). D1 requires both sizes, so the sentence is not written.")
    elif holds:
        s = (f"P2: T0 per request: {sizes}; both means at most {P2_T0_MEAN_MAX_BYTES} bytes (4 KB): the paper may "
             "write \"The metadata tier is small enough to keep for the statutory period.\"")
    else:
        over = [n for n, ok in (("canonical JSON", json_ok), ("OTLP protobuf", otlp_ok)) if ok is False]
        s = (f"P2: T0 per request: {sizes}; the {' and the '.join(over)} mean is above {P2_T0_MEAN_MAX_BYTES} bytes "
             "(4 KB): the paper states the measured figures without the sentence \"The metadata tier is small "
             "enough to keep for the statutory period.\"")
    if not void and mean_t0 is not None:
        s += f" Note: {OTLP_NOTE}."
    if not void and any(m is not None and 4000 < m <= P2_T0_MEAN_MAX_BYTES for m in (mean_t0, mean_otlp)):
        s += " Note: a mean lies between 4,000 and 4,096 bytes, so the verdict depends on reading 4 KB as 4,096 bytes."
    if t0c and t0c["mean"]:
        s += " DEFECT: T0 records reference content, which the tier definition forbids."
    v["sentence"] = s
    return v, {"p2_bytes": btab, "p2_chain": chain, "p2_stores": stores}


# ------------------------------------------------------------------ P3
P3_PAIRED_COLS = ["condition", "arm", "tier", "metric", "n_survivors", "n_unchanged", "n_changed", "n_unpaired"]
P3_GEN_COLS = ["condition", "metric", "k", "n", "p", "lo", "hi"]
P3_ERASED_COLS = ["condition", "tier", "n_rows", "pr_k", "pr_n", "pr_p", "pr_lo", "pr_hi",
                  "decision_path_completeness_mean"]
P3_TIER_COLS = ["condition", "tier", "records_touched", "records_redacted", "records_removed", "record_bytes_removed",
                "content_refs", "content_bytes_removed", "content_bytes_kept_shared",
                "record_content_bytes_readable_after"]
# `seconds` is erasure.json t_end - t_start, from the scan for references survivors
# still hold to the last ledger tombstone, excluding building the erased copy and the verification after;
# each step's own seconds are reported beside it (blank when erasure.json has no phases).
ERASURE_PHASES = ["scan_surviving_refs", "records_and_content", "other_arms_blobs", "key_destruction",
                  "workload_redaction", "ledger_tombstones"]
P3_COND_COLS = ["condition", "n_requests", "n_requests_in_arm", "seconds"] + [f"seconds_{x}" for x in ERASURE_PHASES] + [
                "n_ledgers", "ledgers_verify_ok",
                "key_destroyed", "readability_sampled", "readability_ok", "metadata_records_removed",
                "unique_blob_bytes_deleted", "other_arms_blobs_removed", "other_arms_content_bytes_removed",
                "erased_in_generation_arm"]
P3_TEXT_COLS = ["tier", "record_free_text_bytes", "record_ident_num_bytes", "content_free_text_bytes",
                "content_ident_num_bytes", "free_text_share"]


def verdict_p3(inp: Inputs, void: bool) -> tuple[dict, dict]:
    pre = {(r["request_id"], r["tier"]): r for r in (inp.scores["main"] or [])}
    paired, gen, erased_tab, tiers_tab, cond_tab = [], [], [], [], []
    per = {}
    for cond in ERASURE_CONDITIONS:
        er, p3, g = inp.erasure[cond], inp.p3[cond], inp.p3gen[cond]
        if er is None or p3 is None or g is None:
            per[cond] = {"status": "missing"}
            continue
        erased = set(er["request_ids"])
        ok = True
        for arm, rows, metrics in (("p3", p3, ["pr", "or_exact"]), (f"p3_{cond}", g, ["pr", "or_exact"])):
            surv = [r for r in rows if r["request_id"] not in erased]
            for tier in sorted({r["tier"] for r in surv}, key=tier_key):
                ts = [r for r in surv if r["tier"] == tier]
                for m in metrics:
                    unp = [r for r in ts if (r["request_id"], tier) not in pre]
                    ch = [r for r in ts if (r["request_id"], tier) in pre and r[m] != pre[(r["request_id"], tier)][m]]
                    paired.append({"condition": cond, "arm": arm, "tier": tier, "metric": m, "n_survivors": len(ts),
                                   "n_unchanged": len(ts) - len(ch) - len(unp), "n_changed": len(ch),
                                   "n_unpaired": len(unp)})
                    if ch or unp:
                        ok = False
        gsurv = [r for r in g if r["request_id"] not in erased]
        for m in ("paired_pr_equal", "paired_or_equal"):
            gen.append(dict(condition=cond, metric=m, **bern(gsurv, m)))
        erased_in_gen = sum(1 for r in g if r["request_id"] in erased)
        if not gsurv or erased_in_gen:
            ok = False
        er_rows = [r for r in p3 if r["request_id"] in erased]
        for tier in sorted({r["tier"] for r in er_rows}, key=tier_key):
            ts = [r for r in er_rows if r["tier"] == tier]
            erased_tab.append(dict(condition=cond, tier=tier, n_rows=len(ts), **prop_cols("pr", bern(ts, "pr")),
                                   decision_path_completeness_mean=S.mean(r["decision_path_completeness"] for r in ts)))
        for tier, d in er["per_tier"].items():
            tiers_tab.append({"condition": cond, "tier": tier, **{k: d.get(k) for k in P3_TIER_COLS[2:]}})
        led = er["ledgers"]
        ra = er.get("readability_after") or {}
        statuses = ra.get("statuses") or {}
        ph = er.get("phases") or {}
        cond_tab.append({"condition": cond, "n_requests": er["n_requests"], "n_requests_in_arm": er["n_requests_in_arm"],
                         "seconds": er["t_end"] - er["t_start"],
                         **{f"seconds_{x}": (ph[x]["t_end"] - ph[x]["t_start"]) if x in ph else None
                            for x in ERASURE_PHASES},
                         "n_ledgers": len(led),
                         "ledgers_verify_ok": sum(1 for x in led.values() if x.get("verify_ok")),
                         "key_destroyed": bool(er["key_destroyed"]), "readability_sampled": ra.get("sampled"),
                         "readability_ok": statuses.get("ok", 0) if ra else None,
                         "metadata_records_removed": sum(d.get("records_removed", 0) for d in er["per_tier"].values()),
                         "unique_blob_bytes_deleted": er.get("unique_blob_bytes_deleted"),
                         "other_arms_blobs_removed": er["other_arms"]["blobs_removed"],
                         "other_arms_content_bytes_removed": er["other_arms"]["content_bytes_removed"],
                         "erased_in_generation_arm": erased_in_gen})
        per[cond] = {"status": "pass" if ok else "fail", "n_erased": len(erased), "n_generation_survivors": len(gsurv)}
    text = []
    for t in sorted({r["tier"] for r in (inp.bytes["main"] or [])}, key=tier_key):
        ts = [r for r in inp.bytes["main"] if r["tier"] == t]
        a = {k: sum(int(r[k]) for r in ts) for k in P3_TEXT_COLS[1:5]}
        tot = sum(a.values())
        text.append({"tier": t, **a, "free_text_share": (a["record_free_text_bytes"] + a["content_free_text_bytes"]) / tot
                     if tot else None})
    statuses = [per[c]["status"] for c in ERASURE_CONDITIONS]
    overall = "missing" if "missing" in statuses else ("pass" if all(s == "pass" for s in statuses) else "fail")
    v = {"rule": RULE_TEXT["P3"], "status": "void" if void else overall, "conditions": per}
    if void:
        v["sentence"] = "P3: void under P0; no claim."
    elif overall == "missing":
        v["sentence"] = "P3: not evaluable: erasure outputs are missing; no claim."
    else:
        bits = []
        for cond in ERASURE_CONDITIONS:
            ch = sum(r["n_changed"] + r["n_unpaired"] for r in paired if r["condition"] == cond)
            ns = sum(r["n_survivors"] for r in paired if r["condition"] == cond and r["arm"] == "p3" and r["metric"] == "pr")
            ng = per[cond]["n_generation_survivors"]
            bits.append(f"{cond}: {ns} survivor rows checked on PR, {ng} survivors replayed with generation, "
                        f"{ch} changed or unpaired")
        if overall == "pass":
            s = ("P3: the check passed as designed. PR and OR-exact of every surviving request are unchanged from "
                 "their own pre-erasure values (" + "; ".join(bits) + "). The paper may state that erasure leaves "
                 "the surviving requests' reconstruction unchanged.")
        else:
            s = ("P3: the check FAILED (" + "; ".join(bits) + "). The paper must report this as a defect of the "
                 "design, not as a result about erasure.")
        er_t0u = [r for r in erased_tab if r["tier"] == "t0u"]
        if er_t0u:
            s += (" The erased requests lose text replay under T0u (" + "; ".join(
                f"{r['condition']}: PR {S.pct(r['pr_p'])} on {r['n_rows']} erased requests" for r in er_t0u) +
                  "): this is by construction and is stated as the cost of erasure.")
        t2 = [r for r in tiers_tab if r["tier"] == "t2" and r["record_content_bytes_readable_after"]]
        if t2:
            s += (" Content left in clear inside T2 records after erasure: " + "; ".join(
                f"{r['condition']} {r['record_content_bytes_readable_after']} bytes" for r in t2) +
                  ". T2 is not erased by key destruction; the paper states this as a result.")
        v["sentence"] = s
    return v, {"p3_paired": paired, "p3_generation": gen, "p3_erased": erased_tab, "p3_tiers": tiers_tab,
               "p3_conditions": cond_tab, "p3_text_share": text}


# ------------------------------------------------------------------ P4
P4_BYTES_COLS = P2_BYTES_COLS


def verdict_p4(inp: Inputs, void: bool) -> tuple[dict, dict]:
    rows = inp.scores["p4"] or []
    tab = strata_table("p4", rows)
    btab = bytes_rows("p4", inp.bytes["p4"] or [])
    v = {"rule": RULE_TEXT["P4"], "status": "void" if void else "evaluated"}
    if void:
        v["sentence"] = "P4: void under P0; no figure."
    else:
        parts = []
        for part in ("gkeep", "gdigest"):
            sides = []
            for side, label in (("prov", "provider alone"), ("dep", "deployer alone"), ("joint", "joined")):
                c = cell(tab, tier=f"{side}_{part}", stratum="all", split="")
                sides.append(f"{label} PR {S.ci_short(pcell(c, 'pr'))}, OR-exact {S.ci_short(pcell(c, 'or_exact'))}, "
                             f"OR-sem {S.ci_short(pcell(c, SEM_MAIN))}")
            parts.append(f"G-{part[1:]}: " + "; ".join(sides))
        h = cell(btab, tier="handoff", quantity="record_bytes")
        hb = f"{h['mean']:.0f}" if h else "n/a"
        side_bytes = []
        for t in ("prov_gkeep", "prov_gdigest", "dep_gkeep", "dep_gdigest"):
            c = cell(btab, tier=t, quantity="content_blob_bytes")
            side_bytes.append(f"{t} {c['mean']:.0f}" if c else f"{t} n/a")
        v["sentence"] = ("P4 (no threshold; all figures reported for both partitions): " + ". ".join(parts) +
                         f". Handoff record {hb} bytes per request; content bytes per request held by each side: "
                         + ", ".join(side_bytes) + ". Deployer-alone replay uses the floating replacement model.")
    return v, {"p4_strata": tab, "p4_bytes": btab, "p4_attribution": attribution_table("p4", rows)}


# ------------------------------------------------------------------ P5, P5b
def verdict_p5(inp: Inputs, void: bool, real_or_sem_only: bool) -> tuple[dict, dict]:
    gaps = []
    for arm, tier, barm, btier in P5_ARMS:
        if inp.scores[arm] is None or inp.scores[barm] is None:
            continue
        gaps += gap_table(arm, tier, inp.scores[arm], barm, btier, inp.scores[barm],
                          real_or_sem_only and arm in REAL_ARMS)
    attr = []
    for arm in sorted({a for a, *_ in P5_ARMS}):
        if inp.scores[arm] is not None:
            attr += attribution_table(arm, inp.scores[arm])
    sent = {}
    for arm, tier, barm, btier in P5_ARMS:
        key = f"{arm}/{tier}"
        is_det = arm not in REAL_ARMS
        c = cell(gaps, arm=arm, tier=tier, stratum="all", split="")
        if void and is_det:
            sent[key] = f"P5 {key}: void under P0."
            continue
        if c is None:
            sent[key] = f"P5 {key}: missing."
            continue
        txt = [f"gap to pins honoured ({barm}/{btier}, n = {c['n_paired']} paired): PR {fmt_gap(c, 'pr')}"]
        if c["arm_or_exact_n"]:
            txt.append(f"OR-exact {fmt_gap(c, 'or_exact')}")
        if c[f"arm_{SEM_MAIN}_n"]:
            txt.append(f"OR-sem {fmt_gap(c, SEM_MAIN)}")
        labels = ["no threshold"]
        if arm in P5_ILLUSTRATIVE:
            labels.append("illustrative of direction (author-chosen edits)")
        if arm in ("f_template", "f_all"):
            labels.append("PR of zero under F-template holds by construction (A8 (10))")
        if arm == "f_model":
            labels.append("exact match near zero is expected; the informative figure is OR-sem")
        if "@" in tier:
            labels.append("PR only")
        sent[key] = f"P5 {key} ({'; '.join(labels)}): " + ", ".join(txt) + "."
    v = {"rule": RULE_TEXT["P5"], "status": "void (M-det arms)" if void else "evaluated", "sentences": sent}
    return v, {"p5_gaps": gaps, "p5_attribution": attr}


def fmt_gap(c: dict, m: str) -> str:
    a, b, g = pcell_prefixed(c, f"arm_{m}"), pcell_prefixed(c, f"base_{m}"), c[f"gap_{m}"]
    if a["p"] is None or b["p"] is None:
        return "n/a"
    return f"{S.ci_short(a)} vs {S.ci_short(b)} (gap {g:+.3f})"


def pcell_prefixed(row: dict, prefix: str) -> dict:
    return {x: row[f"{prefix}_{x}"] for x in PROP_SUFFIXES}


def verdict_p5b(inp: Inputs, c_det: float | None, c_frac: Fraction | None, void: bool,
                real_or_sem_only: bool, c_real: float | None = None, c_real_frac: Fraction | None = None
                ) -> tuple[dict, dict]:
    gaps = []
    for arm, tier, barm, btier in P5B_ARMS:
        if inp.scores[arm] is None or inp.scores[barm] is None:
            continue
        gaps += gap_table(arm, tier, inp.scores[arm], barm, btier, inp.scores[barm],
                          real_or_sem_only and arm in REAL_ARMS)
    attr = []
    for arm in ("r_conc", "r_conc_real", "r_seed"):
        if inp.scores[arm] is not None:
            attr += attribution_table(arm, inp.scores[arm])
    cs = {"det": (c_det, c_frac, "c_det"), "real": (c_real, c_real_frac, "c_real")}
    thr = P1_FACTOR * c_det if c_det is not None else None
    thr_real = P1_FACTOR * c_real if c_real is not None else None
    scope_rows = []
    for arm in ("r_conc", "r_conc_real"):
        c_m, c_mf, basis = cs[R_CONC_MODEL[arm]]
        thr_m = P1_FACTOR * c_m if c_m is not None else None
        thr_mf = exact(P1_FACTOR) * c_mf if c_mf is not None else None
        suppressed = arm in REAL_ARMS and real_or_sem_only
        rows = inp.scores[arm] or []
        ref = R_CONC_REFERENCE[arm]
        nopc = R_CONC_CACHE_CONTROL.get(arm, "")
        p = bern([r for r in rows if r["tier"] == P5B_TIER], "or_exact")
        rp = bern([r for r in (inp.scores[ref] or []) if r["tier"] == P5B_TIER], "or_exact")
        # A12 (D1) (ii): requests of the order control whose first-call prompt digest is equal
        oc_all = [r for r in (inp.order.get(arm) or []) if r["tier"] == P5B_TIER]
        oc = bern([r for r in oc_all if r["prompt_equal"] == "1"], "output_equal")
        oc_excluded = sum(1 for r in oc_all if r["prompt_equal"] != "1")
        # A12 (D1) (iii): the reference repeated with prefix caching off, where the model has one
        np_ = bern([r for r in (inp.scores.get(nopc) or []) if r["tier"] == P5B_TIER], "or_exact") if nopc else None

        def reaches(q):
            return None if (suppressed or thr_mf is None or q is None or not q["n"]) else ratio(q) >= thr_mf
        below = None if (suppressed or thr_mf is None or not p["n"]) else ratio(p) < thr_mf
        ref_reaches, oc_reaches = reaches(rp), reaches(oc)
        nopc_reaches = reaches(np_) if nopc else None
        conds = [ref_reaches, oc_reaches] + ([nopc_reaches] if nopc else [])
        if not below:
            attribution = ""
        elif any(c is False for c in conds):
            attribution = "not_attributed"
        elif any(c is None for c in conds):
            attribution = "not_evaluable"
        else:
            attribution = "batching"
        scope_rows.append(dict(arm=arm, tier=P5B_TIER, **prop_cols("or_exact", None if suppressed else p),
                               threshold=thr_m, threshold_basis=basis, below=below,
                               suppressed="c_real < 0.90 (P0)" if suppressed else "",
                               reference_arm=ref, **prop_cols("reference_or_exact", None if suppressed else rp),
                               reference_reaches=ref_reaches,
                               **prop_cols("order_control", None if suppressed else oc),
                               order_control_excluded=oc_excluded, order_control_reaches=oc_reaches,
                               cache_control_arm=nopc,
                               **prop_cols("cache_control_or_exact", None if (suppressed or not nopc) else np_),
                               cache_control_reaches=nopc_reaches, attribution=attribution))
    triggered = [r for r in scope_rows if r["below"]]

    def row_text(r):
        return (f"{r['arm']}/{r['tier']} {S.ci_text(pcell(r, 'or_exact'))} (0.9 x {r['threshold_basis']} = "
                f"{r['threshold']:.3f})")

    def ref_text(r):
        return f"{r['reference_arm']}/{r['tier']} {S.ci_text(pcell_prefixed(r, 'reference_or_exact'))}"

    def mark(flag):
        return "" if flag is None else (", reaches the threshold" if flag else ", below the threshold")

    def controls_text(r):
        """A12 (D1): the three control figures of one model, reported beside the verdict in every case."""
        if r["suppressed"]:
            return (f"Controls for {r['arm']} (A12 D1): not reported, exact-match figures of M-real are suppressed "
                    f"({r['suppressed']}).")
        oc = pcell_prefixed(r, "order_control")
        excl = (f", {r['order_control_excluded']} requests with unequal first-call prompts excluded"
                if r["order_control_excluded"] else "")
        parts = [f"(i) one-at-a-time reference, same request order and shard boundaries, prefix caching on: "
                 f"{ref_text(r)}{mark(r['reference_reaches'])}",
                 f"(ii) order control, first-call outputs of the {r['reference_arm']} capture against the {r['arm']} "
                 f"one-at-a-time replay on equal prompts: "
                 + (S.ci_text(oc) if oc["n"] else "missing (scores/order_control_" + r["arm"] + ".csv)")
                 + f"{mark(r['order_control_reaches'])}{excl}"]
        if r["cache_control_arm"]:
            cc = pcell_prefixed(r, "cache_control_or_exact")
            parts.append(f"(iii) prefix caching off, {r['cache_control_arm']}/{r['tier']}: "
                         + (S.ci_text(cc) if cc["n"] else "missing") + mark(r["cache_control_reaches"]))
        else:
            parts.append("(iii) prefix caching off: no such arm for this model (seqref_real_nopc is M-real only)")
        return f"Controls for {r['arm']} (A12 D1), T1, against 0.9 x {r['threshold_basis']}: " + "; ".join(parts) + "."

    def failed_text(r):
        out = []
        if r["reference_reaches"] is False:
            out.append(f"the one-at-a-time reference in the same request order ({ref_text(r)})")
        if r["order_control_reaches"] is False:
            out.append("the order control (" + S.ci_text(pcell_prefixed(r, "order_control")) + ")")
        if r["cache_control_reaches"] is False:
            out.append(f"the reference with prefix caching off ({r['cache_control_arm']}/{r['tier']} "
                       + S.ci_text(pcell_prefixed(r, "cache_control_or_exact")) + ")")
        return " and ".join(out)

    v = {"rule": RULE_TEXT["P5b"], "threshold": thr, "threshold_real": thr_real, "tier": P5B_TIER,
         "attribution": {r["arm"]: r["attribution"] for r in scope_rows}, "scope_text": ""}
    controls = " ".join(controls_text(r) for r in scope_rows)
    if void:
        v["scope_rule"] = "void"
        s = "P5b scope rule: void under P0 (the run is repeated whole)."
    elif thr is None:
        v["scope_rule"] = "not_evaluable"
        s = "P5b scope rule: not evaluable (c_det missing)."
    elif triggered:
        v["scope_rule"] = "triggered"
        parts = []
        batching = [r for r in triggered if r["attribution"] == "batching"]
        if batching:
            parts.append(
                "P5b scope rule triggered, attributed to batching: R-conc OR-exact on T1 below 0.9 x its own model's c "
                "on " + ", ".join(row_text(r) for r in batching) + ", while every one-at-a-time control of the same "
                "model reaches it (A12 D1). The paper states that exact replay of production traffic needs the "
                "batching condition recorded or controlled.")
        for r in triggered:
            if r["attribution"] == "not_attributed":
                parts.append(
                    f"P5b scope rule triggered for {r['arm']}, not attributed to batching: R-conc OR-exact on T1 is "
                    f"below 0.9 x {r['threshold_basis']} ({row_text(r)}), and a one-at-a-time control is itself "
                    f"below it: {failed_text(r)}. Default-mode serving was not exactly reproducible across request "
                    "order and cache state, even one request at a time; exact replay was obtained only in "
                    "batch-invariant mode; the failure is not attributed to batching.")
            elif r["attribution"] == "not_evaluable":
                parts.append(
                    f"P5b scope rule triggered for {r['arm']} ({row_text(r)}), attribution not evaluable: a "
                    "one-at-a-time control of the same model has no rows (see the controls below), so the failure "
                    "is not attributed to batching.")
        # A12 (D1): "one-at-a-time or" stays in the scope only if every triggered arm is attributed to batching
        v["scope_text"] = SCOPE_TEXT if len(batching) == len(triggered) else SCOPE_TEXT_BI
        parts.append(f"The abstract's exact-match figure is scoped to {v['scope_text']}.")
        parts.append(controls)
        s = " ".join(parts)
    else:
        evaluated = [r for r in scope_rows if r["below"] is not None]
        if not evaluated:
            v["scope_rule"] = "not_evaluable"
            s = "P5b scope rule: not evaluable (no R-conc OR-exact rows on T1). " + controls
        else:
            v["scope_rule"] = "not_triggered"
            s = ("P5b scope rule not triggered: R-conc OR-exact on T1 is at least 0.9 x its own model's c on " + ", ".join(
                row_text(r) for r in evaluated) + ". The abstract's exact-match figure need not be scoped on this "
                 "ground.")
            skipped = [f"{r['arm']}/{r['tier']}" for r in scope_rows if r["below"] is None]
            if skipped:
                s += f" Not evaluated: {', '.join(skipped)} (OR-exact suppressed or absent, or c_real missing)."
            weak = [r for r in evaluated if False in (r["reference_reaches"], r["order_control_reaches"],
                                                      r["cache_control_reaches"])]
            if weak:
                s += (" Even so, default-mode serving was not exactly reproducible across request order and cache "
                      "state: " + "; ".join(f"{r['arm']}: {failed_text(r)}" for r in weak) + ". Nothing is "
                      "attributed to batching.")
            s += " " + controls
    v["sentence"] = s
    v["scope"] = scope_rows
    sent = {}
    for arm, tier, barm, btier in P5B_ARMS:
        key = f"{arm}/{tier}"
        c = cell(gaps, arm=arm, tier=tier, stratum="all", split="")
        if void and arm not in REAL_ARMS:
            sent[key] = f"P5b {key}: void under P0."
        elif c is None:
            sent[key] = f"P5b {key}: missing."
        else:
            sent[key] = (f"P5b {key} against {barm}/{btier} (n = {c['n_paired']} paired): OR-exact "
                         f"{fmt_gap(c, 'or_exact')}, OR-sem {fmt_gap(c, SEM_MAIN)}.")
            if arm in DIAGNOSTIC_ARMS:
                sent[key] = ("Diagnostic (A11 D6; its T1 figure is the cache-state control of the P5b attribution, "
                             "A12 D1): " + sent[key] + " seqref_real_nopc is seqref_real with the "
                             "engine's prefix caching disabled; whether the engine ran as specified is in the engine "
                             "records (sidecars/engine.*.json, ran_as_specified).")
    sent["r_seed"] = ("R-seed has no threshold: the only question is whether a recorded seed reproduces the output; "
                      "see r_seed/t1 above.")
    v["sentences"] = sent
    return v, {"p5b_gaps": gaps, "p5b_scope": scope_rows, "p5b_attribution": attr}


P5B_SCOPE_COLS = ["arm", "tier", "or_exact_k", "or_exact_n", "or_exact_p", "or_exact_lo", "or_exact_hi",
                  "threshold", "threshold_basis", "below", "suppressed", "reference_arm",
                  "reference_or_exact_k", "reference_or_exact_n", "reference_or_exact_p", "reference_or_exact_lo",
                  "reference_or_exact_hi", "reference_reaches",
                  # A12 (D1): the order control and the cache-state control
                  "order_control_k", "order_control_n", "order_control_p", "order_control_lo", "order_control_hi",
                  "order_control_excluded", "order_control_reaches", "cache_control_arm",
                  "cache_control_or_exact_k", "cache_control_or_exact_n", "cache_control_or_exact_p",
                  "cache_control_or_exact_lo", "cache_control_or_exact_hi", "cache_control_reaches", "attribution"]


# ------------------------------------------------------------------ P6
P6_COLS = ["kind", "detected", "n", "p", "lo", "hi"]


def verdict_p6(inp: Inputs, void: bool) -> tuple[dict, dict]:
    d = inp.p6
    tab = []
    if d is not None:
        tab.append(dict(kind="all", detected=d["detected"], **{k: v for k, v in S.proportion(d["detected"], d["n"]).items() if k != "k"}))
        for kind, x in sorted(d["by_kind"].items()):
            tab.append(dict(kind=kind, detected=x["detected"], **{k: v for k, v in S.proportion(x["detected"], x["n"]).items() if k != "k"}))
    v = {"rule": RULE_TEXT["P6"]}
    if void:
        v["status"], s = "void", "P6: void under P0."
    elif d is None:
        v["status"], s = "missing", "P6: missing."
    elif d["detected"] == d["n"] == P6_MUTATIONS:
        v["status"] = "pass"
        s = (f"P6 check passed: the commitments detected all {d['n']} seeded in-place edits "
             f"({S.ci_text(S.proportion(d['detected'], d['n']))}). The paper reports this as a check.")
    else:
        v["status"] = "fail"
        s = (f"P6 check FAILED: {d['detected']} of {d['n']} edits detected (planned {P6_MUTATIONS}). The paper reports "
             "the shortfall as a defect of the ledger, not as a detection rate to quote.")
    v["sentence"] = s
    return v, {"p6": tab}


# ------------------------------------------------------------------ M-real, random pairs, shares
M_REAL_TOOL_COLS = ["stratum", "tier", "split", "n_requests", "n_tool_called", "evaluable", "suppressed",
                    "or_exact_k", "or_exact_n", "or_exact_p", "or_exact_lo", "or_exact_hi"]


def verdict_m_real(inp: Inputs, real_or_sem_only: bool, c_real) -> tuple[dict, dict]:
    rows = inp.scores["main_real"] or []
    tab = strata_table("main_real", rows, suppress_exact=real_or_sem_only)
    attr = attribution_table("main_real", rows)
    c = cell(tab, tier="t0u", stratum="all", split="")
    if c is None:
        s = "M-real: missing."
    elif real_or_sem_only:
        s = (f"M-real (OR-sem only, P0): T0u PR {S.pct(pcell(c, 'pr')['p'])}, OR-sem {ci(c, SEM_MAIN)}; no exact-match "
             "figure on M-real may be stated, and the abstract says so.")
    else:
        s = (f"M-real: T0u PR {S.pct(pcell(c, 'pr')['p'])}, OR-exact {ci(c, 'or_exact')} (bounded by c_real = "
             f"{S.pct(c_real)}), OR-sem {ci(c, SEM_MAIN)}.")
    # A11 (D2): the tool strata split by whether a tool was called at capture, reported for M-real beside
    # P1's split. No rule; "evaluable" uses P1's minimum only as a label.
    split_rows, sents = [], {}
    for st in TOOL_STRATA:
        n_req = len({r["request_id"] for r in rows if r["stratum"] == st})
        if not n_req:
            continue
        n_called = len(tool_called_ids(rows, st))
        evaluable = n_called >= P1_TOOL_MIN_CALLED
        for tier in LADDER:
            for split in ("called=1", "called=0"):
                g = cell(tab, tier=tier, stratum=st, split=split)
                p = None if (g is None or real_or_sem_only) else pcell(g, "or_exact")
                split_rows.append(dict(stratum=st, tier=tier, split=split, n_requests=n_req, n_tool_called=n_called,
                                       evaluable=evaluable,
                                       suppressed="or_exact: c_real < 0.90 (P0)" if real_or_sem_only else "",
                                       **{f"or_exact_{x}": (None if p is None else p[x]) for x in PROP_SUFFIXES}))
        if real_or_sem_only:
            sents[st] = (f"M-real [{st}]: {n_called} of {n_req} requests called a tool at capture; exact figures "
                         "suppressed (P0).")
            continue

        def fig(tier, split):
            g = cell(tab, tier=tier, stratum=st, split=split)
            return S.ci_text(pcell(g, "or_exact")) if g is not None and pcell(g, "or_exact")["n"] else "n/a"
        sents[st] = (f"M-real [{st}], reported beside P1's split (A11 D2, no rule): {n_called} of {n_req} requests "
                     f"called a tool at capture" + ("" if evaluable else f", fewer than {P1_TOOL_MIN_CALLED}, so this "
                     "split would be not evaluable under P1's minimum") + f". Called a tool: OR-exact on T0u "
                     f"{fig('t0u', 'called=1')}, on T0u+t {fig('t0u+t', 'called=1')}. No tool call: OR-exact on T0u "
                     f"{fig('t0u', 'called=0')}.")
    return {"status": "or_sem_only" if real_or_sem_only else "evaluated", "sentence": s, "sentences": sents}, \
        {"m_real_strata": tab, "m_real_attribution": attr, "m_real_tool_split": split_rows}


RANDOM_COLS = ["arm", "stratum", "threshold", "k", "n", "p", "lo", "hi"]


def random_pairs_table(inp: Inputs) -> list[dict]:
    out = []
    for arm in RANDOM_PAIR_ARMS:
        rows = inp.random[arm]
        if rows is None:
            continue
        for st in ["all"] + STRATA_ORDER:
            g = rows if st == "all" else [r for r in rows if r["stratum"] == st]
            if not g:
                continue
            for t in THRESHOLDS:
                k = sum(1 for r in g if float(r["cos"]) >= t)
                out.append(dict(arm=arm, stratum=st, threshold=t, **S.proportion(k, len(g))))
    return out


SHARES_COLS = ["to", "from", "n_calls", "n_requests"]


def shares_table(inp: Inputs) -> list[dict]:
    """One share-log line per model call; n_requests counts distinct request ids."""
    calls = Counter((s["to"], s["from"]) for s in inp.shares)
    reqs = defaultdict(set)
    for s in inp.shares:
        reqs[(s["to"], s["from"])].add(s["request_id"])
    return [{"to": a, "from": b, "n_calls": n, "n_requests": len(reqs[(a, b)])} for (a, b), n in sorted(calls.items())]


# ------------------------------------------------------------------ output
TABLE_COLS = {
    "p0": P0_COLS, "p1_strata": STRATA_COLS, "p1_attribution": ATTR_COLS, "p1_rule": P1_RULE_COLS,
    "p1_ladder": P1_LADDER_COLS, "p1_decomposition": P1_DECOMP_COLS, "p1_headline": P1_HEAD_COLS,
    "p1_t1t2": P1_T1T2_COLS, "p2_bytes": P2_BYTES_COLS, "p2_chain": P2_CHAIN_COLS, "p2_stores": P2_STORES_COLS,
    "p3_paired": P3_PAIRED_COLS, "p3_generation": P3_GEN_COLS, "p3_erased": P3_ERASED_COLS,
    "p3_tiers": P3_TIER_COLS, "p3_conditions": P3_COND_COLS, "p3_text_share": P3_TEXT_COLS,
    "p4_strata": STRATA_COLS, "p4_bytes": P4_BYTES_COLS, "p4_attribution": ATTR_COLS,
    "p5_gaps": GAP_COLS, "p5_attribution": ATTR_COLS, "p5b_gaps": GAP_COLS, "p5b_scope": P5B_SCOPE_COLS,
    "p5b_attribution": ATTR_COLS, "p6": P6_COLS, "m_real_strata": STRATA_COLS, "m_real_attribution": ATTR_COLS,
    "m_real_tool_split": M_REAL_TOOL_COLS,
    "random_pairs": RANDOM_COLS, "shares": SHARES_COLS,
}


def write_table(out: Path, name: str, rows: list[dict]) -> None:
    cols = TABLE_COLS[name]
    with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(cols)
        for r in rows:
            extra = set(r) - set(cols)
            if extra:
                raise KeyError(f"{name}: columns not in the table definition: {sorted(extra)}")
            w.writerow([S.fmt(r.get(c)) for c in cols])


def jsonable(x):
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, float):
        return round(x, 6)
    return x


def analyse(run: Path, out: Path, erase_dirs: dict[str, Path]) -> tuple[dict, list[str]]:
    inp = Inputs(run, erase_dirs)
    out.mkdir(parents=True, exist_ok=True)
    tables: dict[str, list[dict]] = {}
    p0v, p0tab, p0lines = verdict_p0(inp)
    tables["p0"] = p0tab
    void = p0v["m_det_void"]
    c_det = p0v["c_det"]
    det_row = cell(p0tab, arm="p0_det", quantity="c")
    c_frac = ratio(det_row) if det_row and det_row["n"] else None
    real_sem_only = p0v["m_real_or_sem_only"]
    verdicts = {"inputs_missing": inp.missing, "reported_inputs_missing": inp.missing_reported,
                "smoke": inp.smoke, "embedder": inp.embedder,
                "m_det_void": void, "P0": p0v}

    def need(arms):
        return all(inp.scores[a] is not None for a in arms)

    if need(["main"]):
        verdicts["P1"], t = verdict_p1(inp, c_det, c_frac, void)
        tables.update(t)
    else:
        verdicts["P1"] = {"status": "missing", "sentences": {"headline": "P1: missing."}}
    verdicts["P2"], t = verdict_p2(inp, void)
    tables.update(t)
    if need(["main"]):
        verdicts["P3"], t = verdict_p3(inp, void)
        tables.update(t)
    else:
        verdicts["P3"] = {"status": "missing", "sentence": "P3: missing."}
    verdicts["P4"], t = verdict_p4(inp, void)
    tables.update(t)
    verdicts["P5"], t = verdict_p5(inp, void, real_sem_only)
    tables.update(t)
    real_row = cell(p0tab, arm="p0_real", quantity="c")
    c_real_frac = ratio(real_row) if real_row and real_row["n"] else None
    verdicts["P5b"], t = verdict_p5b(inp, c_det, c_frac, void, real_sem_only, p0v["c_real"], c_real_frac)
    tables.update(t)
    verdicts["P6"], t = verdict_p6(inp, void)
    tables.update(t)
    verdicts["M-real"], t = verdict_m_real(inp, real_sem_only, p0v["c_real"])
    tables.update(t)
    tables["random_pairs"] = random_pairs_table(inp)
    tables["shares"] = shares_table(inp)
    for name in TABLE_COLS:
        write_table(out, name, tables.get(name, []))
    report = build_report(run, inp, verdicts, tables, p0lines)
    (out / "report.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    (out / "verdicts.json").write_text(json.dumps(jsonable(verdicts), sort_keys=True, indent=1) + "\n",
                                       encoding="utf-8")
    return verdicts, report


# ------------------------------------------------------------------ report.txt
def build_report(run: Path, inp: Inputs, v: dict, tables: dict, p0lines: list[str]) -> list[str]:
    L = ["ARTICLE 3 LINEAGE ANALYSIS (pre-registered rules P0 to P6, PREREGISTRATION.md section 4, amendments A1 to A12)",
         f"run: {run.name}   embedder: {inp.embedder or 'unknown'}"]
    if inp.smoke:
        L.append("SMOKE RUN: nothing in this report is a result of the paper (PREREGISTRATION section 7, A6).")
    if inp.missing:
        L.append("MISSING INPUTS (the rules that need them are marked missing): " + ", ".join(inp.missing))
    if inp.missing_reported:
        L.append("MISSING REPORTED QUANTITY (no verdict depends on it; the paper cannot print it until it exists): "
                 + ", ".join(inp.missing_reported) + " (the OR-sem random-pair baseline, written by analysis.random_pairs)")
    L.append("")
    L.append("== P0 engine consistency (gate, applied first)")
    L.append("Rule: '" + RULE_TEXT["P0"] + "'")
    L += p0lines
    void = v["m_det_void"]
    if void:
        L.append("")
        L.append("Every M-det result below is VOID. Only M-real figures are interpreted.")
    L.append("")
    L.append("== P1 reconstruction (M-det, main arm)")
    if v["P1"].get("status") == "missing":
        L.append("P1: missing.")
    else:
        L.append("Rule: '" + RULE_TEXT["P1"] + "' Ladder: '" + RULE_TEXT["P1_ladder"] + "'")
        for st in STRATA_ORDER:
            L.append(v["P1"]["sentences"][st])
            if f"{st} (no tool call)" in v["P1"]["sentences"]:
                L.append(v["P1"]["sentences"][f"{st} (no tool call)"])
        L.append(v["P1"]["sentences"]["headline"])
        L.append("Rule: '" + RULE_TEXT["P1_decomp"] + "'")
        L.append(v["P1"]["sentences"]["decomposition"])
        L.append(v["P1"]["sentences"]["t1_reproduction"])
        if not void:
            L += p1_detail(tables, v)
    L.append("")
    L.append("== P2 cost")
    L.append("Rule: '" + RULE_TEXT["P2"] + "'")
    L.append(v["P2"]["sentence"])
    if not void:
        L += p2_detail(tables)
    L.append(go_parity_line(inp.go_parity))
    L.append("")
    L.append("== P3 erasure")
    L.append("Rule: '" + RULE_TEXT["P3"] + "'")
    L.append(v["P3"]["sentence"])
    if not void and v["P3"].get("status") not in ("missing",):
        L += p3_detail(tables)
    L.append("")
    L.append("== P4 control split")
    L.append("Rule: '" + RULE_TEXT["P4"] + "'")
    L.append(v["P4"]["sentence"])
    L.append("")
    L.append("== P5 drift (pins floating)")
    L.append("Rule: '" + RULE_TEXT["P5"] + "'")
    for s in v["P5"]["sentences"].values():
        L.append(s)
    L.append("")
    L.append("== P5b realism arms")
    L.append("Rule: '" + RULE_TEXT["P5b"] + "'")
    L.append(v["P5b"]["sentence"])
    for s in v["P5b"]["sentences"].values():
        L.append(s)
    L.append("")
    L.append("== P6 tamper evidence")
    L.append("Rule: '" + RULE_TEXT["P6"] + "'")
    L.append(v["P6"]["sentence"])
    L.append("")
    L.append("== M-real")
    L.append(v["M-real"]["sentence"])
    for x in v["M-real"].get("sentences", {}).values():
        L.append(x)
    L += strata_lines(tables["m_real_strata"], "t0u", exact=not v["P0"]["m_real_or_sem_only"])
    L.append("")
    L.append("== OR-sem chance baseline: random pairs of capture outputs from the same stratum pass each threshold")
    for r in tables["random_pairs"]:
        if r["stratum"] != "all":
            L.append(f"  {r['arm']:<10} {r['stratum']:<15} cos >= {r['threshold']:.2f}: {S.ci_text(r)}")
    if not tables["random_pairs"]:
        L.append("  missing (scores/random_pairs_<arm>.csv)")
    L.append("")
    L.append("== Shared replays (from the share logs): figures in 'to' reuse the replay generated for 'from'")
    for r in tables["shares"]:
        L.append(f"  {r['to']:<22} <- {r['from']:<16} {r['n_requests']} requests ({r['n_calls']} model calls)")
    return L


def strata_lines(tab: list[dict], tier: str, exact: bool = True, splits: bool = True) -> list[str]:
    out = [f"  tier {tier}: stratum / split: PR; OR-exact; OR-sem 0.80 / 0.90 / 0.95; edit sim; capped share"
           + ("" if splits else " (tool splits in the CSV)")]
    for r in tab:
        if r["tier"] != tier or (r["split"] and not splits):
            continue
        name = r["stratum"] + (f" [{r['split']}]" if r["split"] else "")
        orx = S.ci_short(pcell(r, "or_exact")) if exact else "suppressed (P0)"
        out.append(f"    {name:<38} PR {S.ci_short(pcell(r, 'pr'))}; OR-exact {orx}; OR-sem "
                   + " / ".join(S.ci_short(pcell(r, SEM[t])) for t in THRESHOLDS)
                   + f"; edit {S.pct(r['edit_sim_mean'])}; capped {S.ci_short(pcell(r, 'capped'))}")
    return out


def p1_detail(tables: dict, v: dict) -> list[str]:
    L = []
    st = tables["p1_strata"]
    L += strata_lines(st, "t0", splits=False)
    L += strata_lines(st, "t0u")
    t0 = cell(st, tier="t0", stratum="all", split="")
    if t0:
        L.append(f"  T0: text replay is zero by construction (OR-exact {S.pct(pcell(t0, 'or_exact')['p'])}); "
                 f"share of prompt words the record regenerates {S.pct(t0['regen_token_share_mean'])} (word-count based); "
                 f"decision-path completeness {S.pct(t0['decision_path_completeness_mean'])} (by construction).")
    L.append("  Tested tiers, OR-exact by stratum (A10 D3): " + "; ".join(
        f"{st_}: " + ", ".join(f"{r['tier']} {S.pct(r['or_exact_p'])}" for r in tables["p1_ladder"] if r["stratum"] == st_)
        for st_ in STRATA_ORDER))
    fails = [r for r in tables["p1_attribution"] if r["tier"] == "t0u" and r["split"] == "" and r["stratum"] != "all"
             and r["kind"] == "first_failing_element"]
    if fails:
        L.append("  T0u failure attribution (first differing element): " + "; ".join(
            f"{r['stratum']} {r['value']} {r['count']}/{r['of_n']}" for r in fails))
    return L


def go_parity_line(gp: dict | None) -> str:
    if gp is None:
        return "  Go processor parity: missing (scores/go_parity_main.json)."
    line = (f"  Go processor parity (main): {gp['status']}; {gp['records_compared']} records compared, "
            f"{gp['mismatches']} mismatched; {gp['blobs_compared']} blobs compared, {gp['blob_mismatches']} mismatched")
    if gp.get("first_mismatch"):
        fm = gp["first_mismatch"]
        line += f"; first mismatch shard {fm.get('shard')} tier {fm.get('tier')} request {fm.get('request_id')} ({fm.get('kind')})"
    if gp["status"] != "ok":
        line += ". Records used: reference processor"
    return line + "."


def p2_detail(tables: dict) -> list[str]:
    L = ["  bytes per request (main; canonical JSON records plus encrypted content blobs): tier: stored mean / median / "
         "p99; per million requests"]
    for r in tables["p2_bytes"]:
        if r["quantity"] == "stored_bytes":
            L.append(f"    {r['tier']:<8} {r['mean']:9.1f} / {r['median']:9.1f} / {r['p99']:9.1f}; "
                     f"{r['per_million_mean'] / 1e9:.3f} GB per million")
    otl = [r for r in tables["p2_bytes"] if r["quantity"] == "otlp_proto_bytes" and r["n"]]
    if otl:
        L.append("  record as OTLP protobuf (" + OTLP_NOTE + "): tier: mean / median / p99 (n)")
        for r in otl:
            L.append(f"    {r['tier']:<8} {r['mean']:9.1f} / {r['median']:9.1f} / {r['p99']:9.1f} (n = {r['n']})")
    for r in tables["p2_chain"]:
        L.append(f"  hash chain {r['tier']}: {S.pct(r['ms_per_append'])} ms per append (wall time incl. SQLite insert, "
                 f"n = {r['n_appends']}), {r['commitment_bytes']} bytes per commitment, one per {r['merkle_every']} records")
    L.append("  retained artifact stores (bytes): " + ", ".join(f"{r['store']} {r['bytes']}" for r in tables["p2_stores"]
                                                               if "/" not in r["store"]))
    return L


def p3_detail(tables: dict) -> list[str]:
    L = []
    for r in tables["p3_conditions"]:
        steps = ", ".join(f"{x.replace('_', ' ')} {r['seconds_' + x]:.3f} s" for x in ERASURE_PHASES
                          if r.get("seconds_" + x) is not None)
        L.append(f"  {r['condition']}: {r['n_requests']} requests erased ({r['n_requests_in_arm']} in the main capture), "
                 f"{r['seconds']:.3f} s to complete (from the scan for references survivors hold to the last ledger "
                 f"tombstone; excludes building the copy and the verification" + (f"; {steps}" if steps else "")
                 + f"), ledgers verifying {r['ledgers_verify_ok']}/{r['n_ledgers']}, key destroyed "
                 f"{r['key_destroyed']}, metadata records removed {r['metadata_records_removed']}"
                 + (f", content readable after key destruction {r['readability_ok']}/{r['readability_sampled']} sampled"
                    if r["readability_sampled"] is not None else ""))
    for r in tables["p3_generation"]:
        L.append(f"  {r['condition']} generation survivors {r['metric']}: {S.ci_text(r)}")
    for r in tables["p3_erased"]:
        L.append(f"  {r['condition']} erased requests, {r['tier']}: PR {S.ci_short(pcell_prefixed(r, 'pr'))}, "
                 f"decision-path completeness {S.pct(r['decision_path_completeness_mean'])}")
    L.append("  free-text share of each tier's leaf bytes: " + ", ".join(
        f"{r['tier']} {S.pct(r['free_text_share'])}" for r in tables["p3_text_share"]))
    return L


def default_erase_dir(run: Path, cond: str) -> Path:
    """<run>_erase_<cond> beside the run (run_local.py, the Modal score stage), else <run>/erase_<cond>
    (the layout on the volume and in a fetched run)."""
    sibling = run.parent / f"{run.name}_erase_{cond}"
    inside = run / f"erase_{cond}"
    return sibling if sibling.exists() or not inside.exists() else inside


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--out", help="output directory (default <run-dir>/scores/analysis)")
    ap.add_argument("--erase-user-dir", help="erased copy, user condition (default <run-dir>_erase_user, else <run-dir>/erase_user)")
    ap.add_argument("--erase-tenant-dir", help="erased copy, tenant condition (default <run-dir>_erase_tenant, else <run-dir>/erase_tenant)")
    a = ap.parse_args(argv)
    run = Path(a.run_dir).resolve()
    out = Path(a.out) if a.out else run / "scores" / "analysis"
    erase = {"user": Path(a.erase_user_dir) if a.erase_user_dir else default_erase_dir(run, "user"),
             "tenant": Path(a.erase_tenant_dir) if a.erase_tenant_dir else default_erase_dir(run, "tenant")}
    verdicts, report = analyse(run, out, erase)
    print("\n".join(report))
    print(f"\n[analyse_lineage] wrote {len(TABLE_COLS)} tables, verdicts.json and report.txt to {out.name}/")
    if verdicts["inputs_missing"]:
        print("[analyse_lineage] inputs missing: " + ", ".join(verdicts["inputs_missing"]))
        raise SystemExit(2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
