"""A1(b),(d),(e),(f) POST HOC, not pre-registered.
Tests one candidate from a11: the size of the torch.compile artifact each default-mode engine logged at start
("collected artifacts: 29 entries, 3 artifacts, N bytes total"). On the 7B model N takes four values that decompose
into two additive components: base 3,889,40x; A = +31,160; B = +55,476; A+B = 3,976,038.
1. Pair table with the variant of each side.
2. Every pair of 7B one-in-flight default-mode containers sharing >= 20 identical prompts, grouped by
   (prefix cache setting of the two sides, same or different request order, B equal or not).
3. Same prompt generated twice inside one container (within-container state dependence), cache on vs off.
4. Small model: decomposition of the order control."""
from a_common import *
import csv, itertools
from collections import defaultdict, Counter
P = Tee("a12_artifact_agreement.txt")
F = {r["task"]: r for r in csv.DictReader(open(os.path.join(OUT, "a11_engine_features.csv"))) if r["k"] == "0"}
W = workload()


def variant(t):
    b = F[t]["artifact_bytes"]
    if not b:
        return "n/a"
    b = int(b)
    if 3889000 <= b < 3890000:
        return "base"
    if 3920000 <= b < 3921000:
        return "A"
    if 3944000 <= b < 3945000:
        return "B"
    if 3976000 <= b < 3977000:
        return "A+B"
    if 3952000 <= b < 3953000:
        return "small"
    return "?" + str(b)


hasB = lambda t: "B" in variant(t)
P("== artifact sizes, default-mode engines (batch-invariant engines log no artifact line) ==")
c = Counter((F[t]["model"], F[t]["artifact_bytes"], variant(t)) for t in F if F[t]["bi"] == "False")
for k in sorted(c):
    P("  ", k, "x", c[k])
P("   decomposition check: 3920562-3889402 =", 3920562 - 3889402, "; 3944878-3889402 =", 3944878 - 3889402,
  "; sum + base =", 3889402 + 31160 + 55476, "(observed 3976038)")

P("\n== 1. same-order pairs with the artifact variant of each side ==")
pairs = []
for arm in ("seqref", "seqref_real", "seqref_real_nopc"):
    cap, rep = capture(arm), replay(arm, "t1")
    by = defaultdict(lambda: [0, 0, None, None])
    for rid, r in rep.items():
        cc = cap[rid]
        k = by[cc[0]["_shard"]]
        k[0] += eq(r[-1]["output_text"], cc[-1]["output_text"])
        k[1] += 1
        k[2], k[3] = cc[0]["task_id"], r[0]["task_id"]
    for sh in sorted(by):
        k, n, ct, rt = by[sh]
        pairs.append((arm, sh, ct, rt, k, n))
        P(f"  {arm:17s} {sh} cap {short(ct)} {variant(ct):5s} ({F[ct]['artifact_bytes']}) | rep {short(rt)} {variant(rt):5s} "
          f"({F[rt]['artifact_bytes']}) | {k}/{n} {'EXACT' if k == n else 'inexact'} | B differs: {hasB(ct) != hasB(rt)} | "
          f"variant differs: {variant(ct) != variant(rt)}")
big = [p for p in pairs if p[0] != "seqref"]
ok = sum((hasB(p[2]) != hasB(p[3])) == (p[4] != p[5]) for p in big)
P(f"  7B: 'B present on exactly one side' predicts inexact in {ok}/{len(big)} pairs; "
  f"'variant differs' predicts inexact in {sum((variant(p[2]) != variant(p[3])) == (p[4] != p[5]) for p in big)}/{len(big)} pairs")
P("  1.5B: one variant only (3,952,455 to 3,952,459 bytes) in all 12 default-mode engines; 4/4 pairs exact.")
P("  Chance check (post hoc, the feature was picked after looking): 4 of the 16 containers carry B, one in each of 4 pairs;")
P("  if the 4 inexact pairs were unrelated to B, the chance that they are exactly those 4 pairs is 1/C(8,4) = 1/70 = 0.014.")

# ---- 2. all pairwise
G = [g for g in gens() if g.get("model_repo", "").endswith("7B-Instruct") and g["engine_layout"] == "a"]
cont = defaultdict(dict)
meta = {}
for g in G:
    cont[g["_gen"]].setdefault(g["prompt_sha256"], norm(g["output_text"]))
    meta[g["_gen"]] = (g["_arm"], g["_src"], g["_shard"].lstrip("_"))
fam = lambda m: "rconc" if m[0] == "r_conc_real" else "seq"
cat = defaultdict(lambda: [0, 0, 0, []])
P("\n== 2. 7B, one in flight, default mode: all container pairs with >= 20 identical prompts ==")
detail = []
for a, b in itertools.combinations(sorted(cont, key=lambda t: F[t]["first_ts"]), 2):
    ks = cont[a].keys() & cont[b].keys()
    if len(ks) < 20:
        continue
    k = sum(cont[a][x] == cont[b][x] for x in ks)
    pa, pb = F[a]["prefix_caching"], F[b]["prefix_caching"]
    so = fam(meta[a]) == fam(meta[b]) and meta[a][2] == meta[b][2]
    key = ("cache " + ("on/on" if pa == pb == "True" else "off/off" if pa == pb == "False" else "on/off"),
           "same order" if so else "diff order", "B equal" if hasB(a) == hasB(b) else "B differs")
    cat[key][0] += k
    cat[key][1] += len(ks)
    cat[key][2] += 1
    cat[key][3].append(k / len(ks))
    detail.append((key, a, b, k, len(ks)))
P("  cache setting | request order | B component | pooled exact / shared prompts | container pairs | min..max over pairs")
for key in sorted(cat):
    k, n, m, rates = cat[key]
    P(f"  {key[0]:13s} | {key[1]:10s} | {key[2]:9s} | {k:5d}/{n:5d} = {k/n:.3f} | {m:2d} | {min(rates):.3f}..{max(rates):.3f}")
P("  detail (same-order pairs only):")
for key, a, b, k, n in sorted(detail, key=lambda d: (meta[d[1]][2], d[0])):
    if key[1] == "same order":
        P(f"    shard {meta[a][2]} {meta[a][0]}:{meta[a][1][:3]} {short(a)} [{variant(a)}] x {meta[b][0]}:{meta[b][1][:3]} {short(b)} [{variant(b)}] "
          f"{key[0]} {key[2]}: {k}/{n} = {k/n:.3f}")

# ---- 3. within-container repeats
P("\n== 3. same prompt generated more than once inside one container (default mode, both models) ==")
P("   (identical prompt_sha256, temperature 0; repeats come from requests that share a first-call prompt)")
tot = defaultdict(lambda: [0, 0, 0])
for g in sorted((g for g in gens() if g.get("engine_layout") in ("a", "d") and "model_repo" in g), key=lambda g: g["t_start"]):
    pass
seen = defaultdict(dict)
for g in sorted((g for g in gens() if g.get("engine_layout") in ("a", "d", "c") and "model_repo" in g and g["_arm"] not in ("r_seed",)),
                key=lambda g: g["t_start"]):
    t = g["_gen"]
    rec = F.get(t)
    if rec is None:
        continue
    model = g["model_repo"].split("/")[-1]
    grp = (model, {"a": "default, 1 in flight", "d": "default, 16 in flight", "c": "batch-invariant, 16 in flight"}[g["engine_layout"]],
           "cache " + ("on" if rec["prefix_caching"] == "True" else "off"))
    key = (t, model, g["prompt_sha256"])
    o = norm(g["output_text"])
    if key in seen:
        tot[grp][0] += 1
        tot[grp][1] += seen[key] != o
    else:
        seen[key] = o
for grp in sorted(tot):
    P(f"   {grp}: repeated generations {tot[grp][0]}, with an output different from the first {tot[grp][1]}")
P("   note: for containers that served both models the cache flag is read from engine 0 of the container; all batch-invariant")
P("   engines ran with prefix caching on.")

# ---- 4. small model
P("\n== 4. small model (1.5B): is the order control (0.696) order or container? ==")
cs = capture("seqref")
cr = replay("r_conc", "t1")
rs = replay("seqref", "t1")
by = defaultdict(lambda: [0, 0])
for rid in cr:
    a, b = cs[rid][0], cr[rid][0]
    if a["prompt_sha256"] != b["prompt_sha256"]:
        continue
    k = by[(a["task_id"], b["task_id"])]
    k[0] += eq(a["output_text"], b["output_text"])
    k[1] += 1
P("   order control by container pair (seqref capture x r_conc one-at-a-time replay, first call):")
for (a, b), (k, n) in sorted(by.items()):
    P(f"     cap {short(a)} [{F[a]['artifact_bytes']}] x rep {short(b)} [{F[b]['artifact_bytes']}]: {k}/{n} = {k/n:.3f}")
P(f"   total {sum(k for k, n in by.values())}/{sum(n for k, n in by.values())}")
# position of the request inside the r_conc replay container vs agreement
pos = defaultdict(lambda: [0, 0])
order = defaultdict(list)
for rid, r in cr.items():
    order[r[0]["task_id"]].append((r[0]["t_start"], rid))
for t, v in order.items():
    v.sort()
    for i, (_, rid) in enumerate(v):
        a, b = cs[rid][0], cr[rid][0]
        d = min(9, i * 10 // len(v))
        pos[d][0] += eq(a["output_text"], b["output_text"])
        pos[d][1] += 1
P("   order control by decile of position in the r_conc replay container: " +
  ", ".join(f"{pos[d][0]}/{pos[d][1]}" for d in sorted(pos)))
first = []
for t, v in order.items():
    for i, (_, rid) in enumerate(v[:10]):
        first.append(int(eq(cs[rid][0]["output_text"], cr[rid][0]["output_text"])))
P(f"   first 10 requests of each r_conc replay container: {sum(first)}/{len(first)} exact")
P("   all 12 small-model default-mode engines logged the same artifact variant, and the 4 same-order pairs are 250/250.")
P("   So the 0.696 cannot be put down to the artifact variant; what differs between seqref and the order control is the")
P("   request order and shard partition (2 shards of 500 against 4 of 250), hence the prefix-cache state at each request.")
