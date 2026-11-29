"""Pre-flight validation for the lineage experiment. Run before any GPU is used.

    python3 validate_all.py --section static     # no pipeline run; seconds
    python3 validate_all.py --section mock       # the tiny pipeline end to end on the mock engine, in a temp dir
    python3 validate_all.py --section all

The rule it enforces (DESIGN.md section 3, PREREGISTRATION section 6): if this prints
`ALL N CHECKS PASSED`, the harness, the pre-registered analysis and the re-derivation agree
with the frozen plan on everything that can be checked without a GPU. Any failure blocks the
GPU run. Every run directory goes under the system temp dir, never the repository.
"""
from __future__ import annotations

import argparse
import ast
import csv
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# The plan is prereg/PREREGISTRATION.md in this repository.
PLAN = HERE / "prereg" / "PREREGISTRATION.md"
EM_DASH = chr(0x2014)
FAILURES: list[str] = []
COUNT = [0]
# The source and documentation scans (syntax, em dashes, privacy patterns) cover the harness and
# its documents. They skip caches and the directories that hold the frozen plan, run data and
# the outputs of analyses of run data, which are published unchanged.
SKIP_DIRS = {"runs", ".pytest_cache", "__pycache__", ".git", "prereg", "results", "audit", "out"}
TEXT_SUFFIXES = {".py", ".md", ".txt", ".json", ".jsonl", ".ini", ".go", ".mod", ".sum", ".yaml", ".yml", ".toml",
                 ".cfg", ".sh"}


def check(name: str, ok: bool, detail: str = "") -> bool:
    COUNT[0] += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)
    return bool(ok)


def harness_files(suffixes=None):
    for p in sorted(HERE.rglob("*")):
        if any(part in SKIP_DIRS for part in p.relative_to(HERE).parts) or not p.is_file():
            continue
        if suffixes is None or p.suffix in suffixes:
            yield p


def rel(p: Path) -> str:
    return p.relative_to(HERE).as_posix()


# ================================================================== static
def plan_text() -> str:
    return PLAN.read_text(encoding="utf-8")


def plan_number(text: str, pattern: str):
    m = re.search(pattern, text, flags=re.S)
    if not m:
        return None
    vals = [g.replace(",", "") for g in m.groups()]
    return [float(v) if "." in v else int(v) for v in vals]


def docstring_ids(tree) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                ids.add(id(first.value))
    return ids


def raw_references(path: Path) -> list[str]:
    """Ways a module could reach raw/: a .raw(...)/.raw_done(...) path, a string naming raw/,
    a call to the ground-truth span view, or a non-constant import from the capture module."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = docstring_ids(tree)
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ("raw", "raw_done"):
            bad.append(f"line {node.lineno}: .{node.attr}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            v = node.value
            if v == "raw" or v.startswith("raw/") or "/raw/" in v or v.endswith("/raw"):
                bad.append(f"line {node.lineno}: string {v!r}")
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
            if name in ("view_from_spans", "capture_truth", "capture_spans"):
                bad.append(f"line {node.lineno}: call {name}()")
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(("shim.capture", "analysis")):
            for a in node.names:
                if not a.name.isupper():
                    bad.append(f"line {node.lineno}: imports {a.name} from {node.module}")
    return bad


def entrypoint_calls(app: Path) -> dict[str, dict[str, int]]:
    tree = ast.parse(app.read_text(encoding="utf-8"))
    out = {}
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        is_ep = any((isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr == "local_entrypoint")
                    or (isinstance(d, ast.Attribute) and d.attr == "local_entrypoint") for d in node.decorator_list)
        if not is_ep:
            continue
        c = {"spawn": 0, "remote": 0}
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                if sub.func.attr == "spawn":
                    c["spawn"] += 1
                elif sub.func.attr in ("remote", "remote_gen", "map", "starmap", "for_each"):
                    c["remote"] += 1
        out[node.name] = c
    return out


# SHA-256 of lower-case tokens that must never appear in source or docs. Stored as digests so
# that this file does not contain the tokens. The set is empty in the public release: the
# repository carries its author's name (LICENSE, CITATION.cff, the Go module path).
DENY_TOKEN_SHA256: set[str] = set()


def name_token_hits(text: str) -> list[str]:
    hits = []
    for tok in set(re.findall(r"[a-z]{4,}", text.lower())):
        if hashlib.sha256(tok.encode()).hexdigest() in DENY_TOKEN_SHA256:
            hits.append(f"token sha256 {hashlib.sha256(tok.encode()).hexdigest()[:12]}")
    return hits


PRIVACY_PATTERNS = [
    (re.compile(r"/home/[A-Za-z0-9_.-]+"), "home path"),
    (re.compile(r"/Users/[A-Za-z0-9_.-]+"), "home path"),
    (re.compile(r"[A-Za-z]:\\\\?Users\\\\?[A-Za-z0-9_.-]+"), "home path"),
    (re.compile(r"modal\.com/apps/[A-Za-z0-9_-]+"), "Modal workspace URL"),
    (re.compile(r"\b(?:ac|ws|wk)-[A-Za-z0-9]{10,}\b"), "workspace id"),
    (re.compile(r"\b\d{4}-\d{4}-\d{4}-\d{3}[\dX]\b"), "ORCID"),
    (re.compile(r"[A-Za-z0-9._%+-]+@(?!example\.)[A-Za-z0-9-]+\.[A-Za-z]{2,}"), "e-mail address"),
]


def privacy_hits(text: str) -> list[str]:
    hits = [f"{label} {m.group(0)!r}" for pat, label in PRIVACY_PATTERNS for m in pat.finditer(text)]
    home = str(Path.home())
    if home not in ("/", "/root") and home in text:
        hits.append("the current home directory")
    return hits + name_token_hits(text)


def threshold_checks(text: str, K) -> list[tuple[str, bool, object]]:
    """(name, ok, value parsed from the plan) for every constant the plan states as a number."""
    want = [
        ("P0_C_DET_MIN (P0: c_det < 0.99 voids M-det)", r"If `c_det` < (0\.\d+)", lambda v: v[0] == K.P0_C_DET_MIN),
        ("P0_C_REAL_MIN (P0: c_real < 0.90)", r"If `c_real` < (0\.\d+)", lambda v: v[0] == K.P0_C_REAL_MIN),
        ("P1_FACTOR (P1: at least 0.9 x c_det)", r"at least (0\.\d+) × `c_det`", lambda v: v[0] == K.P1_FACTOR),
        ("P1_FACTOR (P5b: below 0.9 x c_det)", r"below (0\.\d+) × `c_det`", lambda v: v[0] == K.P1_FACTOR),
        ("P1_DECOMP_TOLERANCE (P1: within 2 points)", r"PR × `c_det` within (\d+) points",
         lambda v: abs(v[0] / 100 - K.P1_DECOMP_TOLERANCE) < 1e-12),
        ("P2_T0_MEAN_MAX_BYTES (P2: at most 4 KB, read as 4 x 1024)", r"at most (\d+) KB per request",
         lambda v: v[0] * 1024 == K.P2_T0_MEAN_MAX_BYTES),
        ("OR_SEM_COSINE (section 4: cosine at least 0.90)", r"Cosine at least (0\.\d+)", lambda v: v[0] == K.OR_SEM_COSINE),
        ("OR_SEM_COSINE_ALSO (section 4: also at 0.80 and 0.95)", r"Reported also at (0\.\d+) and (0\.\d+)",
         lambda v: tuple(v) == tuple(K.OR_SEM_COSINE_ALSO)),
        ("MAX_TOKENS (section 1: output cap 256)", r"output cap (\d+) tokens", lambda v: v[0] == K.MAX_TOKENS),
        ("LIVE_MUTATION_FRACTION (section 2: 30 % of rows)", r"(\d+) % of rows updated",
         lambda v: abs(v[0] / 100 - K.LIVE_MUTATION_FRACTION) < 1e-12),
        ("CORPUS_DRIFT e10 and CORPUS_DELETE_FRACTION (P5 F-corpus)", r"\*\*F-corpus\*\* \((\d+) % of the slice's passages edited.*?(\d+) % deleted",
         lambda v: abs(v[0] / 100 - K.CORPUS_DRIFT[K.F_CORPUS_LEVEL]) < 1e-12 and abs(v[1] / 100 - K.CORPUS_DELETE_FRACTION) < 1e-12),
        ("CORPUS_DRIFT e05 and e20 (P5: PR also at 5 % and 20 %)", r"PR also computed at (\d+) % and (\d+) %",
         lambda v: abs(v[0] / 100 - K.CORPUS_DRIFT["e05"]) < 1e-12 and abs(v[1] / 100 - K.CORPUS_DRIFT["e20"]) < 1e-12),
        ("P6_MUTATIONS (P6: 1,000 edits)", r"([\d,]+) seeded in-place edits", lambda v: v[0] == K.P6_MUTATIONS),
        ("MERKLE_EVERY (section 1: every 1,000 records)", r"Merkle commitment every ([\d,]+) records", lambda v: v[0] == K.MERKLE_EVERY),
        ("N_MAIN (section 3: N = 4,000)", r"\*\*M-det: N = ([\d,]+)\*\*", lambda v: v[0] == K.N_MAIN),
        ("STRATA sizes (section 3)", r"\*\*plain ([\d,]+)\*\*.*?\*\*retrieval ([\d,]+)\*\*.*?\*\*tool-derivable ([\d,]+)\*\*.*?\*\*tool-live ([\d,]+)\*\*.*?\*\*guardrail ([\d,]+)\*\*",
         lambda v: v == [K.STRATA[s] for s in ("plain", "retrieval", "tool_derivable", "tool_live", "guardrail")]),
        ("S1000 sizes (A5 (1))", r"\((\d+) plain / (\d+) retrieval / (\d+) tool-derivable / (\d+) tool-live / (\d+) guardrail",
         lambda v: v == [K.S1000[s] for s in ("plain", "retrieval", "tool_derivable", "tool_live", "guardrail")]),
        ("P0_N det (P0: 500 per model)", r"(\d+) stratified requests per model", lambda v: v[0] == K.P0_N["det"]),
        ("P0_N real (A7 (4): returns to 500)", r"P0 for M-real returns to (\d+) requests", lambda v: v[0] == K.P0_N["real"]),
        ("USERS_PER_TENANT (section 3)", r"Synthetic user ids: (\d+) per tenant", lambda v: v[0] == K.USERS_PER_TENANT),
        ("TOP_K (section 3)", r"exact index, top (\d+)", lambda v: v[0] == K.TOP_K),
        ("CORPUS_SLICE (section 3)", r"corpus slice of ([\d,]+) passages", lambda v: v[0] == K.CORPUS_SLICE),
        ("R_SEED decoding (P5b)", r"temperature (0\.\d+), top-p (\d\.\d+)",
         lambda v: v[0] == K.R_SEED["temperature"] and v[1] == K.R_SEED["top_p"]),
        ("CONSISTENCY_N (P0 smoke check)", r"carries a (\d+)-request cross-container consistency check",
         lambda v: v[0] == K.CONSISTENCY_N),
    ]
    out = []
    for name, pat, ok in want:
        v = plan_number(text, pat)
        out.append((name, v is not None and ok(v), v))
    return out


def section_static() -> None:
    print("\nSTATIC")
    from common import constants as K
    from common.arms import CAPTURE_ARMS, REPLAY_ARMS, REPLAY_ORDER, SHARE_FROM

    # syntax
    bad = []
    for p in harness_files({".py"}):
        try:
            ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError as e:
            bad.append(f"{rel(p)}: {e}")
    check("every Python file parses", not bad, "; ".join(bad))
    for dep in ("numpy", "cryptography", "pytest"):
        try:
            __import__(dep)
            check(f"dependency {dep} importable", True)
        except ImportError:
            check(f"dependency {dep} importable", False, f"pip install {dep}")

    # invariant 1: replay never imports or opens raw/
    for p in sorted((HERE / "replay").glob("*.py")):
        refs = raw_references(p)
        check(f"invariant 1: {rel(p)} never reaches raw/", not refs, "; ".join(refs))

    # invariant 7: thresholds equal the plan text
    text = plan_text()
    for name, ok, v in threshold_checks(text, K):
        check(f"threshold equals plan: {name}", ok, f"plan {v}")
    m = re.search(r'v2 = v1 plus the sentence "([^"]+)"', text)
    check("TEMPLATE_V2_SENTENCE equals the plan (P5 F-template)", bool(m) and m.group(1) == K.TEMPLATE_V2_SENTENCE,
          m.group(1) if m else "not found")
    m = re.search(r"vLLM (\d+\.\d+\.\d+)", text)
    check("VLLM_VERSION equals the plan (section 1)", bool(m) and m.group(1) == K.VLLM_VERSION)
    check("MAIN_GPU_CLASS H100 and float class L4 (A7 (1), (2))",
          "GPU class for both models: H100" in text and "replayed on L4" in text
          and K.MAIN_GPU_CLASS == "H100" and K.HARDWARE_FLOAT_GPU == "L4")
    check("GENAI_REGISTRY_COMMIT equals the plan (A1)", f"main `{K.GENAI_REGISTRY_COMMIT}`" in text)

    # invariant 4: pins present and equal to the plan
    plan_pins = dict(re.findall(r"`([\w.-]+/[\w.-]+)` @ `([0-9a-f]{40})`", text))
    # the plan also writes one pin as "Org `name` @ `rev`" (section 3: OpenAssistant `oasst1`)
    plan_pins.update({f"{o}/{n}": v for o, n, v in re.findall(r"\b([A-Z][\w-]+) `([\w.-]+)` @ `([0-9a-f]{40})`", text)})
    const_pins = {repo: rev for repo, rev, _ in K.MODELS.values()}
    const_pins.update({repo: rev for repo, rev in K.DATASETS.values()})
    const_pins.update(dict([K.EMBEDDER_RETRIEVAL, K.EMBEDDER_SCORING]))
    check("every pin in the plan is in constants.py with the same revision",
          all(const_pins.get(r) == v for r, v in plan_pins.items()) and len(plan_pins) >= 8,
          f"{len(plan_pins)} plan pins; mismatched: {[r for r, v in plan_pins.items() if const_pins.get(r) != v]}")
    check("every pin in constants.py appears in the plan", all(plan_pins.get(r) == v for r, v in const_pins.items()),
          f"not in plan: {[r for r in const_pins if r not in plan_pins]}")

    # invariant 6: arms map to rules and every rule has an arm
    # A11 (D6): the diagnostic arm seqref_real_nopc maps to a reported quantity of amendment A11, no rule
    rule_re = re.compile(r"\bP[0-6]b?\b|M-real|A5 \(2\)|A11 D6")
    arms = {**{f"capture:{a}": c for a, c in CAPTURE_ARMS.items()}, **{f"replay:{a}": c for a, c in REPLAY_ARMS.items()}}
    unmapped = [a for a, c in arms.items() if not rule_re.search(c.get("rule", ""))]
    check("invariant 6: every arm names a rule of the plan", not unmapped, f"{unmapped}")
    named = set()
    for c in arms.values():
        named |= set(rule_re.findall(c.get("rule", "")))
    need = {"P0", "P1", "P2", "P3", "P4", "P5", "P5b", "P6", "M-real"}
    check("invariant 6: every rule P0 to P6 (and P5b, M-real) has an arm", need <= named, f"missing {sorted(need - named)}")
    check("REPLAY_ORDER arms all exist", all(a in REPLAY_ARMS for a in REPLAY_ORDER))
    check("SHARE_FROM names existing arms", all(k in REPLAY_ARMS and all(x in REPLAY_ARMS for x in v)
                                               for k, v in SHARE_FROM.items()))
    check("every replay arm reads an existing capture arm", all(c["capture"] in CAPTURE_ARMS for c in REPLAY_ARMS.values()))

    from analysis import analyse_lineage as AL
    # invariant 3: layouts, decoding, sizes
    check("invariant 3: every arm's layout is defined", all(c["layout"] in K.LAYOUTS for c in arms.values()))
    conc_off = sorted(a for a, c in CAPTURE_ARMS.items() if not K.LAYOUTS[c["layout"]]["batch_invariant"]
                      and K.LAYOUTS[c["layout"]]["in_flight"] > 1)
    check("invariant 3: only R-conc captures concurrently with batch-invariant mode off", conc_off == ["r_conc", "r_conc_real"],
          f"{conc_off}")
    hot = sorted(a for a, c in CAPTURE_ARMS.items() if c["decoding"]["temperature"] != 0.0)
    check("invariant 3: temperature 0.7 only in R-seed", hot == ["r_seed"] and CAPTURE_ARMS["r_seed"]["decoding"] == K.R_SEED, f"{hot}")
    # "s1000q" is the S1000 request set in ONE_AT_A_TIME_SHARDS shards; the mock section checks the sets are equal
    s1000_like = ("s1000", "s1000q")
    sizes_ok = CAPTURE_ARMS["main"]["subset"] == "all" and REPLAY_ARMS["main"]["subset"] == "all" and all(
        c["subset"] in s1000_like + ("p0_det", "p0_real", "consistency") for a, c in CAPTURE_ARMS.items() if a != "main") and all(
        c["subset"] in s1000_like for a, c in REPLAY_ARMS.items() if a not in ("main", "p3")) and all(
        REPLAY_ARMS[a]["subset"] == CAPTURE_ARMS[REPLAY_ARMS[a]["capture"]]["subset"] for a in REPLAY_ARMS
        if CAPTURE_ARMS[REPLAY_ARMS[a]["capture"]]["subset"] == "s1000q")
    check("invariant 3: arm sizes follow A5 (4,000 for capture and honoured replay, S1000 elsewhere)", sizes_ok)
    check("the one-at-a-time arms read S1000 in ONE_AT_A_TIME_SHARDS shards (capture and replay)",
          K.ONE_AT_A_TIME_SHARDS == 4 and all(CAPTURE_ARMS[a]["subset"] == REPLAY_ARMS[a]["subset"] == "s1000q"
                                              for a in ("r_seed", "seqref", "seqref_real")))
    sq = CAPTURE_ARMS.get("seqref_real", {})
    check("A10 D2: seqref_real captures M-real on S1000 in layout a (greedy), replayed in layout a",
          sq.get("model") == "real" and sq.get("subset") in ("s1000", "s1000q") and sq.get("layout") == "a"
          and sq.get("decoding") == K.GREEDY and REPLAY_ARMS.get("seqref_real", {}).get("layout") == "a")
    # amendment A11
    from common.arms import default_mode
    dm = sorted(a for a, c in REPLAY_ARMS.items() if default_mode(c["layout"]))
    check("A11 D3: no default-mode arm shares replays, and no arm shares from one",
          not any(a in SHARE_FROM for a in dm) and not any(x in dm for v in SHARE_FROM.values() for x in v), f"{dm}")
    sys.path.insert(0, str(HERE / "modal_app"))
    import plan as _P
    _pl = _P.build_plan()
    bad = [j["id"] for j in _pl.jobs if j["kind"] in ("capture", "replay")
           and default_mode((CAPTURE_ARMS if j["kind"] == "capture" else REPLAY_ARMS)[j["arm"]]["layout"])
           != (j["function"] in ("cap_h100_dflt", "rep_h100_dflt"))]
    check("A11 D3: default-mode arms, and only they, run in the single-use default-mode functions",
          not bad and _P.FUNCTIONS["cap_h100_dflt"]["single_use"] and _P.FUNCTIONS["rep_h100_dflt"]["single_use"], f"{bad}")
    check("A11 D7: P0 groups A, B and C run in single-use functions of their own",
          all(_P.FUNCTIONS[_P.P0_GROUP_FUNCTION[g]]["single_use"] for g in "ABC")
          and len(set(_P.P0_GROUP_FUNCTION.values())) == 3)
    nopc = CAPTURE_ARMS.get("seqref_real_nopc", {})
    check("A11 D6: seqref_real_nopc is M-real, S1000, layout a, prefix caching off, capture and replay",
          nopc.get("model") == "real" and nopc.get("subset") in s1000_like and nopc.get("layout") == "a"
          and nopc.get("engine_flags") == {"prefix_caching": False}
          and REPLAY_ARMS.get("seqref_real_nopc", {}).get("engine_flags") == {"prefix_caching": False})
    check("A11 D2: a tool stratum needs at least 30 requests that called a tool (P1_TOOL_MIN_CALLED)",
          K.P1_TOOL_MIN_CALLED == 30)
    check("A11 D5: P5b is evaluated on T1 against each model's one-at-a-time reference",
          AL.P5B_TIER == "t1" and AL.R_CONC_REFERENCE == {"r_conc": "seqref", "r_conc_real": "seqref_real"})
    check("A11 D8: smoke subsets hold at least 10 requests per stratum", K.SMOKE_MIN_PER_STRATUM == 10)
    check("A10 D2: P5b pairs each R-conc with its own model's sequential reference",
          ("r_conc", "t0u", "seqref", "t0u") in AL.P5B_ARMS and ("r_conc_real", "t0u", "seqref_real", "t0u") in AL.P5B_ARMS
          and AL.R_CONC_MODEL == {"r_conc": "det", "r_conc_real": "real"})
    check("invariant 3: main layout c on H100, F-hardware replays on L4",
          K.MAIN_LAYOUT == "c" and REPLAY_ARMS["f_hardware"]["gpu"] == "L4" and REPLAY_ARMS["f_hardware_real"]["gpu"] == "L4")

    # invariant 5: tier definitions (static part)
    te = K.TIER_ELEMENTS
    check("invariant 5: tier definitions (T0 none, T0u user turn, single-element tiers +v, +p, +t (A10 D3), "
          "cumulative rungs +vp, +vpt, then T1; T2 embedded)",
          te["t0"] == [] and te["t0u"] == ["user_turn"] and te["t0u+v"] == ["user_turn", "prompt_vars"]
          and te["t0u+p"] == ["user_turn", "passages"] and te["t0u+t"] == ["user_turn", "tool_result"]
          and te["t0u+vp"] == ["user_turn", "prompt_vars", "passages"]
          and te["t0u+vpt"] == ["user_turn", "prompt_vars", "passages", "tool_result"]
          and te["t1"] == "all" and te["t2"] == "embedded"
          and K.LADDER == ["t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1"]
          and K.ALL_TIERS == ["t0"] + K.LADDER[:-1] + ["t1", "t2"] and set(te) == set(K.ALL_TIERS))
    from common.arms import REPLAY_ARMS as _RA
    check("A10 D3: main and main_real replay every tier",
          _RA["main"]["tiers"] == K.ALL_TIERS and _RA["main_real"]["tiers"] == K.ALL_TIERS)

    # analysis: one source of thresholds, every rule encoded, reproduce independent and in step
    from analysis import analyse_lineage as AL
    from analysis import reproduce as RP
    for f in ("analysis/analyse_lineage.py", "analysis/reproduce.py", "analysis/stats.py"):
        tree = ast.parse((HERE / f).read_text(encoding="utf-8"))
        lits = sorted({n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and not isinstance(n.value, bool)
                       and isinstance(n.value, (int, float)) and n.value in (0.99, 0.9, 0.02, 0.8, 0.95, 4096)})
        check(f"invariant 7: {f} takes thresholds from constants.py (no literal threshold)", not lits, f"{lits}")
    for fn in ("verdict_p0", "verdict_p1", "verdict_p2", "verdict_p3", "verdict_p4", "verdict_p5", "verdict_p5b",
               "verdict_p6", "verdict_m_real"):
        check(f"analyse_lineage encodes {fn}", callable(getattr(AL, fn, None)))
    check("analyse_lineage reads the score CSV of every replay arm", list(AL.REPLAY_ORDER) == list(REPLAY_ORDER))
    check("reproduce re-derives the same score arms", RP.SCORE_ARMS == list(REPLAY_ORDER))
    check("reproduce and analyse_lineage use the same P5 and P5b pairings", RP.P5 == AL.P5_ARMS and RP.P5B == AL.P5B_ARMS)
    check("reproduce and analyse_lineage use the same strata and single-call strata",
          RP.STRATA == AL.STRATA_ORDER and list(RP.SINGLE) == AL.SINGLE_CALL_STRATA and list(RP.TOOL) == AL.TOOL_STRATA)
    check("reproduce tested tiers and their element sets match LADDER and TIER_ELEMENTS",
          RP.TESTED == K.LADDER and RP.TIER_ORDER == K.ALL_TIERS and all(RP.TIER_SET[r] == te[r] for r in K.LADDER))
    rtree = ast.parse((HERE / "analysis" / "reproduce.py").read_text(encoding="utf-8"))
    rmods = {n.module for n in ast.walk(rtree) if isinstance(n, ast.ImportFrom)} | {
        a.name for n in ast.walk(rtree) if isinstance(n, ast.Import) for a in n.names}
    check("reproduce imports neither analyse_lineage nor stats",
          not any(m and ("analyse_lineage" in m or "stats" in m) for m in rmods), f"{sorted(m for m in rmods if m)}")
    for f in ("analysis/analyse_lineage.py", "analysis/reproduce.py"):
        tree = ast.parse((HERE / f).read_text(encoding="utf-8"))
        mains = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"]
        check(f"{f} main(argv) accepts an argument list (the Modal score stage calls main(['--run-dir', R]))",
              bool(mains) and len(mains[0].args.args) == 1 and len(mains[0].args.defaults) == 1)

    # pipeline drivers produce every input the analysis needs
    for f in ("run_local.py", "modal_app/stages.py"):
        p = HERE / f
        if p.exists():
            check(f"{f} runs analysis.random_pairs (OR-sem chance baseline, section 4)",
                  "random_pairs" in p.read_text(encoding="utf-8"), "see analysis/README.md")
            check(f"{f} runs the Go processor parity stage over every capture shard",
                  "go_parity" in p.read_text(encoding="utf-8"))
    gobin = HERE / "processor" / "go" / "bin" / "lineage-file-linux-amd64"
    check("the static Go binary is present (make -C processor/go static)", gobin.is_file() and gobin.stat().st_size > 0)

    # invariant 7b: detached by construction
    app = HERE / "modal_app" / "app.py"
    if app.exists():
        eps = entrypoint_calls(app)
        check("invariant 7b: app.py has local entrypoints", bool(eps), f"{sorted(eps)}")
        for name, c in sorted(eps.items()):
            if name in ("fetch", "status", "plan"):
                check(f"invariant 7b: entrypoint {name} makes no spawn and at most one remote call",
                      c["spawn"] == 0 and c["remote"] <= 1, f"{c}")
            else:
                check(f"invariant 7b: entrypoint {name} makes exactly one .spawn( and no .remote(",
                      c["spawn"] == 1 and c["remote"] == 0, f"{c}")
        for name in ("smoke", "main", "fetch"):
            check(f"invariant 7b: entrypoint {name} exists", name in eps)

    # no em dashes; no home paths, names or workspace ids
    dashes = [rel(p) for p in harness_files(TEXT_SUFFIXES) if EM_DASH in p.read_text(encoding="utf-8", errors="replace")]
    check("no em dashes in any source or doc file", not dashes, f"{dashes}")
    priv = []
    for p in harness_files(TEXT_SUFFIXES):
        if p.name == "validate_all.py":
            body = p.read_text(encoding="utf-8")
            body = body.split("PRIVACY_PATTERNS = [", 1)[0] + body.split("def privacy_hits", 1)[1]
        else:
            body = p.read_text(encoding="utf-8", errors="replace")
        for h in privacy_hits(body):
            priv.append(f"{rel(p)}: {h}")
    check("no home paths, personal names, e-mail addresses or workspace ids in source or docs", not priv, "; ".join(priv[:8]))

    # golden tier files regenerate byte-identically from the golden input
    try:
        from common.util import canonical_json
        from gateway.otlp import spans_of
        from processor.reference import project
        gold = HERE / "tests" / "golden"
        exports = [json.loads(x) for x in (gold / "input.spans.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        for tier in K.ALL_TIERS:
            got = "".join(canonical_json(project(spans_of(e), tier, "golden", lambda *a: None)) + "\n" for e in exports)
            check(f"golden {tier}.jsonl regenerates byte-identically", got == (gold / f"{tier}.jsonl").read_text(encoding="utf-8"))
    except Exception as exc:          # noqa: BLE001
        check("golden tier files regenerate", False, repr(exc))


# ================================================================== mock
def read_csv(p: Path) -> list[dict]:
    with p.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def run_cmd(args: list[str], env: dict | None = None, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable] + args, cwd=HERE, env=dict(os.environ, **(env or {})),
                          capture_output=True, text=True, timeout=timeout)


def section_mock(keep: bool = False) -> None:
    print("\nMOCK (tiny pipeline on the mock engine; every directory under the system temp dir)")
    from common import constants as K
    from common.arms import CAPTURE_ARMS, REPLAY_ARMS
    base = Path(tempfile.mkdtemp(prefix="lineage_validate_"))
    try:
        _mock_checks(base, K, CAPTURE_ARMS, REPLAY_ARMS)
    except Exception as exc:          # noqa: BLE001  (a crash is a failed check, never a silent pass)
        import traceback
        check("mock section ran to the end", False, f"{exc!r}\n{traceback.format_exc()[-1200:]}")
    finally:
        if keep:
            print(f"  (kept {base})")
        else:
            shutil.rmtree(base, ignore_errors=True)


def _pipeline(run: Path, smoke_k: int | None) -> bool:
    args = ["run_local.py", "--tiny", "--run-dir", str(run)] + (["--smoke-k", str(smoke_k)] if smoke_k else [])
    r = run_cmd(args, timeout=1500)
    label = f"run_local.py --tiny{' --smoke-k ' + str(smoke_k) if smoke_k else ''} completes"
    if not check(label, r.returncode == 0, (r.stderr or r.stdout)[-800:] if r.returncode else ""):
        return False
    from common.arms import RANDOM_PAIR_ARMS
    for arm in RANDOM_PAIR_ARMS:     # written by run_local.py itself
        check(f"run_local.py wrote random_pairs_{arm}.csv", (run / "scores" / f"random_pairs_{arm}.csv").exists())
    return True


def _analyse_and_reproduce(run: Path, label: str) -> dict | None:
    r = run_cmd(["analysis/analyse_lineage.py", "--run-dir", str(run)])
    check(f"{label}: analyse_lineage runs with every input present (exit 0)", r.returncode == 0,
          (r.stdout + r.stderr)[-600:] if r.returncode else "")
    vpath = run / "scores" / "analysis" / "verdicts.json"
    if not vpath.exists():
        check(f"{label}: verdicts.json written", False)
        return None
    r = run_cmd(["analysis/reproduce.py", "--run-dir", str(run), "--quiet"])
    last = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    check(f"{label}: reproduce.py passes ({last})", r.returncode == 0 and last.startswith("ALL ") and last.endswith("CHECKS PASSED"),
          r.stdout[-800:] if r.returncode else "")
    return json.loads(vpath.read_text(encoding="utf-8"))


def _mock_checks(base: Path, K, CAPTURE_ARMS, REPLAY_ARMS) -> None:
    run = base / "tiny"
    if not _pipeline(run, None):
        return
    erased = {c: run.parent / f"{run.name}_erase_{c}" for c in ("user", "tenant")}

    # invariant 2: capture and replay task ids differ on every row
    rows, bad = 0, []
    for root in [run] + list(erased.values()):
        for f in glob.glob(str(root / "replay" / "*" / "*" / "*.jsonl")):
            for r in read_jsonl(Path(f)):
                rows += 1
                if not (r["task_id"] and r["capture_task_id"] and r["task_id"] != r["capture_task_id"]) or \
                        (r.get("generated_by_task") and r["generated_by_task"] == r["capture_task_id"]):
                    bad.append(f"{Path(f).relative_to(root)}:{r['request_id']}")
    check("invariant 2: capture and replay task ids differ on every replay row", rows > 0 and not bad,
          f"{rows} rows; bad {bad[:3]}")

    # invariant 5: T1 and T2 rebuild identical prompts; tier contents
    for arm in ("main", "main_real"):
        by = {}
        for t in ("t1", "t2"):
            by[t] = {(r["request_id"], r["call_index"]): r["prompt_sha256"]
                     for f in sorted((run / "replay" / arm / t).glob("*.jsonl")) for r in read_jsonl(f)}
        check(f"invariant 5: {arm} T1 and T2 rebuild identical prompts", by["t1"] and by["t1"] == by["t2"]
              and all(by["t1"].values()))
    reqs = {r["request_id"]: r for r in read_jsonl(run / "workload" / "requests.jsonl")}
    allowed = {t: set(e) for t, e in K.TIER_ELEMENTS.items() if isinstance(e, list)}
    for tier in K.ALL_TIERS:
        problems, n = [], 0
        for f in sorted((run / "records" / "main" / tier).glob("*.jsonl")):
            for line in f.read_text(encoding="utf-8").splitlines():
                rec = json.loads(line)
                n += 1
                rid = rec["resource"]["lineage.request.id"]
                els = {c["element"] for c in rec.get("content", [])}
                ut = reqs[rid]["user_turn"]
                if tier in allowed:
                    if not els <= allowed[tier]:
                        problems.append(f"{rid} holds {sorted(els - allowed[tier])}")
                    if tier != "t0" and "user_turn" not in els:
                        problems.append(f"{rid} lacks the user turn reference")
                    if len(ut) >= 20 and ut in line:
                        problems.append(f"{rid} embeds the user turn")
                elif tier == "t1":
                    if "user_turn" not in els or "output_messages" not in els or (len(ut) >= 20 and ut in line):
                        problems.append(f"{rid} t1 content {sorted(els)}")
                elif tier == "t2":
                    if els or (len(ut) >= 20 and json.dumps(ut)[1:-1] not in line):
                        problems.append(f"{rid} t2 refs {sorted(els)} or user turn not embedded")
        check(f"invariant 5: tier {tier} holds exactly its content ({n} records)", n > 0 and not problems,
              "; ".join(problems[:3]))

    # invariant 1 (dynamic): replay with raw/ deleted gives the same rows
    noraw = base / "noraw"
    shutil.copytree(run, noraw, ignore=lambda d, names: [x for x in names if Path(d) == run and x in ("raw", "replay", "scores")])
    check("invariant 1: the copy has no raw/", not (noraw / "raw").exists())
    r = run_cmd(["-m", "replay.replay", "--run-dir", str(noraw), "--arm", "main", "--shard", "000"],
                env={"LINEAGE_TASK_ID": "rep-noraw", "MOCK_MODE": "exact", "LINEAGE_GPU_CLASS": "H100"})
    same = r.returncode == 0
    keys = ("request_id", "tier", "call_index", "prompt_sha256", "output_sha256", "status", "pr_record")
    if same:
        for t in K.ALL_TIERS:
            a = [tuple(x[k] for k in keys) for x in read_jsonl(run / "replay" / "main" / t / "000.jsonl")]
            b = [tuple(x[k] for k in keys) for x in read_jsonl(noraw / "replay" / "main" / t / "000.jsonl")]
            same = same and a == b and len(a) > 0
    check("invariant 1: replay with raw/ deleted rebuilds the same prompts and outputs", same, r.stderr[-400:])
    check("invariant 1: replay did not recreate raw/", not (noraw / "raw").exists())
    shutil.rmtree(noraw, ignore_errors=True)

    # stage order: injected changes after capture, replay after injection
    man = run / "inject" / "stores_manifest.json"
    raw_m = max(p.stat().st_mtime for p in (run / "raw").rglob("*") if p.is_file())
    rep_m = min(p.stat().st_mtime for p in (run / "replay").rglob("*.jsonl") if p.is_file())
    check("stage order: inject/stores_manifest.json exists and is newer than every raw/ file",
          man.exists() and man.stat().st_mtime > raw_m)
    check("stage order: every replay file is newer than the stores manifest", man.exists() and rep_m >= man.stat().st_mtime)

    # invariant 8: checkpoint and resume give identical result rows
    check("invariant 8: an interrupted and resumed replay shard is byte-identical", _resume_identical(base))

    # invariant 11: shared replays logged
    missing, n = [], 0
    logged = set()
    for f in glob.glob(str(run / "replay" / "*" / "_*.shares.jsonl")):
        for e in read_jsonl(Path(f)):
            logged.add((e["request_id"], e["to"], e["from"]))
    for f in glob.glob(str(run / "replay" / "*" / "*" / "*.jsonl")):
        for r in read_jsonl(Path(f)):
            if r.get("shared_from"):
                n += 1
                if (r["request_id"], f"{r['arm']}/{r['tier']}", r["shared_from"]) not in logged:
                    missing.append(f"{r['arm']}/{r['tier']}:{r['request_id']}")
    check("invariant 11: every shared replay row is in a share log", n > 0 and not missing, f"{n} shared; {missing[:3]}")

    # section 6: greedy, layouts, seeds and pins recorded as stated
    probs, n = [], 0
    for arm, cfg in CAPTURE_ARMS.items():
        for f in glob.glob(str(run / "raw" / arm / "*.outputs.jsonl")):
            for r in read_jsonl(Path(f)):
                n += 1
                if r["engine_layout"] != cfg["layout"] or r["gpu_class"] != cfg["gpu"]:
                    probs.append(f"{arm}:{r['request_id']} layout/gpu")
                if not cfg.get("p0") and (r["decoding"]["temperature"] != cfg["decoding"]["temperature"]
                                          or r["decoding"]["top_p"] != cfg["decoding"]["top_p"] or r.get("seed") is None):
                    probs.append(f"{arm}:{r['request_id']} decoding/seed")
        for f in glob.glob(str(run / "raw" / arm / "*.engine.*.json")):
            e = json.loads(Path(f).read_text(encoding="utf-8"))
            if e["decoding"] != {k: cfg["decoding"][k] for k in ("temperature", "top_p")} or e["layout"] != cfg["layout"]:
                probs.append(f"{Path(f).name}: decoding {e['decoding']} layout {e['layout']}")
            if e.get("in_flight") != K.LAYOUTS[cfg["layout"]]["in_flight"]:
                probs.append(f"{Path(f).name}: requests in flight {e.get('in_flight')}")
    check("capture rows and engine configs carry the arm's decoding, layout, GPU class and requests in flight, "
          "and a recorded seed", n > 0 and not probs, f"{probs[:3]}")
    probs = []
    for arm, cfg in REPLAY_ARMS.items():
        for f in glob.glob(str(run / "replay" / arm / "_*.engine.*.json")):
            e = json.loads(Path(f).read_text(encoding="utf-8"))
            if e["layout"] != cfg["layout"] or e["gpu_class"] != cfg["gpu"] or e["window"] != K.LAYOUTS[cfg["layout"]]["in_flight"]:
                probs.append(f"{arm}: layout {e['layout']} window {e['window']} gpu {e['gpu_class']}")
    check("replay engine configs carry the arm's layout, GPU class and requests in flight", not probs, f"{probs[:3]}")
    revs = {repo: rev for repo, rev, _ in K.MODELS.values()}
    probs = [f for f in glob.glob(str(run / "raw" / "*" / "*.engine.*.json"))
             if revs.get(json.loads(Path(f).read_text())["model"]["repo"]) != json.loads(Path(f).read_text())["model"]["revision"]]
    check("pins printed: every capture engine config names the pinned model revision", not probs, f"{probs[:2]}")

    # s1000q is exactly the S1000 set, in ONE_AT_A_TIME_SHARDS shards, for both models
    plans = json.loads((run / "workload" / "shards.json").read_text(encoding="utf-8"))
    s1000 = sorted(r for ids in plans["s1000@det"].values() for r in ids)
    check("s1000q@det and s1000q@real hold exactly the S1000 requests in 4 shards each",
          all(sorted(r for ids in plans[f"s1000q@{m}"].values() for r in ids) == s1000
              and len(plans[f"s1000q@{m}"]) == K.ONE_AT_A_TIME_SHARDS for m in ("det", "real")))

    # The Go processor reproduces every reference record of every capture arm, and supplies the OTLP size
    from processor.go_parity import summarise as go_summary
    probs = []
    for arm, cfg in CAPTURE_ARMS.items():
        if cfg.get("p0") or cfg.get("smoke_only"):
            continue
        g = go_summary(run, arm)
        if g["status"] != "ok" or g["mismatches"] or g["blob_mismatches"] or not g["records_compared"]:
            probs.append(f"{arm}: {g['status']}, {g['mismatches']} mismatched, notes {g['notes'][:1]}")
    check("the Go binary's records are byte-identical to the reference's on every capture arm and tier",
          not probs, "; ".join(probs[:3]))
    bm = read_csv(run / "scores" / "bytes_main.csv")
    check("bytes_main.csv carries the OTLP-protobuf size of every main record",
          bm and all(r["otlp_proto_bytes"] != "" for r in bm), f"{sum(1 for r in bm if r['otlp_proto_bytes'] == '')} blank")

    # P0 containers distinct
    for arm in ("p0_det", "p0_real"):
        rows_ = read_csv(run / "scores" / f"p0_{arm}.csv")
        bad = [r["request_id"] for r in rows_ if len({r["task_a"], r["task_b"], r["task_c"]}) != 3]
        check(f"P0 {arm}: groups A, B and C ran in three distinct containers", rows_ and not bad, f"{bad[:3]}")

    # analysis and re-derivation on the tiny run
    v = _analyse_and_reproduce(run, "tiny run")
    if v is None:
        return

    # the expected mock pattern (docs/DESIGN.md, mock engine)
    s = v["P1"]["strata"]
    check("pattern: P0 gate passes on the mock engine", v["P0"]["gate"] == "pass" and not v["m_det_void"])
    # A11 (D2): the tiny run's tool strata (20 requests each) have fewer than 30 requests that called a
    # tool, so their verdict is "not evaluable" by design; the expected pattern is checked on the rows the
    # verdict would be judged on (called=1, from p1_ladder), and the evaluable branch in the analysis tests.
    lad = {(r["stratum"], r["tier"]): r for r in read_csv(run / "scores" / "analysis" / "p1_ladder.csv")}

    def lad_p(st, tier):
        x = lad.get((st, tier), {}).get("or_exact_p", "")
        return float(x) if x != "" else None
    check("pattern: plain, retrieval and guardrail reconstruct on T0u",
          all(s[x]["holds"] is True and s[x]["minimal_tier"] == "t0u" for x in ("plain", "retrieval", "guardrail")))
    check("pattern (A11 D2): the tiny run's tool strata are judged on the requests that called a tool and are not "
          "evaluable (fewer than 30 called), excluded from the union and named in the headline",
          all(s[x]["evaluated_on"] == "called=1" and s[x]["n_tool_called"] < 30 and s[x]["evaluable"] is False
              and s[x]["holds"] is None for x in ("tool_derivable", "tool_live"))
          and v["P1"]["headline"]["strata_not_evaluable"] == "tool_derivable;tool_live"
          and "Not evaluable" in v["P1"]["sentences"]["headline"])
    check("pattern: tool-derivable reconstructs on T0u (requests that called a tool)",
          lad_p("tool_derivable", "t0u") == 1.0 and lad["tool_derivable", "t0u"]["evaluated_on"] == "called=1")
    attr = read_csv(run / "scores" / "analysis" / "p1_attribution.csv")
    tl = [r for r in attr if r["tier"] == "t0u" and r["stratum"] == "tool_live" and r["split"] == "called=1"
          and r["kind"] == "first_failing_element"]
    check("pattern: tool-live fails on T0u, attributed to the tool result, and passes once the tool results are "
          "held (t0u+t and t0u+vpt, requests that called a tool); the headline union is the user's turn",
          lad_p("tool_live", "t0u") is not None and lad_p("tool_live", "t0u") < 0.9
          and lad_p("tool_live", "t0u+t") == 1.0 and lad_p("tool_live", "t0u+vpt") == 1.0
          and lad_p("tool_live", "t0u+vp") < 0.9 and [r["value"] for r in tl] == ["tool_result"]
          and v["P1"]["headline"]["union_elements"] == "user_turn" and v["P1"]["headline"]["union_tier"] == "t0u")
    for arm in ("main", "main_real"):
        t0 = [r for r in read_csv(run / "scores" / f"{arm}.csv") if r["tier"] == "t0"]
        check(f"pattern: {arm} T0 has PR 0 everywhere", t0 and all(r["pr"] == "0" for r in t0))
    for arm in ("f_template", "f_all"):
        rows_ = read_csv(run / "scores" / f"{arm}.csv")
        check(f"pattern: {arm} fails everywhere", rows_ and all(r["pr"] == "0" for r in rows_))
    check("pattern: F-corpus fails only where a retrieved passage was edited or deleted", _f_corpus_pattern(run))
    check("pattern: erasure leaves survivors unchanged and every ledger verifying",
          v["P3"]["status"] == "pass" and all(x.get("verify_ok") for c in erased.values()
                                              for x in json.loads((c / "erasure.json").read_text())["ledgers"].values()))
    check("pattern: 1,000 in-place record edits are all detected", v["P6"]["status"] == "pass")
    check("analysis: no input missing on the tiny run (rule inputs and reported quantities)",
          not v["inputs_missing"] and not v["reported_inputs_missing"],
          f"{v['inputs_missing'] + v['reported_inputs_missing']}")
    outs = list((run / "scores" / "analysis").iterdir())
    leaks = [f"{p.name}: {h}" for p in outs for h in privacy_hits(p.read_text(encoding="utf-8")) + (
        ["em dash"] if EM_DASH in p.read_text(encoding="utf-8") else []) + (
        ["absolute run path"] if str(base) in p.read_text(encoding="utf-8") else [])]
    check("analysis outputs carry no paths, names or em dashes", not leaks, "; ".join(leaks[:3]))

    # the smoke run's analysis (PREREG section 7: the smoke run ends with analyse_lineage and reproduce)
    smoke = base / "smoke"
    if _pipeline(smoke, 40):
        vs = _analyse_and_reproduce(smoke, "smoke run")
        if vs is not None:
            check("smoke run: the analysis labels it a smoke run", vs["smoke"] is True
                  and "SMOKE RUN" in (smoke / "scores" / "analysis" / "report.txt").read_text())


def _f_corpus_pattern(run: Path) -> bool:
    man = json.loads((run / "inject" / "stores_manifest.json").read_text())
    honoured = {r["request_id"]: r for r in read_csv(run / "scores" / "main.csv") if r["tier"] == "t0u"}
    docs = {}
    for f in (run / "records" / "main" / "t0").glob("*.jsonl"):
        for rec in read_jsonl(f):
            for sp in rec["spans"]:
                if "gen_ai.retrieval.documents" in sp["attributes"]:
                    docs[rec["resource"]["lineage.request.id"]] = {d["id"] for d in sp["attributes"]["gen_ai.retrieval.documents"]}
    ok = True
    for level, tier in (("e10", "t0u"), ("e05", "t0u@e05"), ("e20", "t0u@e20")):
        bad = set(man["corpus"]["edited"][level]) | set(man["corpus"]["deleted"])
        for r in (x for x in read_csv(run / "scores" / "f_corpus.csv") if x["tier"] == tier):
            if docs.get(r["request_id"], set()) & bad:
                ok = ok and r["pr"] == "0" and r["first_failing_element"] == "passages"
            else:
                ok = ok and r["pr"] == honoured[r["request_id"]]["pr"]
    return ok


def _resume_identical(base: Path) -> bool:
    script = r"""
import glob, os, shutil, sys
from pathlib import Path
os.environ["LINEAGE_FIXED_TIME"] = "1"; os.environ["MOCK_MODE"] = "exact"
from workload.build import build, load_plan
from common.paths import RunPaths
from shim.capture import capture_shard
from processor.reference import process_shard
from inject.stores import apply
from replay.replay import replay_shard
a = Path(sys.argv[1]); b = Path(sys.argv[2])
build(a, "tiny")
for sh in load_plan(RunPaths(a), "all", "det"):
    capture_shard(a, "main", sh, task="cap-v"); process_shard(a, "main", sh)
apply(a)
shutil.copytree(a, b)
replay_shard(a, "main", "001", task="rep-v")
replay_shard(b, "main", "001", task="rep-v", limit=7)
for f in glob.glob(str(b / "replay" / "**" / "*001*"), recursive=True):
    if os.path.getsize(f):
        open(f, "ab").write(b'{"request_id": "torn')
replay_shard(b, "main", "001", task="rep-v")
def snap(d):
    return {str(Path(f).relative_to(d)): open(f, "rb").read() for f in sorted(glob.glob(str(d / "replay" / "**" / "*"), recursive=True)) if os.path.isfile(f)}
sa, sb = snap(a), snap(b)
print("IDENTICAL" if sa and sa == sb else "DIFFERENT")
"""
    r = run_cmd(["-c", script, str(base / "resume_a"), str(base / "resume_b")], timeout=600)
    return r.returncode == 0 and r.stdout.strip().endswith("IDENTICAL")


# ================================================================== main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--section", choices=["static", "mock", "all"], default="all")
    ap.add_argument("--keep", action="store_true", help="keep the mock run directories")
    a = ap.parse_args(argv)
    print("=" * 72)
    print("PRE-FLIGHT VALIDATION (request lineage harness): run before any GPU is used")
    print("=" * 72)
    if a.section in ("static", "all"):
        section_static()
    if a.section in ("mock", "all"):
        section_mock(a.keep)
    print("\n" + "=" * 72)
    if FAILURES:
        print(f"{len(FAILURES)} of {COUNT[0]} CHECKS FAILED:")
        for f in FAILURES:
            print(f"  - {f}")
        print("Do not start a GPU run until these pass.")
        return 1
    print(f"ALL {COUNT[0]} CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
