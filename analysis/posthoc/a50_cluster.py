"""A5 POST HOC, not pre-registered. Cluster-level view of the headline results: exact counts per shard and per
container pair for T0u and T0u+t on the small model's main arm, the same for the 7B main arm, and the P0 groups."""
from a_common import *
P = Tee("a50_cluster.txt")
W = workload()
for arm in ("main", "main_real"):
    cap = capture(arm)
    shard = {rid: cs[0]["_shard"] for rid, cs in cap.items()}
    S = scores(arm)
    for tier in ("t0u", "t0u+t", "t1"):
        rows = [r for r in S if r["tier"] == tier]
        P(f"\n== {arm} / {tier}: OR-exact by shard (capture container -> replay container) ==")
        by = defaultdict(lambda: [0, 0, 0, 0, 0])
        for r in rows:
            k = by[(shard[r["request_id"]], r["capture_task_id"], r["replay_task_id"])]
            k[0] += int(r["or_exact"])
            k[1] += 1
            live = r["stratum"] == "tool_live"
            k[2] += int(r["or_exact"]) if not live else 0
            k[3] += 0 if live else 1
            k[4] += int(r["pr"])
        for key in sorted(by):
            k = by[key]
            P(f"  shard {key[0]} {short(key[1])} -> {short(key[2])}: OR-exact {k[0]}/{k[1]} = {k[0]/k[1]:.3f}; PR {k[4]}/{k[1]}; "
              f"excluding tool_live {k[2]}/{k[3]}; tool_live {k[0]-k[2]}/{k[1]-k[3]}")
        rates = [k[0] / k[1] for k in by.values()]
        P(f"  shards {len(by)}; capture containers {len({k[1] for k in by})}; replay containers {len({k[2] for k in by})}; "
          f"container pairs {len({(k[1], k[2]) for k in by})}; per-shard rate min {min(rates):.3f} max {max(rates):.3f}; "
          f"total {sum(k[0] for k in by.values())}/{sum(k[1] for k in by.values())}; "
          f"shards with every non-tool_live request exact: {sum(k[2] == k[3] for k in by.values())}/{len(by)}")
        cp = defaultdict(lambda: [0, 0])
        for key, k in by.items():
            cp[(key[1], key[2])][0] += k[0]
            cp[(key[1], key[2])][1] += k[1]
        P("  by container pair: " + "; ".join(f"{short(a)}->{short(b)} {k}/{n}" for (a, b), (k, n) in sorted(cp.items())))
        if tier == "t0u":
            live = [r for r in rows if r["stratum"] == "tool_live"]
            bs = defaultdict(lambda: [0, 0])
            for r in live:
                bs[(shard[r["request_id"]], r["sub"])][0] += int(r["or_exact"])
                bs[(shard[r["request_id"]], r["sub"])][1] += 1
            P("  tool_live by shard and tool: " + "; ".join(f"{sh}/{sub} {k}/{n}" for (sh, sub), (k, n) in sorted(bs.items())))

for arm in ("p0_det", "p0_real"):
    S = scores(f"p0_{arm}")
    cap = defaultdict(dict)
    for f in sorted(glob.glob(f"{RUN}/raw/{arm}/*.outputs.jsonl")):
        grp = os.path.basename(f).split(".")[0]
        for r in jl(f):
            cap[r["request_id"]] = grp
    P(f"\n== {arm}: consistency groups ==")
    by = defaultdict(lambda: defaultdict(int))
    for r in S:
        key = (cap[r["request_id"]], r["task_a"], r["task_b"], r["task_c"])
        by[key]["n"] += 1
        for c in ("a1_a2", "a1_a3", "a2_a3", "a1_b1", "a1_c1", "b1_c1"):
            by[key][c] += int(r[c])
    for key in sorted(by):
        d = by[key]
        P(f"  group {key[0]}: containers A {short(key[1])}, B {short(key[2])}, C {short(key[3])}; requests {d['n']}; "
          + "; ".join(f"{c} {d[c]}/{d['n']}" for c in ("a1_b1", "a1_c1", "b1_c1", "a1_a2", "a1_a3", "a2_a3")))
    P(f"  groups {len(by)}; distinct containers {len({t for k in by for t in k[1:]})}; cross-container comparisons "
      f"{sum(d[c] for d in by.values() for c in ('a1_b1', 'a1_c1', 'b1_c1'))}/{3 * sum(d['n'] for d in by.values())}")
    st = defaultdict(lambda: [0, 0])
    for r in S:
        st[r["stratum"]][0] += int(r["a1_b1"]) + int(r["a1_c1"]) + int(r["b1_c1"])
        st[r["stratum"]][1] += 3
    P("  by stratum (cross-container comparisons): " + "; ".join(f"{s} {k}/{n}" for s, (k, n) in sorted(st.items())))
