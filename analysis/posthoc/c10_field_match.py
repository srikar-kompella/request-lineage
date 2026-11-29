"""C1 POST HOC, not pre-registered. Retrospective field-match table.
For every capture engine / replay engine pair of the run: the value of each completed-record field on both sides,
which fields were equal, which differed, and the exact-match count with the prompt held fixed
(T1 where the arm has a T1 replay, else the T0u requests whose prompt was rebuilt, pr = 1). Counts come from scores/<arm>.csv.
Then the contingency: all fields equal / exactly one differs / more than one differs, by serving mode.

Unit: an ENGINE pair (capture engine start, replay engine start), per replay arm and replay shard. A container that restarted
an engine counts as a new engine. Requests are attributed to the engine that generated the compared output
(generated_by_task plus the engine of that task and model alive at the generation time), so copied rows are never counted
under a container that did not generate them. Arms whose prompt-fixed rows are all copies (f_corpus, p4) are listed, not counted.
"""
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from c_common import *
P = Tee("c10_field_match.txt")
F = engine_facts()
AT = EngineAt(F)
SF = side_files()

# generation events: (task, share_key) -> t_start (earliest) so that copied rows can be traced to their generating engine
GEN = {}
for g in gens():
    if g["_src"] == "replay":
        k = (g["task_id"], g["share_key"])
        GEN[k] = min(GEN.get(k, 9e18), g["t_start"])

# ---- fields. source of each value is named in SRC (printed in the legend)
ENG_FIELDS = [   # (label, group, getter on engine facts)
    ("engine name", "I", lambda f: f["engine_name"]),
    ("engine version", "I", lambda f: (f["engine_version"], f["log_engine_version"])),
    ("prefix-cache flag", "I", lambda f: f["prefix_caching"]),
    ("top_k (engine applied)", "I", lambda f: f["top_k"]),
    ("repetition_penalty (engine applied)", "I", lambda f: f["repetition_penalty"]),
    ("batch-invariant, requested", "II", lambda f: f["bi_requested"]),
    ("batch-invariant, engine env", "II", lambda f: f["bi_actual"]),
    ("GPU class", "II", lambda f: f["gpu_name"]),
    ("driver", "II", lambda f: f["driver"]),
    ("model repo", "II", lambda f: f["model_repo"]),
    ("model revision", "II", lambda f: f["model_revision"]),
    ("chat template proxy (tokenizer snapshot path, tokenizer revision, content format)", "I*", lambda f: (f["log_tokenizer_path"], f["log_tokenizer_revision"], f["chat_template_format"])),
    ("attention backend", "III", lambda f: f["attn_backend"]),
    ("FlashAttention version", "III", lambda f: f["flashattn_ver"]),
    ("compiled-artifact variant", "III", lambda f: f["variant"]),
    ("compiled-artifact component B", "III", lambda f: f["variant"] in ("B", "A+B")),
    ("compile-cache key", "III", lambda f: f["compile_cache_dir"]),
    ("engine --seed", "III", lambda f: f["engine_seed"]),
    ("dtype", "III", lambda f: f["dtype"]),
    ("engine env (VLLM_*)", "III", lambda f: f["vllm_env"]),
]
CLIENT_FIELDS = [("in-flight", "I"), ("temperature", "II"), ("top_p", "II"), ("max_tokens", "II"), ("seed (per request)", "II")]
COMPLETED = {"I", "II"}   # groups that make up the completed record; I* is the proxy for the template digest


def collect(arm, tier, prompt_fixed_only):
    """-> dict pair -> stats. pair = (arm, replay shard, capture engine, replay engine)."""
    cap_arm = CAPTURE_OF[arm]
    cap = capture(cap_arm)
    rep = replay(arm, tier)
    sc = {r["request_id"]: r for r in scores(arm) if r["tier"] == tier}
    out = defaultdict(lambda: dict(n=0, exact=0, n_all=0, exact_all=0, copied=0, dec_same=0, seed_same=0, dec=set(), strata=Counter(), ex_strata=Counter()))
    for rid, rr in rep.items():
        s = sc[rid]
        cc = cap[rid]
        ce = {AT(c["task_id"], c["model_repo"], c["t_start"]) for c in cc}
        assert len(ce) == 1, (arm, rid, ce)
        res = set()
        own = True
        for r in rr:
            if r["output_text"] is None:
                continue
            t = r["t_start"] if r["shared_from"] is None else GEN[(r["generated_by_task"], r["share_key"])]
            res.add(AT(r["generated_by_task"], r["model_repo"], t))
            if r["shared_from"] is not None and not r["shared_from"].startswith(arm + "/"):
                own = False
        assert len(res) == 1, (arm, rid, res)
        d = out[(arm, rr[0]["_shard"], ce.pop(), res.pop())]
        d["n_all"] += 1
        d["exact_all"] += int(s["or_exact"])
        if not own:
            d["copied"] += 1
        fixed = int(s["pr"]) == 1
        if fixed or not prompt_fixed_only:
            if own:
                d["n"] += 1
                d["exact"] += int(s["or_exact"])
                d["strata"][s["stratum"]] += 1
                d["ex_strata"][s["stratum"]] += int(s["or_exact"])
        d["dec_same"] += all(r["decoding"] == c["decoding"] for r, c in zip(rr, cc))
        d["seed_same"] += all(r["seed"] == c["seed"] for r, c in zip(rr, cc))
        d["dec"].add(canon(rr[0]["decoding"]))
    return out


PAIRS = {}
for arm in T1_ARMS:
    PAIRS.update(collect(arm, "t1", False))
for arm in T0U_ONLY_ARMS:
    PAIRS.update(collect(arm, "t0u", True))


def compare(key, d):
    arm, sh, ce, re_ = key
    a, b = F[ce], F[re_]
    eqs, diffs, vals = [], [], {}
    for label, grp, get in ENG_FIELDS:
        va, vb = get(a), get(b)
        vals[label] = (va, vb)
        (eqs if va == vb else diffs).append((label, grp))
    ia = in_flight_of("capture", CAPTURE_OF[arm], a["task"], SF)
    ib = in_flight_of("replay", arm, key_task(arm, sh, b), SF)
    vals["in-flight"] = (ia, ib)
    (eqs if ia == ib else diffs).append(("in-flight", "I"))
    same_dec = d["dec_same"] == d["n_all"]
    for lab in ("temperature", "top_p", "max_tokens"):
        (eqs if same_dec else diffs).append((lab, "II"))
    (eqs if d["seed_same"] == d["n_all"] else diffs).append(("seed (per request)", "II"))
    return eqs, diffs, vals


def key_task(arm, sh, b):
    """the task that ran this replay shard (its sidecar holds the window); equals the generating task for own rows"""
    cands = [t for (k, a, s, t) in SF if k == "replay" and a == arm and s == sh]
    return cands[0]


P("LEGEND. Source of each value.")
P("  engine name, engine version: sidecars/engine.<task>.<k>.json (engine, vllm_version) and the log line 'Initializing a V1 LLM engine (v...)'")
P("  batch-invariant requested: engine record batch_invariant_requested (the plan). engine env: batch_invariant_actual, read by the harness")
P("     from /proc/<pid>/environ of the engine process (env_source = proc on all 76 engines)")
P("  prefix-cache flag: enable_prefix_caching=... in the engine's config log line")
P("  top_k, repetition_penalty: engine log line 'Default vLLM sampling parameters have been overridden by the model's generation_config.json: {...}'")
P("     (the client never sent them; no per-request sampling parameters are logged by the engine)")
P("  temperature, top_p, max_tokens, seed: the 'decoding' and 'seed' fields of the capture rows (raw/<arm>/*.outputs.jsonl) and replay rows")
P("     (replay/<arm>/<tier>/*.jsonl), i.e. what the client sent on each side")
P("  in-flight: capture sidecar raw/<arm>/<shard>.engine.<task>.json field in_flight; replay sidecar replay/<arm>/_<shard>.engine.<task>.json field window")
P("  GPU class, driver: engine record gpu (nvidia-smi). model repo, revision: engine record, confirmed by the snapshot path in the log")
P("  chat template: NO digest recoverable (no template text or hash in any log or file of the run). Proxy: the tokenizer snapshot path")
P("     and tokenizer_revision of the engine config line and 'chat template content format' line")
P("  application/harness version: NOT RECORDED anywhere (sidecars give Python 3.11.12 only). Not compared.")
P("  attention backend, FlashAttention version, compiled-artifact size, compile-cache key: engine log")
P("  Groups: I = the eight fields absent from the record; II = fields the record already holds; I* = proxy for a group I field;")
P("          III = not in the completed record at all.")

P("\n== engines: 76 records; distribution of each field over the 76 ==")
for label, grp, get in ENG_FIELDS:
    c = Counter(str(get(f)) for f in F.values())
    P(f"  [{grp:3s}] {label}: " + ("; ".join(f"{v[:110]} x{n}" for v, n in c.most_common())))

P("\n== pair table: one row per (replay arm, replay shard, capture engine, replay engine) ==")
P("n = requests with the prompt held fixed and the compared output generated in this arm; exact = OR-exact of scores/<arm>.csv")
ROWS = []
for key in sorted(PAIRS):
    d = PAIRS[key]
    arm, sh, ce, re_ = key
    eqs, diffs, vals = compare(key, d)
    a, b = F[ce], F[re_]
    dstar = [l for l, g in diffs if g == "I*"]
    dc = [l for l, g in diffs if g in COMPLETED] + (["chat template (model files, proxy)"] if dstar else [])
    d3 = [l for l, g in diffs if g == "III"]
    mode = "batch-invariant" if a["bi_actual"] and b["bi_actual"] else "default" if not a["bi_actual"] and not b["bi_actual"] else "mixed"
    model = a["model_repo"].split("/")[-1]
    row = dict(arm=arm, shard=sh, cap=ce, rep=re_, mode=mode, model=model, n=d["n"], exact=d["exact"], n_all=d["n_all"], exact_all=d["exact_all"],
               copied=d["copied"], diff_completed=dc, diff_proxy=dstar, diff_other=d3, vals=vals, n_equal=len(eqs),
               strata=dict(d["strata"]), ex_strata=dict(d["ex_strata"]))
    ROWS.append(row)
    P(f"\n{arm:17s} shard {sh}  cap ...{a['task'][-6:]}.{a['k']} -> rep ...{b['task'][-6:]}.{b['k']}  [{model}, {mode}]")
    P(f"    prompt-fixed own requests: {d['exact']}/{d['n']} exact   (all requests of the pair: {d['exact_all']}/{d['n_all']}; copied from another arm: {d['copied']})")
    P(f"    in-flight {vals['in-flight'][0]} -> {vals['in-flight'][1]}; prefix cache {vals['prefix-cache flag'][0]} -> {vals['prefix-cache flag'][1]}; "
      f"top_k {vals['top_k (engine applied)'][0]} -> {vals['top_k (engine applied)'][1]}; rep. penalty {vals['repetition_penalty (engine applied)'][0]} -> {vals['repetition_penalty (engine applied)'][1]}; "
      f"GPU {a['gpu_name'].replace('NVIDIA ', '')} -> {b['gpu_name'].replace('NVIDIA ', '')}; driver {a['driver']} -> {b['driver']}; FA {a['flashattn_ver']} -> {b['flashattn_ver']}; "
      f"artifact {a['variant']} ({a['artifact_bytes'] or '-'}) -> {b['variant']} ({b['artifact_bytes'] or '-'}); client decoding {sorted(d['dec'])}")
    P(f"    completed-record fields that differ: {dc or 'none'};  template proxy differs: {bool(dstar)};  other logged differences: {d3 or 'none'}")
json.dump(ROWS, open(os.path.join(OUT, "c10_pairs.json"), "w"), indent=1, default=str)

# ---- aggregated to engine pairs per arm (shards merged)
P("\n\n== engine pairs per arm (shards merged) ==")
AGG = defaultdict(lambda: dict(n=0, exact=0, shards=[], n_all=0, exact_all=0))
for r in ROWS:
    k = (r["arm"], r["cap"], r["rep"])
    g = AGG[k]
    g["n"] += r["n"]; g["exact"] += r["exact"]; g["shards"].append(r["shard"]); g["n_all"] += r["n_all"]; g["exact_all"] += r["exact_all"]
    g.update(mode=r["mode"], model=r["model"], dc=tuple(r["diff_completed"]), d3=tuple(r["diff_other"]), proxy=bool(r["diff_proxy"]), vals=r["vals"])
P("arm | model | mode | capture engine | replay engine | shards | exact/n prompt-fixed | completed-record fields differing | other differences")
for (arm, ce, re_), g in sorted(AGG.items()):
    P(f"{arm} | {g['model']} | {g['mode']} | ...{ce[-8:]} | ...{re_[-8:]} | {','.join(g['shards'])} | {g['exact']}/{g['n']} | "
      f"{', '.join(g['dc']) or 'none'} | {', '.join(g['d3']) or 'none'}")

# ---- contingency
def norm_set(dc):
    """collapse field labels to completed-record fields (model repo + revision = one field 'model'; bi requested/env = one)"""
    m = {"model repo": "model (repo, revision)", "model revision": "model (repo, revision)", "batch-invariant, requested": "batch-invariant flag",
         "batch-invariant, engine env": "batch-invariant flag", "top_k (engine applied)": "top_k",
         "repetition_penalty (engine applied)": "repetition_penalty", "GPU class": "GPU class"}
    return tuple(sorted({m.get(x, x) for x in dc}))


P("\n\n== CONTINGENCY over engine pairs with at least one prompt-fixed own request ==")
P("'completed-record fields' = engine name, engine version, in-flight, prefix-cache flag, top_k, repetition_penalty (group I, six of the eight;")
P("application version and chat-template digest are not recoverable and are NOT part of this comparison), plus batch-invariant flag,")
P("temperature, top_p, max_tokens, seed, GPU class, driver, model repo and revision (group II).")
for mode in ("batch-invariant", "default"):
    P(f"\n-- {mode} mode (both sides) --")
    cells = defaultdict(lambda: dict(pairs=0, n=0, exact=0, all_exact_pairs=0, arms=Counter(), rows=[]))
    for (arm, ce, re_), g in AGG.items():
        if g["mode"] != mode or g["n"] == 0:
            continue
        ns = norm_set(g["dc"])
        c = cells[ns]
        c["pairs"] += 1; c["n"] += g["n"]; c["exact"] += g["exact"]; c["all_exact_pairs"] += int(g["exact"] == g["n"]); c["arms"][arm] += 1
        c["rows"].append((arm, ce, re_, g))
    for ns in sorted(cells, key=lambda s: (len(s), s)):
        c = cells[ns]
        lab = "ALL completed-record fields equal" if not ns else ("exactly ONE differs: " + ns[0] if len(ns) == 1 else f"{len(ns)} differ: " + ", ".join(ns))
        P(f"  {lab}")
        P(f"      engine pairs {c['pairs']} (fully exact pairs {c['all_exact_pairs']}); requests {c['n']}; exact {c['exact']} = {c['exact']/c['n']:.4f}; arms {dict(c['arms'])}")
        # split by other (group III) differences
        sub = defaultdict(lambda: [0, 0, 0, 0])
        for arm, ce, re_, g in c["rows"]:
            k = g["d3"]
            sub[k][0] += 1; sub[k][1] += g["n"]; sub[k][2] += g["exact"]; sub[k][3] += int(g["exact"] == g["n"])
        for k, (p_, n_, e_, f_) in sorted(sub.items()):
            P(f"         of which fields outside the completed record differing = {list(k) or 'none'}: pairs {p_} (fully exact {f_}), requests {n_}, exact {e_} = {e_/n_:.4f}")

# distinct engines / containers behind the all-equal cells
for mode in ("batch-invariant", "default"):
    rows = [(arm, ce, re_, g) for (arm, ce, re_), g in AGG.items() if g["mode"] == mode and g["n"] and not g["dc"]]
    eng = {ce for _, ce, _, _ in rows} | {re_ for _, _, re_, _ in rows}
    cont = {F[e]["task"] for e in eng}
    dp = {(ce, re_) for _, ce, re_, _ in rows}
    cp = {(F[ce]["task"], F[re_]["task"]) for _, ce, re_, _ in rows}
    P(f"\n{mode}: all-equal cell rests on {len(rows)} arm-level engine pairs = {len(dp)} distinct engine pairs = {len(cp)} distinct container pairs, "
      f"{len(eng)} engine starts in {len(cont)} containers")
    for model in sorted({g["model"] for *_, g in rows}):
        r2 = [x for x in rows if x[3]["model"] == model]
        P(f"     {model}: pairs {len(r2)}, requests {sum(g['n'] for *_, g in r2)}, exact {sum(g['exact'] for *_, g in r2)}, "
          f"fully exact pairs {sum(g['exact'] == g['n'] for *_, g in r2)}")

P("\n== arms not counted above and why ==")
for (arm, ce, re_), g in sorted(AGG.items()):
    if g["n"] == 0:
        P(f"  {arm} ...{ce[-8:]} -> ...{re_[-8:]}: 0 prompt-fixed own requests (all {g['n_all']} requests of the pair: {g['exact_all']} exact; "
          f"prompt changed by design or rows copied from another arm)")
P("  p4: every row is a copy of a main or f_model generation (0 own generations); p3 survivor replays are not in this copy of the run.")

# ---- markdown pair table for EXTRA_ANALYSES_C.md (per replay arm and replay shard)
def sh6(e):
    return e.split(".")[1][-6:] + "." + e.split(".")[2]


with open(os.path.join(OUT, "c10_pair_table.md"), "w") as fh:
    fh.write("| Arm | Shard | Capture engine | Replay engine | In flight | Prefix cache | top_k / rep. penalty | GPU | FlashAttn | Artifact variant | Completed-record fields differing | Other logged differences | Exact / n |\n")
    fh.write("|---|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    for r in ROWS:
        if r["n"] == 0:
            continue
        a, b = F[r["cap"]], F[r["rep"]]
        v = r["vals"]
        def ab(x, y):
            return f"{x}" if x == y else f"{x} to {y}"
        fh.write(f"| {r['arm']} | {r['shard']} | {sh6(r['cap'])} | {sh6(r['rep'])} | {ab(*v['in-flight'])} | {ab(a['prefix_caching'], b['prefix_caching'])} | "
                 f"{ab(str(a['top_k']) + ' / ' + str(a['repetition_penalty']).replace('engine default (none logged)', 'none'), str(b['top_k']) + ' / ' + str(b['repetition_penalty']).replace('engine default (none logged)', 'none'))} | "
                 f"{ab(a['gpu_name'].replace('NVIDIA ', '').replace(' 80GB HBM3', ''), b['gpu_name'].replace('NVIDIA ', '').replace(' 80GB HBM3', ''))} | {ab(a['flashattn_ver'], b['flashattn_ver'])} | "
                 f"{ab(a['variant'], b['variant'])} | {', '.join(norm_set(r['diff_completed'])) or 'none'} | "
                 f"{', '.join(x for x in r['diff_other'] if x != 'compiled-artifact variant' or 'compiled-artifact component B' not in r['diff_other']) or 'none'} | {r['exact']}/{r['n']} |\n")
P(f"\nmarkdown table written: out/c10_pair_table.md ({sum(1 for r in ROWS if r['n'])} rows with prompt-fixed own requests; {len(ROWS)} rows in all)")
P(f"distinct (capture engine, replay engine) pairs with prompt-fixed own requests: {len({(r['cap'], r['rep']) for r in ROWS if r['n']})}; "
  f"distinct container pairs: {len({(F[r['cap']]['task'], F[r['rep']]['task']) for r in ROWS if r['n']})}; "
  f"requests: {sum(r['n'] for r in ROWS)}; exact: {sum(r['exact'] for r in ROWS)}")
