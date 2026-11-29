"""A3 POST HOC, not pre-registered. Throughput and latency from the capture timestamps (t_start, t_end per model call),
per model and engine layout: c = batch-invariant, 16 in flight; d = default, 16 in flight; a = default, one in flight;
c1 = batch-invariant, one in flight (r_seed, small model only, temperature 0.7 so its outputs differ).
Busy interval of a shard job = first t_start to last t_end of its calls. Token counts are the engine-reported
gen_ai.usage.* values in the capture spans."""
from a_common import *
P = Tee("a30_throughput.txt")
W = workload()
ARMS = {"1.5B": [("main", "c  batch-invariant, 16 in flight"), ("r_conc", "d  default, 16 in flight"),
                 ("seqref", "a  default, 1 in flight"), ("r_seed", "c1 batch-invariant, 1 in flight (temp 0.7)")],
        "7B": [("main_real", "c  batch-invariant, 16 in flight"), ("r_conc_real", "d  default, 16 in flight"),
               ("seqref_real", "a  default, 1 in flight"), ("seqref_real_nopc", "a  default, 1 in flight, prefix cache off")]}
data = {}
for model, arms in ARMS.items():
    P(f"\n== {model} ==")
    P("  layout | arm | shard jobs | containers | requests | calls | busy s (sum over shard jobs) | requests/s | calls/s | output tok/s | output chars/s | "
      "max in flight | call latency s mean / p50 / p95 | request latency s mean / p50 / p95 | ms per output token (call latency / output tokens, median)")
    for arm, lab in arms:
        cap = capture(arm)
        U = usage(arm)
        rows = [c for cs in cap.values() for c in cs]
        jobs = defaultdict(list)
        for c in rows:
            jobs[(c["_shard"], c["task_id"])].append(c)
        busy = sum(max(c["t_end"] for c in v) - min(c["t_start"] for c in v) for v in jobs.values())
        mx = 0
        for v in jobs.values():
            ev = sorted([(c["t_start"], 1) for c in v] + [(c["t_end"], -1) for c in v])
            cur = 0
            for _, d in ev:
                cur += d
                mx = max(mx, cur)
        for c in rows:
            c["_tok"] = U.get((c["request_id"], c["prompt_sha256"]), (None, None))
        otok = sum(c["_tok"][1] for c in rows if c["_tok"][1] is not None)
        miss = sum(c["_tok"][1] is None for c in rows)
        chars = sum(len(c["output_text"]) for c in rows)
        lat = [c["t_end"] - c["t_start"] for c in rows]
        rlat = [max(c["t_end"] for c in cs) - min(c["t_start"] for c in cs) for cs in cap.values()]
        mpt = [1000 * (c["t_end"] - c["t_start"]) / c["_tok"][1] for c in rows if c["_tok"][1]]
        data[arm] = dict(cap=cap, busy=busy, otok=otok, n=len(cap))
        P(f"  {lab} | {arm} | {len(jobs)} | {len({k[1] for k in jobs})} | {len(cap)} | {len(rows)} | {busy:.1f} | {len(cap)/busy:.2f} | {len(rows)/busy:.2f} | "
          f"{otok/busy:.0f} | {chars/busy:.0f} | {mx} | {statistics.mean(lat):.2f} / {pct(lat, .5):.2f} / {pct(lat, .95):.2f} | "
          f"{statistics.mean(rlat):.2f} / {pct(rlat, .5):.2f} / {pct(rlat, .95):.2f} | {pct(mpt, .5):.1f}" + (f" (token count missing for {miss} calls)" if miss else ""))
        P("      per shard job: " + "; ".join(
            f"{sh}@{short(t)} {len({c['request_id'] for c in v})} req in {max(c['t_end'] for c in v) - min(c['t_start'] for c in v):.1f}s"
            for (sh, t), v in sorted(jobs.items())))
    # matched comparison on identical request ids and identical first-call prompts
    a_c, a_d, a_a = arms[0][0], arms[1][0], arms[2][0]
    common = set(data[a_c]["cap"]) & set(data[a_d]["cap"]) & set(data[a_a]["cap"])
    same_prompt = [r for r in common if data[a_c]["cap"][r][0]["prompt_sha256"] == data[a_d]["cap"][r][0]["prompt_sha256"] == data[a_a]["cap"][r][0]["prompt_sha256"]]
    P(f"  matched on request id: {len(common)} requests are in all three arms ({a_c}, {a_d}, {a_a}); first-call prompt identical in {len(same_prompt)}")
    for arm in (a_c, a_d, a_a):
        l = [data[arm]["cap"][r][0]["t_end"] - data[arm]["cap"][r][0]["t_start"] for r in same_prompt]
        tok = [data[arm]["cap"][r][0]["_tok"][1] for r in same_prompt]
        P(f"     {arm}: first-call latency mean {statistics.mean(l):.2f} s, p50 {pct(l, .5):.2f}, p95 {pct(l, .95):.2f}; output tokens of those calls {sum(t for t in tok if t)}")
    r1 = [(data[a_c]["cap"][r][0]["t_end"] - data[a_c]["cap"][r][0]["t_start"]) / max(1e-9, data[a_d]["cap"][r][0]["t_end"] - data[a_d]["cap"][r][0]["t_start"]) for r in same_prompt]
    P(f"     paired ratio of first-call latency, batch-invariant 16 in flight / default 16 in flight: median {pct(r1, .5):.2f}, p10 {pct(r1, .1):.2f}, p90 {pct(r1, .9):.2f}")
    P(f"     throughput ratio default-16 / batch-invariant-16: requests/s {(data[a_d]['n']/data[a_d]['busy'])/(data[a_c]['n']/data[a_c]['busy']):.2f}, "
      f"output tokens/s {(data[a_d]['otok']/data[a_d]['busy'])/(data[a_c]['otok']/data[a_c]['busy']):.2f}")
    P(f"     throughput ratio default-16 / default-1: output tokens/s {(data[a_d]['otok']/data[a_d]['busy'])/(data[a_a]['otok']/data[a_a]['busy']):.2f}; "
      f"batch-invariant-16 / default-1: {(data[a_c]['otok']/data[a_c]['busy'])/(data[a_a]['otok']/data[a_a]['busy']):.2f}")
    # the S1000 subset of the batch-invariant arm only (same request population as the other arms), tokens
    sub = [c for r in common for c in data[a_c]["cap"][r]]
    P(f"     batch-invariant arm restricted to the matched requests: {len(sub)} calls, output tokens {sum(c['_tok'][1] or 0 for c in sub)}; "
      f"default-16 arm on the same requests: {sum((c['_tok'][1] or 0) for r in common for c in data[a_d]['cap'][r])} output tokens")
