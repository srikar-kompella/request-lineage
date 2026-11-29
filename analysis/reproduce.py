"""Independent re-derivation of every number analyse_lineage.py wrote (PREREGISTRATION section 6:
"reproduce.py re-derives every table from raw CSVs with one check per number").

    python3 analysis/reproduce.py --run-dir R [--tables DIR] [--erase-user-dir R2] [--erase-tenant-dir R3] [--quiet]

Deliberately does not import analyse_lineage.py or stats.py: it reads the scorer's per-request
CSVs and the raw summary files (erasure.json, p6_summary.json, ingest_cost.json, stores_bytes.json,
the share logs) with its own minimal code, recomputes every cell of every table and the rule
verdicts, and compares them with the files in --tables (default R/scores/analysis). One line per
check; the last line is `ALL N CHECKS PASSED` or the number of failures. Exit code 1 on any
mismatch. Only the pre-registered constants are shared with the analysis (common/constants.py).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from fractions import Fraction as Q
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

from common import constants as K  # noqa: E402

Z = 1.959963984540054
STRATA = list(K.STRATA)
TOOL = ("tool_derivable", "tool_live")
SINGLE = ("plain", "retrieval", "guardrail")
TH = sorted([K.OR_SEM_COSINE] + list(K.OR_SEM_COSINE_ALSO))
SEMN = {t: "or_sem%d" % round(t * 100) for t in TH}
PROPS = ["pr", "or_exact", "or_delivered", "guardrail_match"] + [SEMN[t] for t in TH] + ["capped"]
MEANS = ["edit_sim", "cos", "regen_token_share", "decision_path_completeness"]
GAPM = ["pr", "or_exact"] + [SEMN[t] for t in TH]
SUF = ["k", "n", "p", "lo", "hi"]
REAL = ("main_real", "f_hardware_real", "r_conc_real", "seqref_real", "seqref_real_nopc")
SCORE_ARMS = ["main", "main_real", "f_model", "f_corpus", "f_template", "f_all", "f_hardware", "f_hardware_real",
              "seqref", "r_conc", "r_conc_real", "seqref_real", "seqref_real_nopc", "r_seed", "p4"]
P5 = [("f_model", "t0u", "main", "t0u"), ("f_corpus", "t0u", "main", "t0u"), ("f_corpus", "t0u@e05", "main", "t0u"),
      ("f_corpus", "t0u@e20", "main", "t0u"), ("f_template", "t0u", "main", "t0u"), ("f_all", "t0u", "main", "t0u"),
      ("f_hardware", "t0u", "main", "t0u"), ("f_hardware_real", "t0u", "main_real", "t0u")]
P5B = [("r_conc", "t0u", "seqref", "t0u"), ("r_conc", "t1", "seqref", "t1"), ("r_conc_real", "t0u", "seqref_real", "t0u"),
       ("r_conc_real", "t1", "seqref_real", "t1"), ("r_seed", "t0u", "seqref", "t0u"), ("r_seed", "t1", "seqref", "t1"),
       ("seqref_real_nopc", "t0u", "seqref_real", "t0u"), ("seqref_real_nopc", "t1", "seqref_real", "t1")]
# The tested tiers of P1 after amendment A10 (D3) and their element sets, written out here so that
# the re-derivation does not reuse the analysis's helpers (validate_all checks them against
# common/constants.py TIER_ELEMENTS and LADDER).
TESTED = ["t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1"]
TIER_SET = {"t0u": ["user_turn"], "t0u+v": ["user_turn", "prompt_vars"], "t0u+p": ["user_turn", "passages"],
            "t0u+t": ["user_turn", "tool_result"], "t0u+vp": ["user_turn", "prompt_vars", "passages"],
            "t0u+vpt": ["user_turn", "prompt_vars", "passages", "tool_result"], "t1": "all"}
TIER_ORDER = ["t0", "t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1", "t2"]


def set_text(s):
    if s is None:
        return ""
    return "all content (T1)" if s == "all" else "+".join(s)


def adds(tier):
    if tier is None or tier == "t0u":
        return ""
    s = TIER_SET[tier]
    return "all content (T1)" if s == "all" else "+".join(x for x in s if x != "user_turn")


# ------------------------------------------------------------------ tiny helpers
def rcsv(p: Path) -> list[dict]:
    with open(p, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def ci95(k, n):
    """Wilson interval in the closed form (2k + z^2 -/+ z sqrt(z^2 + 4k(n-k)/n)) / (2(n + z^2))."""
    if not n:
        return None, None
    root = Z * math.sqrt(Z * Z + 4.0 * k * (n - k) / n)
    lo = (2 * k + Z * Z - root) / (2 * (n + Z * Z))
    hi = (2 * k + Z * Z + root) / (2 * (n + Z * Z))
    return max(lo, 0.0), min(hi, 1.0)


def prop(k, n):
    lo, hi = ci95(k, n)
    return [k, n, (k / n if n else None), lo, hi]


def nums(xs):
    out = []
    for x in xs:
        if x not in ("", None):
            f = float(x)
            if f == f and abs(f) != float("inf"):
                out.append(f)
    return out


def avg(xs):
    v = nums(xs)
    return sum(v) / len(v) if v else None


def med(xs):
    v = sorted(nums(xs))
    if not v:
        return None
    h = len(v) // 2
    return v[h] if len(v) % 2 == 1 else 0.5 * (v[h - 1] + v[h])


def nearest_rank_99(xs):
    v = sorted(nums(xs))
    if not v:
        return None
    r = -(-99 * len(v) // 100)
    return v[r - 1]


def tsort(ts):
    return sorted(ts, key=lambda t: (TIER_ORDER.index(t) if t in TIER_ORDER else 99, t))


def binary(rows, col):
    vals = [r[col] for r in rows if r[col] == "0" or r[col] == "1"]
    return prop(vals.count("1"), len(vals))


def semantic(rows, t):
    base = [r for r in rows if r["or_exact"] == "0" or r["or_exact"] == "1"]
    return prop(len([r for r in base if r["cos"] and float(r["cos"]) >= t]), len(base))


def m_of(rows, m):
    for t in TH:
        if SEMN[t] == m:
            return semantic(rows, t)
    return binary(rows, m)


def splits(rows):
    res = [("all", "", rows)]
    for st in STRATA:
        s = [r for r in rows if r["stratum"] == st]
        if not s:
            continue
        res.append((st, "", s))
        if st in TOOL:
            for v in ("1", "0"):
                if any(r["tool_called_capture"] == v for r in s):
                    res.append((st, "called=" + v, [r for r in s if r["tool_called_capture"] == v]))
            for kind in sorted(set((r["tool_kind"] or "none") for r in s)):
                res.append((st, "tool_kind=" + kind, [r for r in s if (r["tool_kind"] or "none") == kind]))
            for sub in sorted(set(r["sub"] for r in s)):
                res.append((st, "sub=" + sub, [r for r in s if r["sub"] == sub]))
    return res


def by_tier(rows):
    d = {}
    for r in rows:
        d.setdefault(r["tier"], []).append(r)
    return d


def pk(prefix, p):
    return {prefix + "_" + s: (p[i] if p else None) for i, s in enumerate(SUF)}


# ------------------------------------------------------------------ expected tables
def strata(arm, rows, suppress=False):
    out = {}
    bt = by_tier(rows)
    for t in tsort(bt):
        for st, sp, g in splits(bt[t]):
            row = {"n_rows": len(g), "suppressed": "or_exact,or_delivered: c_real < 0.90 (P0)" if suppress else ""}
            for m in PROPS:
                row.update(pk(m, None if (suppress and m in ("or_exact", "or_delivered")) else m_of(g, m)))
            for m in MEANS:
                v = nums(r[m] for r in g)
                row[m + "_mean"] = (sum(v) / len(v)) if v else None
                row[m + "_n"] = len(v)
            out[(arm, t, st, sp)] = row
    return out


def attribution(arm, rows):
    out = {}
    bt = by_tier(rows)
    for t in tsort(bt):
        for st, sp, g in splits(bt[t]):
            for kind in ("first_failing_element", "or_failure_attribution"):
                if kind == "first_failing_element":
                    f = [r for r in g if r["pr"] == "0"]
                else:
                    f = [r for r in g if r["or_failure_attribution"]]
                vals = {}
                for r in f:
                    key = r[kind] if r[kind] else "(blank)"
                    vals[key] = vals.get(key, 0) + 1
                for v, c in vals.items():
                    out[(arm, t, st, sp, kind, v)] = {"count": c, "of_n": len(f), "share": c / len(f)}
    return out


def gaps(arm, tier, rows, barm, btier, brows, suppress):
    base = {}
    for r in brows:
        if r["tier"] == btier:
            base[r["request_id"]] = r
    out = {}
    for st, sp, g in splits([r for r in rows if r["tier"] == tier]):
        a = [r for r in g if r["request_id"] in base]
        b = [base[r["request_id"]] for r in a]
        row = {"n_rows": len(g), "n_paired": len(a), "suppressed": "or_exact: c_real < 0.90 (P0)" if suppress else ""}
        for m in GAPM:
            if suppress and m == "or_exact":
                pa = pb = None
            else:
                pa, pb = m_of(a, m), m_of(b, m)
            row.update(pk("arm_" + m, pa))
            row.update(pk("base_" + m, pb))
            row["gap_" + m] = pa[2] - pb[2] if (pa and pb and pa[2] is not None and pb[2] is not None) else None
        out[(arm, tier, barm, btier, st, sp)] = row
    return out


def p0_table(arm, rows):
    bad = 0
    for r in rows:
        ids = [r["task_a"], r["task_b"], r["task_c"]]
        if "" in ids or len(set(ids)) < 3:
            bad += 1
    out = {}
    groups = [([q], q) for q in ("a1_a2", "a1_a3", "a2_a3", "a1_b1", "a1_c1", "b1_c1")]
    groups += [(["a1_a2", "a1_a3", "a2_a3"], "c_within"), (["a1_b1", "a1_c1", "b1_c1"], "c")]
    for cols, name in groups:
        vals = [r[c] for r in rows for c in cols if r[c] in ("0", "1")]
        p = prop(vals.count("1"), len(vals))
        if name == "c":                  # A10 D5: the pooled c carries no interval
            p = p[:3] + [None, None]
        out[(arm, name)] = dict(zip(SUF, p), n_requests=len(rows), container_violations=bad, containers="")
    trios = sorted(set((r["task_a"], r["task_b"], r["task_c"]) for r in rows))
    for gi, trio in enumerate(trios, 1):      # A10 D5: every actual pair of containers, with its own interval
        g = [r for r in rows if (r["task_a"], r["task_b"], r["task_c"]) == trio]
        for col, (x, y) in (("a1_b1", (0, 1)), ("a1_c1", (0, 2)), ("b1_c1", (1, 2))):
            vals = [r[col] for r in g if r[col] in ("0", "1")]
            out[(arm, f"{col}@g{gi}")] = dict(zip(SUF, prop(vals.count("1"), len(vals))), n_requests=len(g),
                                              container_violations=bad, containers=trio[x] + "|" + trio[y])
    return out


def bytes_tab(arm, rows):
    out = {}
    bt = by_tier(rows)
    for t in tsort(bt):
        for q in ("record_bytes", "otlp_proto_bytes", "content_blob_bytes", "content_plain_bytes", "stored_bytes"):
            if q == "stored_bytes":
                xs = [int(r["record_bytes"]) + int(r["content_blob_bytes"]) for r in bt[t]]
            else:
                xs = [int(r[q]) for r in bt[t] if r.get(q, "") != ""]
            m = avg(xs)
            out[(arm, t, q)] = {"n": len(xs), "mean": m, "median": med(xs), "p99": nearest_rank_99(xs),
                                "per_million_mean": None if m is None else m * 1000000.0}
    return out


# ------------------------------------------------------------------ comparison
class Checker:
    def __init__(self, quiet):
        self.n, self.fail, self.quiet = 0, [], quiet

    def line(self, ok, label):
        self.n += 1
        if not ok:
            self.fail.append(label)
        if not ok or not self.quiet:
            print(("  [ok]   " if ok else "  [FAIL] ") + label)

    def same(self, label, exp, got):
        if exp is None or exp == "":
            ok = got in ("", None)
        elif isinstance(exp, bool):
            ok = got == ("1" if exp else "0")
        elif isinstance(exp, (int, float)):
            try:
                g = float(got)
                ok = abs(g - float(exp)) <= 1e-6 + 1e-9 * abs(float(exp))
            except (TypeError, ValueError):
                ok = False
        else:
            ok = str(exp) == got
        self.line(ok, f"{label}: expected {exp!r}, table {got!r}")

    def table(self, tables: Path, name, keys, expected: dict):
        path = tables / f"{name}.csv"
        if not path.exists():
            self.line(False, f"{name}: table file missing")
            return
        got_rows = rcsv(path)
        got = {}
        for r in got_rows:
            got[tuple(r[k] for k in keys)] = r
        exp = {tuple(str(x) for x in k): v for k, v in expected.items()}
        self.line(set(got) == set(exp), f"{name}: row keys ({len(exp)} expected, {len(got)} in table)")
        for k in sorted(exp):
            if k not in got:
                continue
            for col, val in exp[k].items():
                if col not in got[k]:
                    self.line(False, f"{name}{list(k)}.{col}: column missing")
                    continue
                self.same(f"{name}{list(k)}.{col}", val, got[k][col])
        if got_rows:
            extra = set(got_rows[0]) - set(keys) - set(next(iter(exp.values()), {}))
            self.line(not extra, f"{name}: no columns beyond the re-derived ones ({sorted(extra)})")


# ------------------------------------------------------------------ main re-derivation
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--tables")
    ap.add_argument("--erase-user-dir")
    ap.add_argument("--erase-tenant-dir")
    ap.add_argument("--quiet", action="store_true", help="print failures and the summary only")
    a = ap.parse_args(argv)
    run = Path(a.run_dir).resolve()
    T = Path(a.tables) if a.tables else run / "scores" / "analysis"
    er_dirs = {}
    for cond, given in (("user", a.erase_user_dir), ("tenant", a.erase_tenant_dir)):
        beside, inside = run.parent / (run.name + "_erase_" + cond), run / ("erase_" + cond)
        er_dirs[cond] = Path(given) if given else (beside if beside.exists() or not inside.exists() else inside)
    C = Checker(a.quiet)
    sc = run / "scores"
    S = {arm: rcsv(sc / f"{arm}.csv") for arm in SCORE_ARMS if (sc / f"{arm}.csv").exists()}
    V = json.loads((T / "verdicts.json").read_text(encoding="utf-8"))

    # P0
    p0 = {}
    for arm in ("p0_det", "p0_real", "consistency_det", "consistency_real"):
        if (sc / f"p0_{arm}.csv").exists():
            p0.update(p0_table(arm, rcsv(sc / f"p0_{arm}.csv")))
    C.table(T, "p0", ["arm", "quantity"], p0)
    cdet = p0.get(("p0_det", "c"), {}).get("p")
    creal = p0.get(("p0_real", "c"), {}).get("p")
    dk, dn = p0.get(("p0_det", "c"), {}).get("k"), p0.get(("p0_det", "c"), {}).get("n")
    rk, rn = p0.get(("p0_real", "c"), {}).get("k"), p0.get(("p0_real", "c"), {}).get("n")
    cq = Q(dk, dn) if dn else None                       # exact c_det
    void = cq is None or cq < Q(str(K.P0_C_DET_MIN))
    semonly = not rn or Q(rk, rn) < Q(str(K.P0_C_REAL_MIN))
    thrq = None if cq is None else Q(str(K.P1_FACTOR)) * cq
    C.same("verdict P0.m_det_void", void, "1" if V["m_det_void"] else "0")
    C.same("verdict P0.m_real_or_sem_only", semonly, "1" if V["P0"]["m_real_or_sem_only"] else "0")
    C.same("verdict P0.gate", "missing" if cdet is None else ("fail" if void else "pass"), V["P0"]["gate"])
    C.same("verdict P0.c_det", cdet, "" if V["P0"]["c_det"] is None else str(V["P0"]["c_det"]))
    C.same("verdict P0.c_real", creal, "" if V["P0"]["c_real"] is None else str(V["P0"]["c_real"]))

    # P1
    if "main" in S:
        main_rows = S["main"]
        st_tab = strata("main", main_rows)
        C.table(T, "p1_strata", ["arm", "tier", "stratum", "split"], st_tab)
        C.table(T, "p1_attribution", ["arm", "tier", "stratum", "split", "kind", "value"], attribution("main", main_rows))
        thr = None if cdet is None else K.P1_FACTOR * cdet

        def orx(tier, st, split=""):
            row = st_tab.get(("main", tier, st, split))
            return [row[f"or_exact_{s}"] for s in SUF] if row else [None, 0, None, None, None]

        def at_least(p):
            return None if (thrq is None or not p[1]) else Q(p[0], p[1]) >= thrq

        bm = rcsv(sc / "bytes_main.csv") if (sc / "bytes_main.csv").exists() else []

        def stored(tier, st=None, keep=None):
            xs = [int(r["record_bytes"]) + int(r["content_blob_bytes"]) for r in bm
                  if r["tier"] == tier and (st is None or r["stratum"] == st) and (keep is None or r["request_id"] in keep)]
            return (Q(sum(xs), len(xs)) if xs else None), len(xs)

        rule, ladder, minimal, not_eval = {}, {}, {}, []
        for st in STRATA:
            # A11 (D2): a tool stratum is judged on the requests that called a tool at capture, and is not
            # evaluable with fewer than P1_TOOL_MIN_CALLED of them
            is_tool = st in TOOL
            sp = "called=1" if is_tool else ""
            keep = {r["request_id"] for r in main_rows if r["stratum"] == st and r["tool_called_capture"] == "1"} \
                if is_tool else None
            n_req = len({r["request_id"] for r in main_rows if r["stratum"] == st})
            ev = (not is_tool) or len(keep) >= K.P1_TOOL_MIN_CALLED
            if not ev:
                not_eval.append(st)
            ok_tiers, no_bytes = [], False
            for tier in TESTED:
                p = orx(tier, st, sp)
                reach = at_least(p) if ev else None
                b, bn = stored(tier, st, keep)
                ladder[(st, tier)] = dict(zip(["or_exact_" + s for s in SUF], p), elements=set_text(TIER_SET[tier]),
                                          evaluated_on=sp or "all",
                                          threshold=thr, reaches=reach, stored_bytes_mean=None if b is None else float(b),
                                          bytes_n=bn)
                if reach and tier != "t0u":
                    if b is None:
                        no_bytes = True
                    else:
                        ok_tiers.append((b, TESTED.index(tier), tier))
            p = orx("t0u", st, sp)
            holds = at_least(p) if ev else None
            if holds is None:
                mr = None
            elif holds:
                mr = "t0u"
            elif no_bytes or not ok_tiers:
                mr = None
            else:
                mr = sorted(ok_tiers)[0][2]
            minimal[st] = mr
            fails = [r["first_failing_element"] for r in main_rows if r["tier"] == "t0u" and r["stratum"] == st
                     and r["pr"] == "0" and (keep is None or r["request_id"] in keep)]
            top = ""
            if fails:
                cnt = {}
                for f in fails:
                    cnt[f] = cnt.get(f, 0) + 1
                top = sorted(cnt.items(), key=lambda kv: (-kv[1], fails.index(kv[0])))[0][0]
            mb = stored(mr, st, keep)[0] if mr else None
            nc = orx("t0u", st, "called=0") if is_tool else ["", "", "", "", ""]
            rule[(st,)] = dict({"t0u_or_exact_" + s: p[i] for i, s in enumerate(SUF)},
                               **{"not_called_t0u_or_exact_" + s: nc[i] for i, s in enumerate(SUF)},
                               evaluated_on=sp or "all", n_requests=n_req, n_tool_called=len(keep) if is_tool else "",
                               evaluable=ev, c_det=cdet, threshold=thr,
                               holds=holds, minimal_tier=mr or "", minimal_elements=set_text(TIER_SET[mr]) if mr else "",
                               element_named=adds(mr), minimal_stored_bytes_mean=None if mb is None else float(mb),
                               t0u_top_failing_element=top)
            C.same(f"verdict P1.{st}.holds", holds, {True: "1", False: "0", None: ""}[V["P1"]["strata"][st]["holds"]])
            C.same(f"verdict P1.{st}.minimal_tier", mr or "", V["P1"]["strata"][st]["minimal_tier"] or "")
            C.same(f"verdict P1.{st}.evaluable", ev, "1" if V["P1"]["strata"][st]["evaluable"] else "0")
        C.table(T, "p1_ladder", ["stratum", "tier"], ladder)
        C.table(T, "p1_rule", ["stratum"], rule)
        have = [st for st in STRATA if minimal[st]]
        sets = [TIER_SET[minimal[st]] for st in have]
        if not sets:
            union = None
        elif "all" in sets:
            union = "all"
        else:
            got = set(x for s in sets for x in s)
            union = [x for x in K.CONTENT_ELEMENTS if x in got]
        utier = None
        for tier in TESTED:
            s = TIER_SET[tier]
            if union is not None and ((s == "all") == (union == "all")) and (s == "all" or set(s) == set(union)):
                utier = tier
                break
        head = {"union_elements": set_text(union), "union_tier": utier or "",
                "strata_with_minimal": ";".join(have),
                "strata_without_minimal": ";".join(s for s in STRATA if s not in have and s not in not_eval),
                "strata_not_evaluable": ";".join(not_eval),
                "union_stored_bytes_mean": None, "union_record_plus_plain_bytes_mean": None, "t2_bytes_mean": None,
                "union_over_t2": None, "n_requests": None}
        u = [r for r in bm if r["tier"] == utier]
        t2 = [r for r in bm if r["tier"] == "t2"]
        if utier and u and t2:
            us = sum(int(r["record_bytes"]) + int(r["content_blob_bytes"]) for r in u) / len(u)
            t2s = sum(int(r["record_bytes"]) + int(r["content_blob_bytes"]) for r in t2) / len(t2)
            head.update(union_stored_bytes_mean=us, t2_bytes_mean=t2s, union_over_t2=us / t2s, n_requests=len(u),
                        union_record_plus_plain_bytes_mean=sum(int(r["record_bytes"]) + int(r["content_plain_bytes"])
                                                               for r in u) / len(u))
        C.table(T, "p1_headline", ["union_elements"], {(set_text(union),): {k: v for k, v in head.items()
                                                                              if k != "union_elements"}})
        dec, allok = {}, True
        for st in SINGLE:
            row = st_tab.get(("main", "t0u", st, ""))
            prp = row["pr_p"] if row else None
            orp = row["or_exact_p"] if row else None
            prod = prp * cdet if (prp is not None and cdet is not None) else None
            diff = orp - prod if (prod is not None and orp is not None) else None
            ok = None if diff is None else abs(Q(row["or_exact_k"], row["or_exact_n"]) - Q(row["pr_k"], row["pr_n"]) * cq) <= Q(str(K.P1_DECOMP_TOLERANCE))
            allok = allok and bool(ok)
            sr = [r for r in main_rows if r["tier"] == "t0u" and r["stratum"] == st]
            dec[(st,)] = {"pr_p": prp, "or_exact_p": orp, "c_det": cdet, "pr_times_c_det": prod, "diff": diff,
                          "tolerance": K.P1_DECOMP_TOLERANCE, "within": ok,
                          "single_call_rows": len([r for r in sr if r["n_calls_capture"] == "1"]), "rows": len(sr)}
        C.table(T, "p1_decomposition", ["stratum"], dec)
        C.same("verdict P1.decomposition_presented", (not void) and allok, "1" if V["P1"]["decomposition_presented"] else "0")
        C.same("verdict P1.status", "void" if void else "evaluated", V["P1"]["status"])
        t12 = {}
        for t in ("t1", "t2"):
            row = st_tab.get(("main", t, "all", ""))
            k_, n_ = (row["or_exact_k"], row["or_exact_n"]) if row else (None, 0)
            mp = row["or_exact_p"] if row else None
            d = None if (mp is None or cdet is None) else mp - cdet
            flag = None if d is None else abs(Q(k_, n_) - cq) > Q(str(K.T1_C_DIFF_FLAG))
            t12[(t,)] = {"reported_output_reproduction": cdet, "label": "c from P0 (T1 and T2 rebuild the stored prompt)",
                         "measured_or_exact_k": k_, "measured_or_exact_n": n_, "measured_or_exact_p": mp,
                         "diff": d, "flag_threshold": K.T1_C_DIFF_FLAG, "flagged": flag}
        C.table(T, "p1_t1t2", ["tier"], t12)

    # P2
    bm = rcsv(sc / "bytes_main.csv") if (sc / "bytes_main.csv").exists() else []
    b2 = bytes_tab("main", bm)
    C.table(T, "p2_bytes", ["arm", "tier", "quantity"], b2)
    chain = {}
    for t in ("t0", "t0u", "t1", "t2"):
        f = run / "ledger" / "main" / t / "ingest_cost.json"
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            sec = d["t_end"] - d["t_start"]
            chain[(t,)] = {"n_appends": d["n_appends"], "seconds": sec,
                           "ms_per_append": sec * 1000.0 / d["n_appends"] if d["n_appends"] else None,
                           "commitment_bytes": d["commitment_bytes"], "merkle_every": d["merkle_every"],
                           "commitments_per_million": 1000000.0 / d["merkle_every"],
                           "commitment_bytes_per_million": 1000000.0 * d["commitment_bytes"] / d["merkle_every"]}
    C.table(T, "p2_chain", ["tier"], chain)
    sb = json.loads((sc / "stores_bytes.json").read_text(encoding="utf-8")) if (sc / "stores_bytes.json").exists() else {}
    C.table(T, "p2_stores", ["store"], {(k,): {"bytes": v} for k, v in sb.items()})
    t0mean = b2.get(("main", "t0", "record_bytes"), {}).get("mean")
    C.same("verdict P2.t0_mean_bytes", t0mean, "" if V["P2"]["t0_mean_bytes"] is None else str(V["P2"]["t0_mean_bytes"]))
    # A10 D1: both sizes of T0 at most 4,096 on average; a size above decides alone, a missing one blocks
    t0r = [r for r in bm if r["tier"] == "t0"]
    j = [int(r["record_bytes"]) for r in t0r]
    o = [int(r["otlp_proto_bytes"]) for r in t0r if r.get("otlp_proto_bytes", "") != ""]
    jok = None if not j else Q(sum(j), len(j)) <= K.P2_T0_MEAN_MAX_BYTES
    ook = (Q(sum(o), len(o)) <= K.P2_T0_MEAN_MAX_BYTES) if (t0r and len(o) == len(t0r)) else None
    want2 = None if jok is None else (False if (jok is False or ook is False) else (None if ook is None else True))
    C.same("verdict P2.holds", want2, {True: "1", False: "0", None: ""}[V["P2"]["holds"]])
    C.same("verdict P2.t0_otlp_mean_bytes", b2.get(("main", "t0", "otlp_proto_bytes"), {}).get("mean"),
           "" if V["P2"]["t0_otlp_mean_bytes"] is None else str(V["P2"]["t0_otlp_mean_bytes"]))

    # P3
    pre = {(r["request_id"], r["tier"]): r for r in S.get("main", [])}
    paired, gen, erased_t, tiers_t, cond_t, status = {}, {}, {}, {}, {}, {}
    for cond in ("user", "tenant"):
        d = er_dirs[cond]
        if not ((d / "erasure.json").exists() and (d / "scores" / "p3.csv").exists()
                and (d / "scores" / f"p3_{cond}.csv").exists()):
            status[cond] = "missing"
            continue
        er = json.loads((d / "erasure.json").read_text(encoding="utf-8"))
        gone = set(er["request_ids"])
        p3 = rcsv(d / "scores" / "p3.csv")
        g = rcsv(d / "scores" / f"p3_{cond}.csv")
        good = True
        for arm, rows in (("p3", p3), ("p3_" + cond, g)):
            surv = [r for r in rows if r["request_id"] not in gone]
            for t in tsort(set(r["tier"] for r in surv)):
                ts = [r for r in surv if r["tier"] == t]
                for m in ("pr", "or_exact"):
                    unp = len([r for r in ts if (r["request_id"], t) not in pre])
                    chg = len([r for r in ts if (r["request_id"], t) in pre and pre[(r["request_id"], t)][m] != r[m]])
                    paired[(cond, arm, t, m)] = {"n_survivors": len(ts), "n_unchanged": len(ts) - chg - unp,
                                                 "n_changed": chg, "n_unpaired": unp}
                    good = good and chg == 0 and unp == 0
        gs = [r for r in g if r["request_id"] not in gone]
        for m in ("paired_pr_equal", "paired_or_equal"):
            gen[(cond, m)] = dict(zip(SUF, binary(gs, m)))
        in_gen = len([r for r in g if r["request_id"] in gone])
        good = good and len(gs) > 0 and in_gen == 0
        status[cond] = "pass" if good else "fail"
        ers = [r for r in p3 if r["request_id"] in gone]
        for t in tsort(set(r["tier"] for r in ers)):
            ts = [r for r in ers if r["tier"] == t]
            erased_t[(cond, t)] = dict(pk("pr", binary(ts, "pr")), n_rows=len(ts),
                                       decision_path_completeness_mean=avg(r["decision_path_completeness"] for r in ts))
        for t, x in er["per_tier"].items():
            tiers_t[(cond, t)] = {k: x.get(k) for k in ("records_touched", "records_redacted", "records_removed",
                                                         "record_bytes_removed", "content_refs", "content_bytes_removed",
                                                         "content_bytes_kept_shared", "record_content_bytes_readable_after")}
        ra = er.get("readability_after") or {}
        cond_t[(cond,)] = {
            "n_requests": er["n_requests"], "n_requests_in_arm": er["n_requests_in_arm"],
            "seconds": er["t_end"] - er["t_start"],
            **{"seconds_" + x: ((er.get("phases") or {})[x]["t_end"] - (er.get("phases") or {})[x]["t_start"])
               if x in (er.get("phases") or {}) else None
               for x in ("scan_surviving_refs", "records_and_content", "other_arms_blobs", "key_destruction",
                         "workload_redaction", "ledger_tombstones")},
            "n_ledgers": len(er["ledgers"]),
            "ledgers_verify_ok": len([1 for x in er["ledgers"].values() if x.get("verify_ok")]),
            "key_destroyed": bool(er["key_destroyed"]), "readability_sampled": ra.get("sampled"),
            "readability_ok": (ra.get("statuses") or {}).get("ok", 0) if ra else None,
            "metadata_records_removed": sum(x.get("records_removed", 0) for x in er["per_tier"].values()),
            "unique_blob_bytes_deleted": er.get("unique_blob_bytes_deleted"),
            "other_arms_blobs_removed": er["other_arms"]["blobs_removed"],
            "other_arms_content_bytes_removed": er["other_arms"]["content_bytes_removed"],
            "erased_in_generation_arm": in_gen}
    C.table(T, "p3_paired", ["condition", "arm", "tier", "metric"], paired)
    C.table(T, "p3_generation", ["condition", "metric"], gen)
    C.table(T, "p3_erased", ["condition", "tier"], erased_t)
    C.table(T, "p3_tiers", ["condition", "tier"], tiers_t)
    C.table(T, "p3_conditions", ["condition"], cond_t)
    text = {}
    for t in tsort(set(r["tier"] for r in bm)):
        ts = [r for r in bm if r["tier"] == t]
        s4 = {c: sum(int(r[c]) for r in ts) for c in ("record_free_text_bytes", "record_ident_num_bytes",
                                                       "content_free_text_bytes", "content_ident_num_bytes")}
        tot = sum(s4.values())
        text[(t,)] = dict(s4, free_text_share=(s4["record_free_text_bytes"] + s4["content_free_text_bytes"]) / tot if tot else None)
    C.table(T, "p3_text_share", ["tier"], text)
    if "main" in S:
        st3 = list(status.values())
        overall = "missing" if "missing" in st3 else ("pass" if all(x == "pass" for x in st3) else "fail")
        C.same("verdict P3.status", "void" if void else overall, V["P3"]["status"])

    # P4
    if "p4" in S:
        C.table(T, "p4_strata", ["arm", "tier", "stratum", "split"], strata("p4", S["p4"]))
        C.table(T, "p4_attribution", ["arm", "tier", "stratum", "split", "kind", "value"], attribution("p4", S["p4"]))
    bp4 = rcsv(sc / "bytes_p4.csv") if (sc / "bytes_p4.csv").exists() else []
    C.table(T, "p4_bytes", ["arm", "tier", "quantity"], bytes_tab("p4", bp4))

    # P5, P5b
    for name, spec, attr_arms in (("p5", P5, sorted(set(x[0] for x in P5))), ("p5b", P5B, ["r_conc", "r_conc_real", "r_seed"])):
        exp = {}
        for arm, tier, barm, btier in spec:
            if arm in S and barm in S:
                exp.update(gaps(arm, tier, S[arm], barm, btier, S[barm], semonly and arm in REAL))
        C.table(T, f"{name}_gaps", ["arm", "tier", "baseline_arm", "baseline_tier", "stratum", "split"], exp)
        att = {}
        for arm in attr_arms:
            if arm in S:
                att.update(attribution(arm, S[arm]))
        C.table(T, f"{name}_attribution", ["arm", "tier", "stratum", "split", "kind", "value"], att)
    thr = None if cdet is None else K.P1_FACTOR * cdet
    # A10 D2: each model's R-conc against 0.9 x that model's own c
    own = {"r_conc": (cdet, cq, "c_det"),
           "r_conc_real": (creal, Q(rk, rn) if rn else None, "c_real")}
    # A11 (D5): evaluated on T1; attribution decided by the same model's one-at-a-time reference on T1.
    # A12 (D1): and by the order control (scores/order_control_<arm>.csv, equal first-call prompts only)
    # and, for M-real, the reference with prefix caching off. Batching only if all of them reach 0.9 x c.
    refs = {"r_conc": "seqref", "r_conc_real": "seqref_real"}
    cache = {"r_conc_real": "seqref_real_nopc"}
    n_batching = n_trig = 0
    scope, trig, evaluated = {}, False, False
    for arm in ("r_conc", "r_conc_real"):
        cm, cmq, basis = own[arm]
        tm = None if cm is None else K.P1_FACTOR * cm
        tmq = None if cmq is None else Q(str(K.P1_FACTOR)) * cmq
        t = "t1"
        p = binary([r for r in S.get(arm, []) if r["tier"] == t], "or_exact")
        rp_ = binary([r for r in S.get(refs[arm], []) if r["tier"] == t], "or_exact")
        sup = arm in REAL and semonly
        below = None if (sup or tmq is None or not p[1]) else Q(p[0], p[1]) < tmq
        ocf = sc / f"order_control_{arm}.csv"
        ocr = [r for r in (rcsv(ocf) if ocf.exists() else []) if r["tier"] == t]
        oc_ = binary([r for r in ocr if r["prompt_equal"] == "1"], "output_equal")
        ncarm = cache.get(arm, "")
        nc_ = binary([r for r in S.get(ncarm, []) if r["tier"] == t], "or_exact") if ncarm else None

        def reaches(x):
            return None if (sup or tmq is None or x is None or not x[1]) else Q(x[0], x[1]) >= tmq
        reach, oreach = reaches(rp_), reaches(oc_)
        nreach = reaches(nc_) if ncarm else None
        conds = [reach, oreach] + ([nreach] if ncarm else [])
        trig = trig or bool(below)
        evaluated = evaluated or below is not None
        if not below:
            att = ""
        elif False in conds:
            att = "not_attributed"
        elif None in conds:
            att = "not_evaluable"
        else:
            att = "batching"
        n_trig += bool(below)
        n_batching += att == "batching"
        scope[(arm, t)] = dict(pk("or_exact", None if sup else p), threshold=tm, threshold_basis=basis,
                               below=below, suppressed="c_real < 0.90 (P0)" if sup else "", reference_arm=refs[arm],
                               **pk("reference_or_exact", None if sup else rp_), reference_reaches=reach,
                               **pk("order_control", None if sup else oc_),
                               order_control_excluded=len([r for r in ocr if r["prompt_equal"] != "1"]),
                               order_control_reaches=oreach, cache_control_arm=ncarm,
                               **pk("cache_control_or_exact", None if (sup or not ncarm) else nc_),
                               cache_control_reaches=nreach, attribution=att)
        C.same(f"verdict P5b.attribution.{arm}", att, V["P5b"]["attribution"][arm])
    C.table(T, "p5b_scope", ["arm", "tier"], scope)
    # A12 (D1): "one-at-a-time or" is in the scope only when every triggered arm is attributed to batching
    want_scope = ""
    if not void and thr is not None and trig:
        want_scope = ("one-at-a-time or batch-invariant capture" if n_batching == n_trig
                      else "batch-invariant capture")
    C.same("verdict P5b.scope_text", want_scope, V["P5b"].get("scope_text", ""))
    sent5b = V["P5b"]["sentence"]
    C.line(("one-at-a-time or" in sent5b) == (want_scope.startswith("one-at-a-time")),
           "verdict P5b.sentence: says 'one-at-a-time or' only when every triggered arm is attributed to batching")
    if not void and thr is not None:
        C.line(("triggered, attributed to batching" in sent5b) == (n_batching > 0),
               "verdict P5b.sentence: attributes to batching only when the re-derived attribution does")
    want = "void" if void else ("not_evaluable" if thr is None else
                                ("triggered" if trig else ("not_triggered" if evaluated else "not_evaluable")))
    C.same("verdict P5b.scope_rule", want, V["P5b"]["scope_rule"])

    # P6
    f6 = run / "inject" / "p6_summary.json"
    p6 = {}
    if f6.exists():
        d = json.loads(f6.read_text(encoding="utf-8"))
        items = [("all", d["detected"], d["n"])] + [(k, x["detected"], x["n"]) for k, x in sorted(d["by_kind"].items())]
        for kind, det, n in items:
            pp = prop(det, n)
            p6[(kind,)] = {"detected": det, "n": n, "p": pp[2], "lo": pp[3], "hi": pp[4]}
        st6 = "void" if void else ("pass" if d["detected"] == d["n"] == K.P6_MUTATIONS else "fail")
        C.same("verdict P6.status", st6, V["P6"]["status"])
    C.table(T, "p6", ["kind"], p6)

    # M-real
    if "main_real" in S:
        C.table(T, "m_real_strata", ["arm", "tier", "stratum", "split"], strata("main_real", S["main_real"], semonly))
        C.table(T, "m_real_attribution", ["arm", "tier", "stratum", "split", "kind", "value"],
                attribution("main_real", S["main_real"]))
        C.same("verdict M-real.status", "or_sem_only" if semonly else "evaluated", V["M-real"]["status"])
        mr_tab = strata("main_real", S["main_real"], semonly)
        split_exp = {}
        for st in TOOL:
            srows = [r for r in S["main_real"] if r["stratum"] == st]
            if not srows:
                continue
            n_req = len({r["request_id"] for r in srows})
            n_called = len({r["request_id"] for r in srows if r["tool_called_capture"] == "1"})
            for tier in TESTED:
                for sp in ("called=1", "called=0"):
                    row = mr_tab.get(("main_real", tier, st, sp))
                    vals = [None] * 5 if (row is None or semonly) else [row["or_exact_" + x] for x in SUF]
                    split_exp[(st, tier, sp)] = dict({"or_exact_" + x: vals[i] for i, x in enumerate(SUF)},
                                                     n_requests=n_req, n_tool_called=n_called,
                                                     evaluable=n_called >= K.P1_TOOL_MIN_CALLED,
                                                     suppressed="or_exact: c_real < 0.90 (P0)" if semonly else "")
        C.table(T, "m_real_tool_split", ["stratum", "tier", "split"], split_exp)

    # random pairs
    rp = {}
    for arm in ("main", "main_real"):
        f = sc / f"random_pairs_{arm}.csv"
        if not f.exists():
            continue
        rows = rcsv(f)
        for st in ["all"] + STRATA:
            g = rows if st == "all" else [r for r in rows if r["stratum"] == st]
            if g:
                for t in TH:
                    rp[(arm, st, f"{t:.6f}")] = dict(zip(SUF, prop(len([r for r in g if float(r["cos"]) >= t]), len(g))))
    C.table(T, "random_pairs", ["arm", "stratum", "threshold"], rp)

    # shares
    sh = {}
    for f in sorted((run / "replay").glob("*/_*.shares.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                e = json.loads(line)
                cur = sh.setdefault((e["to"], e["from"]), {"n_calls": 0, "ids": set()})
                cur["n_calls"] += 1
                cur["ids"].add(e["request_id"])
    C.table(T, "shares", ["to", "from"], {k: {"n_calls": v["n_calls"], "n_requests": len(v["ids"])} for k, v in sh.items()})

    # report.txt states every sentence in verdicts.json
    report = (T / "report.txt").read_text(encoding="utf-8") if (T / "report.txt").exists() else ""
    sentences = []

    def walk(x, path):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("sentence", "sentences") and isinstance(v, str):
                    sentences.append((path + "." + k, v))
                elif k == "sentences" and isinstance(v, dict):
                    sentences.extend((f"{path}.sentences.{kk}", vv) for kk, vv in v.items())
                else:
                    walk(v, f"{path}.{k}")
    walk(V, "verdicts")
    for label, s in sentences:
        C.line(s in report, f"report.txt states {label}")

    print()
    if C.fail:
        print(f"{len(C.fail)} of {C.n} CHECKS FAILED")
        raise SystemExit(1)
    print(f"ALL {C.n} CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
