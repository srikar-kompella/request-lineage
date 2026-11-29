"""The Modal driver's plan (modal_app/plan.py): coverage of every arm, rules, priorities,
GPU limits and the estimate. Pure Python, no modal, no network."""
import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS / "modal_app"))

import plan as P  # noqa: E402
from common.arms import CAPTURE_ARMS, REPLAY_ARMS, REPLAY_ORDER, SHARE_FROM  # noqa: E402
from common import constants as C  # noqa: E402


@pytest.fixture(params=[False, True], ids=["main", "smoke"])
def plan(request):
    return P.build_plan(smoke=request.param)


def arms_in(plan) -> set[str]:
    out = set()
    for j in plan.jobs:
        if j["kind"] == "p3":
            out.update(j["params"]["arms"])
        elif j["arm"]:
            out.add(j["arm"])
    return out


def test_every_arm_is_planned(plan):
    planned = arms_in(plan)
    for arm, cfg in CAPTURE_ARMS.items():
        if cfg.get("smoke_only") and not plan.smoke:
            assert arm not in planned
        else:
            assert arm in planned, arm
    for arm in REPLAY_ARMS:
        assert arm in planned, arm


def test_every_planned_arm_maps_to_a_rule(plan):
    for j in plan.jobs:
        assert j["rule"], j["id"]
        for arm in (j["params"].get("arms") or ([j["arm"]] if j["arm"] else [])):
            cfg = CAPTURE_ARMS.get(arm) if j["kind"] in ("capture", "p0", "process") else REPLAY_ARMS.get(arm)
            assert cfg and cfg.get("rule"), (j["id"], arm)


def test_dependencies_acyclic_and_prepare_first(plan):
    seen, order = set(), []
    jobs = {j["id"]: j for j in plan.jobs}

    def visit(jid, stack=()):
        assert jid not in stack, f"cycle through {jid}"
        if jid in seen:
            return
        for d in jobs[jid]["depends_on"]:
            visit(d, stack + (jid,))
        seen.add(jid)
        order.append(jid)
    for jid in jobs:
        visit(jid)
    assert order[0] == "prepare"
    assert all("prepare" in _ancestors(jobs, jid) for jid in jobs if jid != "prepare")
    assert set(jobs["score"]["depends_on"]) == set(jobs) - {"score"}


def _ancestors(jobs, jid):
    out, stack = set(), [jid]
    while stack:
        for d in jobs[stack.pop()]["depends_on"]:
            if d not in out:
                out.add(d)
                stack.append(d)
    return out


def test_replays_wait_for_injection_records_and_shares(plan):
    jobs = {j["id"]: j for j in plan.jobs}
    for j in plan.jobs:
        if j["kind"] != "replay":
            continue
        anc = _ancestors(jobs, j["id"])
        cap = REPLAY_ARMS[j["arm"]]["capture"]
        assert "inject_stores" in anc
        assert any(a.startswith(f"process.{cap}.") for a in anc), j["id"]
        for src in SHARE_FROM.get(j["arm"], []):
            assert all(x in anc for x in jobs if x.startswith(f"replay.{src}.")), (j["id"], src)
        # placement: a replay must avoid every container that captured its arm's requests
        assert set(j["distinct_from"]) == {x for x in jobs if x.split(".")[1:2] == [cap] and jobs[x]["kind"] in ("capture", "p0")}


def test_captures_never_depend_on_injection(plan):
    jobs = {j["id"]: j for j in plan.jobs}
    for j in plan.jobs:
        if j["kind"] in ("capture", "p0"):
            assert "inject_stores" not in _ancestors(jobs, j["id"])


def test_priority_order_of_amendment_A3():
    p = P.build_plan()
    pr = {}
    for j in p.jobs:
        if j["kind"] in ("capture", "replay", "p0"):
            pr.setdefault((j["kind"], j["arm"]), j["priority"])
    assert pr[("capture", "main")] == pr[("p0", "p0_det")] == 1
    assert pr[("replay", "main")] == 2
    assert pr[("capture", "main_real")] == pr[("replay", "main_real")] == pr[("p0", "p0_real")] == 3
    assert {pr[("replay", a)] for a in ("f_model", "f_corpus", "f_template", "f_all", "f_hardware", "f_hardware_real")} == {4}
    assert {pr[("replay", a)] for a in ("seqref", "r_conc", "r_conc_real", "r_seed")} == {5}
    assert pr[("replay", "p4")] == 6
    assert {j["priority"] for j in p.jobs if j["kind"] == "p3"} == {7}
    assert p.job("score")["priority"] == max(j["priority"] for j in p.jobs)


def test_gpu_functions_never_exceed_ten_in_one_stage():
    for stage, fns in P.STAGE_FUNCTIONS.items():
        assert sum(P.FUNCTIONS[f]["max_containers"] for f in fns) <= P.GPU_LIMIT, stage
    gpu_fns = {f for f, c in P.FUNCTIONS.items() if c["gpu"]}
    assert gpu_fns == set().union(*P.STAGE_FUNCTIONS.values())
    assert all(c["max_containers"] <= P.GPU_LIMIT for c in P.FUNCTIONS.values() if c["gpu"])


def test_jobs_use_known_functions_and_their_gpu(plan):
    for j in plan.jobs:
        assert j["function"] in P.FUNCTIONS
        assert j["gpu"] == P.FUNCTIONS[j["function"]]["gpu"]
        if j["kind"] == "replay":
            assert j["gpu"] == REPLAY_ARMS[j["arm"]]["gpu"]
        if j["kind"] in ("capture", "p0"):
            assert j["gpu"] == CAPTURE_ARMS[j["arm"]]["gpu"]


def test_p0_groups_run_in_three_different_functions(plan):
    for j in plan.jobs:
        if j["kind"] == "p0":
            assert j["function"] == P.P0_GROUP_FUNCTION[j["params"]["group"]]
    assert len(set(P.P0_GROUP_FUNCTION.values())) == 3
    caps = {f for f, c in P.FUNCTIONS.items() if f.startswith("cap")}
    reps = {f for f, c in P.FUNCTIONS.items() if f.startswith("rep")}
    assert not caps & reps     # capture and replay never share a Modal function, so never a container


def test_engine_models_follow_the_arm():
    p = P.build_plan()
    eng = {j["arm"]: j["engine"] for j in p.jobs if j["kind"] == "replay"}
    assert eng["f_model"]["models"] == ["qwen3-1.7b"] and eng["f_all"]["models"] == ["qwen3-1.7b"]
    assert eng["p4"]["models"] == ["qwen2.5-1.5b", "qwen3-1.7b"]
    assert eng["main_real"]["models"] == ["qwen2.5-7b"]
    assert eng["seqref"]["batch_invariant"] is False and eng["main"]["batch_invariant"] is True


def test_shard_sizes_and_smoke():
    main = P.build_plan()
    caps = [j for j in main.jobs if j["kind"] == "capture" and j["arm"] == "main"]
    assert len(caps) == 8 and sum(j["n_requests"] for j in caps) == 4000
    assert sum(j["n_requests"] for j in main.jobs if j["kind"] == "replay" and j["arm"] == "main_real") == 1000
    smoke = P.build_plan(smoke=True)
    assert smoke.smoke_k == 40
    for j in smoke.jobs:
        if j["kind"] in ("capture", "replay"):
            # A11 (D8): at least 10 requests per stratum, so 50 per arm for k = 40 (was 40)
            assert j["n_requests"] == 50 and j["id"].endswith(".all"), j["id"]
        if j["kind"] == "p0" and j["arm"].startswith("consistency"):
            assert j["n_requests"] == 100


def test_resolve_uses_real_shard_lists():
    p = P.build_plan(smoke=True)
    lists = {k: {"003": 7, "005": 0, "001": 2} for k in P.synthetic_shard_lists(True)}
    r = p.resolve(lists)
    assert not r.estimated
    j = r.job("capture.main.all")
    assert j["shards"] == ["001", "003"] and j["n_requests"] == 9


def test_estimate_is_positive_and_prices_applied():
    e = P.estimate(P.build_plan())
    assert e["dollars"] > 0 and set(e["gpu_seconds_by_class"]) == {"H100", "L4"}
    h = e["gpu_seconds_by_class"]["H100"] / 3600 * P.PRICES["H100"]
    assert abs(h - e["dollars_by_class"]["H100"]) < 0.02
    assert "ESTIMATE" in P.format_plan(P.build_plan(smoke=True))


def test_unknown_arm_fails_loudly(monkeypatch):
    monkeypatch.setitem(REPLAY_ARMS, "new_arm", dict(REPLAY_ARMS["f_model"]))
    with pytest.raises(KeyError, match="new_arm"):
        P.build_plan()
    assert REPLAY_ORDER  # untouched


def test_one_at_a_time_arms_run_in_four_shards():
    """r_seed, seqref and seqref_real (one request in flight) are split into 4 shards each in the
    main run, so their shards run in parallel containers; the smoke run keeps one job per arm (D13)."""
    from common.constants import ONE_AT_A_TIME_SHARDS
    main, smoke = P.build_plan(smoke=False), P.build_plan(smoke=True)
    for arm in ("r_seed", "seqref", "seqref_real"):
        for kind in ("capture", "replay"):
            jobs = [j for j in main.jobs if j["kind"] == kind and j["arm"] == arm]
            assert len(jobs) == ONE_AT_A_TIME_SHARDS == 4, (arm, kind)
            assert sum(j["n_requests"] for j in jobs) == 1000
            assert len([j for j in smoke.jobs if j["kind"] == kind and j["arm"] == arm]) == 1
    e = P.estimate(main)
    assert e["wall_minutes_lower_bound"] == max(e["wall_minutes_work_bound"], e["critical_path_minutes"])


# ------------------------------------------------------------------ amendment A11 (D3, D6, D7, D8)
def test_default_mode_arms_run_in_their_own_single_use_functions():
    """D3: capture and replay of every default-mode arm in functions used for nothing else, single-use,
    with no cross-arm replay sharing; batch-invariant arms never use those functions."""
    from common.arms import default_mode
    for plan in (P.build_plan(), P.build_plan(smoke=True)):
        dflt = {"cap_h100_dflt", "rep_h100_dflt"}
        for j in plan.jobs:
            if j["kind"] in ("capture", "replay"):
                cfg = CAPTURE_ARMS[j["arm"]] if j["kind"] == "capture" else REPLAY_ARMS[j["arm"]]
                if default_mode(cfg["layout"]):
                    assert j["function"] in dflt and j["single_engine"] is True, j["id"]
                    assert j["engine"]["batch_invariant"] is False
                    if j["kind"] == "replay":
                        assert not [d for d in j["depends_on"] if d.startswith("replay.")], j["id"]
                else:
                    assert j["function"] not in dflt, j["id"]
            elif j["gpu"]:
                assert j["function"] not in {"cap_h100_dflt", "rep_h100_dflt"}, j["id"]
        arms = {j["arm"] for j in plan.jobs if j["function"] in dflt}
        assert arms == {"seqref", "seqref_real", "seqref_real_nopc", "r_conc", "r_conc_real"}
    assert all(P.FUNCTIONS[f]["single_use"] for f in ("cap_h100_dflt", "rep_h100_dflt", "cap_h100_a", "cap_h100_b",
                                                       "cap_h100_c"))
    from common.arms import SHARE_FROM
    assert "r_conc" not in SHARE_FROM and "seqref_real" not in SHARE_FROM


def test_nopc_arm_asks_for_prefix_caching_off():
    """D6: seqref_real_nopc is M-real, S1000, layout a, prefix caching disabled, capture and replay."""
    p = P.build_plan()
    jobs = [j for j in p.jobs if j["arm"] == "seqref_real_nopc" and j["kind"] != "process"]
    assert {j["kind"] for j in jobs} == {"capture", "replay"}
    assert sum(j["n_requests"] for j in jobs if j["kind"] == "replay") == 1000
    for j in jobs:
        assert j["engine"] == {"models": ["qwen2.5-7b"], "batch_invariant": False, "flags": {"prefix_caching": False}}
    assert all("flags" not in j["engine"] for j in p.jobs if j["engine"] and j["arm"] == "seqref_real")


def test_p0_groups_have_their_own_containers():
    """D7: every P0 job of an arm is distinct from every other P0 job of that arm (all groups), and
    groups run in single-use functions."""
    p = P.build_plan()
    for arm in ("p0_det", "p0_real"):
        jobs = [j for j in p.jobs if j["kind"] == "p0" and j["arm"] == arm]
        ids = [j["id"] for j in jobs]
        assert len(jobs) == 3 * len({j["id"].rsplit(".", 1)[0] for j in jobs})
        for j in jobs:
            others = set(ids) - {j["id"]}
            linked = set(j["distinct_from"]) | {o["id"] for o in jobs if j["id"] in o["distinct_from"]}
            assert linked == others, j["id"]
            assert P.FUNCTIONS[j["function"]]["single_use"]
    assert len([j for j in p.jobs if j["kind"] == "p0" and j["arm"] == "p0_real"]) == 6     # two groups


def test_smoke_size_is_at_least_ten_per_stratum():
    from workload.build import smoke_counts
    pool = [{"stratum": st} for st, n in C.S1000.items() for _ in range(n)]
    counts = smoke_counts(pool, P.SMOKE_K)
    assert min(counts.values()) >= 10 and P.smoke_size() == sum(counts.values()) == 50
