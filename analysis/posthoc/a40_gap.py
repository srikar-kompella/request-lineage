"""A4 POST HOC, not pre-registered. Wall-clock age of the record at replay, per arm: replay generation time minus capture time
of the same request (first model call of each; replay rows that only reuse another tier's generation are skipped, so the
gap is measured at the tier that actually generated)."""
from a_common import *
P = Tee("a40_gap.txt")
G = gens()
cap = {}
for g in G:
    if g["_src"] == "capture" and g.get("call_index", 0) == 0 and not g["_arm"].startswith("p0"):
        cap[(g["_arm"], g["request_id"])] = g
META = {a: json.load(open(f"{RUN}/scores/{a}.meta.json")) if os.path.exists(f"{RUN}/scores/{a}.meta.json") else {} for a in
        sorted({g["_arm"] for g in G if g["_src"] == "replay"})}
rep = defaultdict(dict)
for g in G:
    if g["_src"] == "replay" and g.get("call_index", 0) == 0:
        k = (g["_arm"], g["request_id"])
        if k not in rep or g["t_start"] < rep[k]["t_start"]:
            rep[k] = g
cap_of = {}
for f in glob.glob(f"{RUN}/scores/*.csv"):
    name = os.path.basename(f)[:-4]
    if name in META or name in ("main", "main_real"):
        for r in scores(name):
            cap_of[name] = r.get("capture_arm") or name
            break
P("arm | capture arm | tier(s) generated | requests | gap min / median / max (minutes) | capture window (min after run start) | replay window")
T0 = json.loads(open(f"{RUN}/_driver/journal.jsonl").readline())["t_start"]
allg = []
for arm in sorted({a for a, _ in rep}):
    ca = cap_of.get(arm, arm)
    gaps, ct, rt, tiers = [], [], [], set()
    for (a, rid), g in rep.items():
        if a != arm or (ca, rid) not in cap:
            continue
        c = cap[(ca, rid)]
        gaps.append((g["t_start"] - c["t_end"]) / 60)
        ct.append(c["t_start"])
        rt.append(g["t_start"])
        tiers.add(g["_tier"])
    if not gaps:
        P(f"{arm} | {ca} | no generated replay rows matched")
        continue
    allg += gaps
    P(f"{arm} | {ca} | {','.join(sorted(tiers))} | {len(gaps)} | {min(gaps):.1f} / {pct(gaps, .5):.1f} / {max(gaps):.1f} | "
      f"{(min(ct)-T0)/60:.1f}-{(max(ct)-T0)/60:.1f} | {(min(rt)-T0)/60:.1f}-{(max(rt)-T0)/60:.1f}")
P(f"all arms pooled: min {min(allg):.1f}, median {pct(allg, .5):.1f}, max {max(allg):.1f} minutes (n = {len(allg)} request replays)")
P("not covered: P3 (erasure) replays, whose rows are not in this copy; P4 rows are reuses of main/t0u and f_model/t0u generations.")
J = [json.loads(l) for l in open(f"{RUN}/_driver/journal.jsonl")]
P(f"run wall clock: {(J[-1]['t_start'] - J[0]['t_start'])/3600:.2f} h from run_start to run_end; "
  f"last replay generation {(max(g['t_start'] for g in G if g['_src'] == 'replay') - T0)/60:.1f} min after run start")
