"""The expected result pattern on the mock engine (docs/DESIGN.md, mock engine)."""
import glob
import json
from collections import defaultdict

from common.constants import P0_C_DET_MIN, P1_FACTOR
from conftest import read_csv, read_jsonl

PASS_STRATA = ["plain", "retrieval", "tool_derivable", "guardrail"]


def _rate(rows, key):
    xs = [float(r[key]) for r in rows if r[key] != ""]
    return sum(xs) / len(xs)


def _c_det(run):
    rows = read_csv(run / "scores" / "p0_p0_det.csv")
    return _rate([{"x": (float(r["a1_b1"]) + float(r["a1_c1"]) + float(r["b1_c1"])) / 3} for r in rows], "x")


def _cells(run, arm):
    cells = defaultdict(list)
    for r in read_csv(run / "scores" / f"{arm}.csv"):
        cells[(r["tier"], r["stratum"])].append(r)
    return cells


def test_p0_gate_passes_on_mock(tiny_run):
    run, s = tiny_run
    assert s["p0_det"]["c"] >= P0_C_DET_MIN and s["p0_det"]["c_within"] == 1.0
    assert s["p0_real"]["c"] == 1.0


def test_t0u_reconstructs_four_strata(tiny_run):
    run, _ = tiny_run
    c = _cells(run, "main")
    bar = P1_FACTOR * _c_det(run)
    for st in PASS_STRATA:
        assert _rate(c[("t0u", st)], "or_exact") >= bar, st
        assert _rate(c[("t0u", st)], "pr") == 1.0, st


def test_tool_live_fails_t0u_on_tool_result_and_passes_with_tool_results(tiny_run):
    run, _ = tiny_run
    c = _cells(run, "main")
    bar = P1_FACTOR * _c_det(run)
    rows = c[("t0u", "tool_live")]
    assert _rate(rows, "or_exact") < bar
    failing = [r for r in rows if r["pr"] != "1"]
    assert failing and all(r["first_failing_element"] == "tool_result" for r in failing)
    for rung in ("t0u+v", "t0u+p", "t0u+vp"):          # tiers that do not hold the tool results
        assert _rate(c[(rung, "tool_live")], "or_exact") < bar
    for rung in ("t0u+t", "t0u+vpt"):                   # tiers that do (A10 D3: t0u+t is single-element)
        assert _rate(c[(rung, "tool_live")], "or_exact") >= bar
        assert _rate(c[(rung, "tool_live")], "pr") == 1.0


def test_every_tier_of_main_is_replayed_for_every_request(tiny_run):
    """A10 D3: every tier is replayed for every request of main and main_real."""
    from common.constants import ALL_TIERS
    run, _ = tiny_run
    for arm in ("main", "main_real"):
        rows = read_csv(run / "scores" / f"{arm}.csv")
        ids = {r["request_id"] for r in rows}
        for tier in ALL_TIERS:
            assert {r["request_id"] for r in rows if r["tier"] == tier} == ids, (arm, tier)


def test_t0_pr_zero_everywhere_and_decision_path_complete(tiny_run):
    run, _ = tiny_run
    for arm in ("main", "main_real"):
        rows = [r for r in read_csv(run / "scores" / f"{arm}.csv") if r["tier"] == "t0"]
        assert rows and all(r["pr"] == "0" and r["or_exact"] == "0" and r["status"] == "unavailable" for r in rows)
        assert all(float(r["decision_path_completeness"]) == 1.0 for r in rows)
        assert all(0 < float(r["regen_token_share"]) < 1 for r in rows)


def test_t1_and_t2_rebuild_identical_prompts(tiny_run):
    run, _ = tiny_run
    for arm in ("main", "main_real"):
        by = {}
        for tier in ("t1", "t2"):
            rows = [r for f in sorted(glob.glob(str(run / "replay" / arm / tier / "*.jsonl"))) for r in read_jsonl(f)]
            by[tier] = {(r["request_id"], r["call_index"]): r["prompt_sha256"] for r in rows}
        assert by["t1"] == by["t2"] and all(by["t1"].values())
    rows = read_csv(run / "scores" / "main.csv")
    assert all(r["pr"] == "1" for r in rows if r["tier"] in ("t1", "t2"))


def test_floating_template_and_all_fail_everywhere(tiny_run):
    run, _ = tiny_run
    for arm in ("f_template", "f_all"):
        rows = read_csv(run / "scores" / f"{arm}.csv")
        assert rows and all(r["pr"] == "0" for r in rows)
        assert all(r["first_failing_element"] == "template" for r in rows)


def test_f_corpus_fails_only_where_a_passage_was_edited_or_deleted(tiny_run):
    run, _ = tiny_run
    man = json.loads((run / "inject" / "stores_manifest.json").read_text())
    honoured = {r["request_id"]: r for r in read_csv(run / "scores" / "main.csv") if r["tier"] == "t0u"}
    docs = {}
    for f in glob.glob(str(run / "records" / "main" / "t0" / "*.jsonl")):
        for rec in read_jsonl(f):
            for s in rec["spans"]:
                if "gen_ai.retrieval.documents" in s["attributes"]:
                    docs[rec["resource"]["lineage.request.id"]] = {d["id"] for d in s["attributes"]["gen_ai.retrieval.documents"]}
    for level, tier in (("e10", "t0u"), ("e05", "t0u@e05"), ("e20", "t0u@e20")):
        bad = set(man["corpus"]["edited"][level]) | set(man["corpus"]["deleted"])
        rows = [r for r in read_csv(run / "scores" / "f_corpus.csv") if r["tier"] == tier]
        assert rows
        for r in rows:
            hit = bool(docs.get(r["request_id"], set()) & bad)
            if hit:
                assert r["pr"] == "0" and r["first_failing_element"] == "passages", (tier, r["request_id"])
            else:
                assert r["pr"] == honoured[r["request_id"]]["pr"], (tier, r["request_id"])


def test_f_model_keeps_prompts_and_changes_outputs(tiny_run):
    run, _ = tiny_run
    rows = read_csv(run / "scores" / "f_model.csv")
    # Non-tool strata: same prompt, different model, so every output differs. (A tool request
    # can legitimately differ in its number of calls under another model.)
    single = [r for r in rows if not r["stratum"].startswith("tool")]
    assert single and all(r["pr"] == "1" and r["or_exact"] == "0" for r in single)


def test_erasure_leaves_survivors_unchanged_and_chain_verifying(tiny_run):
    run, s = tiny_run
    for cond in ("user", "tenant"):
        p = s[f"p3_{cond}"]
        assert p["erased"] > 0 and p["survivor_rows"] > 0
        assert p["survivors_changed"] == 0
        assert p["ledgers_verify"] is True
        assert p["erased_t0u_pr"] == 0.0
    assert s["p3_tenant"]["readability_after"]["statuses"] == {"no_key": 50}
    # erased requests still show their decision path from the metadata tier
    copy = run.parent / f"{run.name}_erase_user"
    erased = set(json.loads((copy / "erasure.json").read_text())["request_ids"])
    rows = [r for r in read_csv(copy / "scores" / "p3.csv") if r["request_id"] in erased]
    assert rows and all(float(r["decision_path_completeness"]) == 1.0 for r in rows if r["tier"] == "t0")
    assert all(r["first_failing_element"] == "user_turn" for r in rows if r["tier"] == "t0u")


def test_tamper_edits_all_detected(tiny_run):
    _, s = tiny_run
    assert s["p6"]["n"] == 1000 and s["p6"]["detected"] == 1000
    assert all(v["n"] > 0 for v in s["p6"]["by_kind"].values())


def test_pr_record_agrees_with_ground_truth(tiny_run):
    run, _ = tiny_run
    for f in glob.glob(str(run / "scores" / "*.csv")):
        if "p0_" in f or "bytes_" in f or "random_pairs_" in f or "order_control_" in f:   # not per-request replay scores
            continue
        for r in read_csv(f):
            if r["pr_record"] != "":
                assert r["pr_record"] == r["pr"], (f, r["request_id"], r["tier"])


def test_decomposition_holds_on_single_call_strata(tiny_run):
    """P1 decomposition check: OR-exact equals PR x c_det within 2 points (mock: exactly)."""
    run, _ = tiny_run
    c = _cells(run, "main")
    cdet = _c_det(run)
    for st in ("plain", "retrieval", "guardrail"):
        for tier in ("t0u", "t0u+v", "t0u+vp"):
            rows = c[(tier, st)]
            assert abs(_rate(rows, "or_exact") - _rate(rows, "pr") * cdet) <= 0.02


def test_p4_partitions(tiny_run):
    run, _ = tiny_run
    c = _cells(run, "p4")
    for st in ("plain", "retrieval", "guardrail"):
        assert _rate(c[("prov_gdigest", st)], "pr") == 0.0
        assert _rate(c[("dep_gkeep", st)], "pr") == 0.0
        assert _rate(c[("prov_gkeep", st)], "or_exact") == 1.0
        assert _rate(c[("joint_gkeep", st)], "or_exact") == 1.0
        assert _rate(c[("joint_gdigest", st)], "or_exact") == 1.0
        assert _rate(c[("dep_gdigest", st)], "pr") == 1.0
        assert _rate(c[("dep_gdigest", st)], "or_exact") == 0.0      # replacement model
    rows = read_csv(run / "scores" / "p4.csv")
    assert all(r["shared_from"] == "f_model/t0u" for r in rows if r["tier"] == "dep_gdigest")


def test_realism_arms_on_mock(tiny_run):
    run, _ = tiny_run
    for arm in ("r_seed", "seqref"):
        rows = [r for r in read_csv(run / "scores" / f"{arm}.csv") if r["tier"] == "t1"]
        assert all(r["or_exact"] == "1" for r in rows)
    for arm in ("r_conc", "r_conc_real", "f_hardware", "f_hardware_real"):
        rows = read_csv(run / "scores" / f"{arm}.csv")
        single = [r for r in rows if r["n_calls_capture"] == "1"]
        assert all(r["pr"] == "1" for r in single)
        assert 0 < _rate(single, "or_exact") < 1      # the drift mode is visible


def test_t0_mean_bytes_reported(tiny_run):
    _, s = tiny_run
    m = s["bytes_main_mean"]
    assert m["t0"] < m["t0u"] < m["t1"] < m["t2"]
