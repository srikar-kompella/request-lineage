"""A1(a),(d),(e) POST HOC, not pre-registered.
(a) Pair table: every default-mode same-order capture/replay comparison (seqref, seqref_real, seqref_real_nopc), per shard,
    on T1 request-level OR-exact (the report's measure) and on call-level outputs.
(d),(e) Container equivalence classes: for every pair of default-mode containers of the same model, exact agreement of
    outputs on identical prompts (same prompt_sha256), then connected components of 'agree on every shared prompt'."""
from a_common import *
from collections import defaultdict, Counter
import itertools
P = Tee("a10_classes.txt")
W = workload()
G = gens()

# ---------- (a) pair table
P("== (a) default-mode same-order pair table (T1 request-level, last call output, as in the report) ==")
P("arm shard capture_task replay_task exact n rate | calls: exact n")
for arm in ("seqref", "seqref_real", "seqref_real_nopc"):
    cap, rep = capture(arm), replay(arm, "t1")
    by = defaultdict(lambda: [0, 0, 0, 0, None, None])
    for rid, r in rep.items():
        c = cap[rid]
        k = by[c[0]["_shard"]]
        k[0] += eq(r[-1]["output_text"], c[-1]["output_text"])
        k[1] += 1
        for a, b in zip(r, c):
            k[2] += eq(a["output_text"], b["output_text"])
            k[3] += 1
        k[4], k[5] = c[0]["task_id"], r[0]["task_id"]
    for sh in sorted(by):
        k = by[sh]
        P(f"{arm:17s} {sh} {k[4]} {k[5]} {k[0]:3d}/{k[1]} {k[0]/k[1]:.3f} | {k[2]}/{k[3]}")

# ---------- containers
cont = {}
for g in G:
    if g.get("engine_layout") is None:
        continue
    model = g.get("model_repo", {"p0_det": "Qwen/Qwen2.5-1.5B-Instruct", "p0_real": "Qwen/Qwen2.5-7B-Instruct"}.get(g["_arm"]))
    t = (g["_gen"], model)      # a batch-invariant container can serve both models: one unit per (container, model)
    c = cont.setdefault(t, {"layouts": Counter(), "arms": Counter(), "model": None, "gpu": g["gpu_class"], "out": {}, "dup": 0,
                            "t0": g["t_start"], "src": g["_src"], "shards": set()})
    c["layouts"][g["engine_layout"]] += 1
    c["arms"][(g["_arm"], g["_src"])] += 1
    c["shards"].add(g["_shard"].lstrip("_"))
    c["model"] = model
    c["t0"] = min(c["t0"], g["t_start"])
    dec = g.get("decoding") or {}
    # same prompt and same decoding; the seed is part of the key only when sampling is on (r_seed)
    key = (g["prompt_sha256"], canon(dec), g.get("seed") if dec.get("temperature", 0) else None)
    c["n_gen"] = c.get("n_gen", 0) + 1
    o = norm(g["output_text"])
    if key in c["out"]:
        c["rep"] = c.get("rep", 0) + 1      # this container generated the same prompt again
        if c["out"][key] != o:
            c["dup"] += 1                    # ... and produced a different output
    c["out"].setdefault(key, o)
P("\ncontainers with generation events:", len(cont))


def label(t):
    c = cont[t]
    arms = ",".join(sorted({f"{a}:{s[:3]}" for a, s in c["arms"]}))
    return (f"{short(t[0])} {arms} sh={'/'.join(sorted(c['shards']))} L={'/'.join(sorted(c['layouts']))} "
            f"calls={c['n_gen']} repeated_prompts={c.get('rep', 0)} of_which_different_output={c['dup']}")


def classes(tasks, title, min_n=20):
    P(f"\n== {title}: {len(tasks)} containers ==")
    tasks = sorted(tasks, key=lambda t: cont[t]["t0"])
    agree = {}
    for a, b in itertools.combinations(tasks, 2):
        ks = cont[a]["out"].keys() & cont[b]["out"].keys()
        if len(ks) < min_n:
            continue
        k = sum(cont[a]["out"][x] == cont[b]["out"][x] for x in ks)
        agree[(a, b)] = (k, len(ks))
    # union-find on exact pairs
    par = {t: t for t in tasks}

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x
    for (a, b), (k, n) in agree.items():
        if k == n:
            par[find(a)] = find(b)
    comp = defaultdict(list)
    for t in tasks:
        comp[find(t)].append(t)
    comps = sorted(comp.values(), key=lambda v: (-len(v), cont[v[0]]["t0"]))
    cid = {t: i for i, v in enumerate(comps) for t in v}
    for i, v in enumerate(comps):
        P(f" class {i} ({len(v)} containers):")
        for t in v:
            P("    ", label(t))
    # consistency of the class structure: within-class pairs must all be exact, cross-class none exact
    w = [(k, n) for (a, b), (k, n) in agree.items() if cid[a] == cid[b]]
    x = [(k, n) for (a, b), (k, n) in agree.items() if cid[a] != cid[b]]
    P(f" within-class pairs compared: {len(w)}; all exact: {all(k == n for k, n in w)}; "
      f"prompts {sum(k for k, n in w)}/{sum(n for k, n in w)}")
    if x:
        rates = [k / n for k, n in x]
        P(f" cross-class pairs compared: {len(x)}; exact pairs among them: {sum(k == n for k, n in x)}; "
          f"agreement rate min {min(rates):.3f} median {statistics.median(rates):.3f} max {max(rates):.3f}; "
          f"pooled {sum(k for k, n in x)}/{sum(n for k, n in x)} = {sum(k for k, n in x)/sum(n for k, n in x):.3f}")
    else:
        P(" cross-class pairs compared: 0 (every compared pair is exact; classes are separate only because the containers"
          " share fewer than %d prompts)" % min_n)
    P(" class-by-class pooled agreement (k/n over container pairs with >= %d shared prompts):" % min_n)
    cc = defaultdict(lambda: [0, 0, 0])
    for (a, b), (k, n) in agree.items():
        key = tuple(sorted((cid[a], cid[b])))
        cc[key][0] += k
        cc[key][1] += n
        cc[key][2] += 1
    for key in sorted(cc):
        k, n, m = cc[key]
        P(f"    class {key[0]} x class {key[1]}: {k}/{n} = {k/n:.3f} over {m} container pairs")
    P(" all compared pairs:")
    for (a, b), (k, n) in sorted(agree.items(), key=lambda kv: (cid[kv[0][0]], cid[kv[0][1]])):
        P(f"    c{cid[a]} {short(a[0])} x c{cid[b]} {short(b[0])}: {k}/{n} = {k/n:.3f}")
    return cid


big = "Qwen/Qwen2.5-7B-Instruct"
small = "Qwen/Qwen2.5-1.5B-Instruct"
res = {}
for model, tag in ((big, "7B"), (small, "1.5B")):
    one = [t for t, c in cont.items() if c["model"] == model and set(c["layouts"]) == {"a"}]
    res[tag + "_a"] = classes(one, f"{tag} default mode, one in flight (layout a)")
    d = [t for t, c in cont.items() if c["model"] == model and set(c["layouts"]) <= {"a", "d"}]
    res[tag + "_ad"] = classes(d, f"{tag} default mode, one in flight plus the 16-in-flight captures (layouts a and d)")
    ci = [t for t, c in cont.items() if c["model"] == model and c["gpu"] == "H100" and set(c["layouts"]) <= {"c", "c1"}]
    res[tag + "_c"] = classes(ci, f"{tag} batch-invariant mode on H100 (layouts c and c1), for contrast")
json.dump({k: {t[0]: i for t, i in v.items()} for k, v in res.items()}, open(os.path.join(OUT, "a10_classes.json"), "w"), indent=1, sort_keys=True)
