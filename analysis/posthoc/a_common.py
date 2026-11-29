"""Shared helpers for the a_*.py post hoc analyses (NOT pre-registered). Read-only on the run directory.
Builds on lib.py. Nothing is imported from the harness."""
import sys, os, re, glob, json, statistics
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import *  # noqa

SIDE = f"{RUN}/sidecars"


def gens():
    """Every generation event in the run: one row per model call that an engine actually produced.
    Capture rows are all generation events. Replay rows count only when not shared from another tier
    (shared_from is None and the row's task generated it and status is ok)."""
    out = []
    for f in sorted(glob.glob(f"{RUN}/raw/*/*.outputs.jsonl")):
        arm = f.split("/")[-2]
        sh = os.path.basename(f).split(".outputs")[0]
        for i, r in enumerate(jl(f)):
            r.update(_src="capture", _arm=arm, _tier="capture", _shard=sh, _pos=i, _gen=r["task_id"])
            out.append(r)
    for f in sorted(glob.glob(f"{RUN}/replay/*/*/*.jsonl")):
        arm, tier = f.split("/")[-3:-1]
        sh = os.path.basename(f).split(".")[0]
        for i, r in enumerate(jl(f)):
            if r.get("shared_from") is not None or r.get("status") != "ok":
                continue
            if r.get("generated_by_task") != r["task_id"] or r["t_start"] == r["t_end"]:
                continue
            r.update(_src="replay", _arm=arm, _tier=tier, _shard=sh, _pos=i, _gen=r["task_id"])
            out.append(r)
    return out


def lcp(a, b):
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def pct(v, q):
    v = sorted(v)
    if not v:
        return None
    k = (len(v) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def engine_records():
    """sidecars/engine.<task>.<k>.json keyed by (task, k)."""
    d = {}
    for f in sorted(glob.glob(f"{SIDE}/engine.ta-*.json")):
        m = re.match(r"engine\.(ta-[A-Z0-9]+)\.(\d+)\.json", os.path.basename(f))
        d[(m.group(1), int(m.group(2)))] = json.load(open(f))
    return d


def engine_log(task, k):
    with open(f"{SIDE}/engine.{task}.{k}.log", encoding="utf-8", errors="replace") as fh:
        return fh.read().replace("\r", "\n").split("\n")


class Tee:
    def __init__(self, name):
        os.makedirs(OUT, exist_ok=True)
        self.fh = open(os.path.join(OUT, name), "w", encoding="utf-8")

    def __call__(self, *a):
        s = " ".join(str(x) for x in a)
        print(s)
        self.fh.write(s + "\n")


def usage(arm):
    """(request_id, prompt_sha256) -> (input_tokens, output_tokens) from the capture spans of an arm (engine-reported counts)."""
    out = {}
    for rid, sp in capture_spans(arm).items():
        for s in sp:
            a = s["attributes"]
            if a.get("gen_ai.operation.name") == "chat" and "gen_ai.usage.output_tokens" in a:
                out[(rid, a.get("lineage.prompt.sha256"))] = (int(a["gen_ai.usage.input_tokens"]), int(a["gen_ai.usage.output_tokens"]))
    return out


from collections import defaultdict, Counter


def calls(cap_arm, rep_arm, W=None):
    W = W or workload()
    """list of dicts, one per capture call with a replay generation of the identical prompt."""
    cap = capture(cap_arm)
    U = usage(cap_arm)
    rep = {}
    for g in gens():
        if g["_arm"] == rep_arm and g["_src"] == "replay":
            rep[(g["request_id"], g["prompt_sha256"])] = g
    out = []
    for rid, cs in cap.items():
        for c in cs:
            r = rep.get((rid, c["prompt_sha256"]))
            if r is None:
                continue
            a, b = norm(c["output_text"]), norm(r["output_text"])
            it, ot = U.get((rid, c["prompt_sha256"]), (None, None))
            p = lcp(a, b)
            out.append(dict(rid=rid, call=c["call_index"], shard=c["_shard"], cap_task=c["task_id"], rep_task=r["task_id"],
                            same=a == b, lcp=p, la=len(a), lb=len(b), in_tok=it, out_tok=ot,
                            tok_pos=(p * ot / len(a)) if (ot and len(a)) else None,
                            stratum=W[rid]["stratum"], finish=c["finish_reason"], t=c["t_start"], t_rep=r["t_start"],
                            a=a, b=b))
    # position of the call inside its capture container
    by = defaultdict(list)
    for x in out:
        by[x["cap_task"]].append(x)
    for v in by.values():
        v.sort(key=lambda x: x["t"])
        for i, x in enumerate(v):
            x["pos"], x["npos"] = i, len(v)
    return out


def describe(P, W_unused, title, rows):
    P(f"\n== {title} ==")
    n = len(rows)
    mm = [x for x in rows if not x["same"]]
    P(f"  calls compared {n}; exact {n - len(mm)} ({(n - len(mm))/n:.3f}); mismatched {len(mm)}")
    if not mm:
        return
    l = [x["lcp"] for x in mm]
    P(f"  first divergence, characters: min {min(l)}, p10 {pct(l, .1):.0f}, median {pct(l, .5):.0f}, p90 {pct(l, .9):.0f}, max {max(l)}")
    tp = [x["tok_pos"] for x in mm if x["tok_pos"] is not None]
    if tp:
        P(f"  first divergence, estimated tokens: p10 {pct(tp, .1):.0f}, median {pct(tp, .5):.0f}, p90 {pct(tp, .9):.0f} (n = {len(tp)})")
    risk = sum(x["out_tok"] for x in rows if x["same"] and x["out_tok"]) + sum(x["tok_pos"] for x in mm if x["tok_pos"] is not None)
    if risk:
        P(f"  divergence rate per generated token (mismatches / tokens generated before any divergence): "
          f"{len(tp)}/{risk:.0f} = {len(tp)/risk:.5f}, i.e. one divergence per {risk/len(tp):.0f} tokens")
    rel = [x["lcp"] / max(1, min(x["la"], x["lb"])) for x in mm]
    P(f"  first divergence as a share of the shorter output: p10 {pct(rel, .1):.2f}, median {pct(rel, .5):.2f}, p90 {pct(rel, .9):.2f}")
    P(f"  wholesale (no common prefix): {sum(v == 0 for v in l)}; common prefix < 10 chars: {sum(v < 10 for v in l)}; "
      f">= 20 chars: {sum(v >= 20 for v in l)} ({sum(v >= 20 for v in l)/len(l):.3f}); >= 100 chars: {sum(v >= 100 for v in l)} ({sum(v >= 100 for v in l)/len(l):.3f})")
    b = Counter(min(9, int(v // 100)) for v in l)
    P("  histogram of first-divergence position (100-char bins, last is >= 900): " + " ".join(str(b.get(i, 0)) for i in range(10)))
    # one output a strict prefix of the other?
    P(f"  one output is a prefix of the other: {sum(x['lcp'] == min(x['la'], x['lb']) for x in mm)}")
    P("  by stratum (exact/n):  " + "; ".join(
        f"{s} {sum(x['same'] for x in rows if x['stratum'] == s)}/{sum(1 for x in rows if x['stratum'] == s)}"
        for s in ("plain", "retrieval", "tool_derivable", "tool_live", "guardrail")))
    P("  by call index (exact/n): " + "; ".join(
        f"call {c} {sum(x['same'] for x in rows if x['call'] == c)}/{sum(1 for x in rows if x['call'] == c)}" for c in (0, 1)))
    P("  by finish reason at capture (exact/n): " + "; ".join(
        f"{f} {sum(x['same'] for x in rows if x['finish'] == f)}/{sum(1 for x in rows if x['finish'] == f)}"
        for f in sorted({x['finish'] for x in rows})))
    wt = [x for x in rows if x["out_tok"] is not None]
    if wt:
        for name, key in (("output tokens at capture", "out_tok"), ("prompt tokens", "in_tok")):
            v = sorted(x[key] for x in wt)
            cuts = [pct(v, q) for q in (.25, .5, .75)]
            q = lambda x: sum(x[key] > c for c in cuts)
            P(f"  by quartile of {name} (cuts {cuts[0]:.0f}/{cuts[1]:.0f}/{cuts[2]:.0f}), exact/n: " + "; ".join(
                f"Q{i+1} {sum(x['same'] for x in wt if q(x) == i)}/{sum(1 for x in wt if q(x) == i)}" for i in range(4)))
    dec = defaultdict(lambda: [0, 0])
    for x in rows:
        d = min(9, x["pos"] * 10 // x["npos"])
        dec[d][0] += x["same"]
        dec[d][1] += 1
    P("  by decile of position in the capture container (exact/n): " + ", ".join(f"{dec[d][0]}/{dec[d][1]}" for d in sorted(dec)))
    first = [x for x in rows if x["pos"] < 10]
    P(f"  first 10 calls of each container: {sum(x['same'] for x in first)}/{len(first)} exact; "
      f"index of the first mismatch per container: " + ", ".join(
          f"{short(t)}:{min(x['pos'] for x in mm if x['cap_task'] == t)}" for t in sorted({x['cap_task'] for x in mm})))
    # wall clock: minutes since container's first call, terciles
    t0 = {t: min(x["t"] for x in rows if x["cap_task"] == t) for t in {x["cap_task"] for x in rows}}
    el = [(x["t"] - t0[x["cap_task"]], x["same"]) for x in rows]
    el.sort()
    k = len(el) // 3
    P("  by tercile of wall-clock time since the container's first call (exact/n): " + "; ".join(
        f"{el[i*k][0]:.0f}-{el[min(len(el)-1, (i+1)*k-1)][0]:.0f}s {sum(s for _, s in el[i*k:(i+1)*k if i < 2 else None])}/{len(el[i*k:(i+1)*k if i < 2 else None])}"
        for i in range(3)))


