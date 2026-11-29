"""Every pre-registered rule driven into both branches on synthetic scorer files
(analysis/fixture.py). Each test asserts the verdict and the sentence the paper may write."""
import csv

import pytest

from analysis import analyse_lineage as A
from analysis.fixture import make_run

EM_DASH = chr(0x2014)


def analyse(tmp_path, **kw):
    run = make_run(tmp_path, **kw)
    out = run / "scores" / "analysis"
    v, report = A.analyse(run, out, {"user": tmp_path / "run_erase_user", "tenant": tmp_path / "run_erase_tenant"})
    return v, "\n".join(report), out


def table(out, name):
    with (out / f"{name}.csv").open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


# ------------------------------------------------------------------ P0
def test_p0_gate_passes_and_m_det_is_interpreted(tmp_path):
    v, rep, _ = analyse(tmp_path)
    assert v["P0"]["gate"] == "pass" and v["m_det_void"] is False and v["P0"]["c_det"] == 1.0
    assert rep.index("P0 gate passed") < rep.index("== P1")
    assert "the claim holds" in rep


def test_p0_gate_at_exactly_099_passes(tmp_path):
    v, _, _ = analyse(tmp_path, p0_det_fail=1)          # 297 of 300 pairs: c_det = 0.99
    assert v["P0"]["c_det"] == pytest.approx(0.99) and v["P0"]["gate"] == "pass"


def test_failing_p0_gate_voids_every_m_det_result(tmp_path):
    v, rep, out = analyse(tmp_path, p0_det_fail=2)      # 294 of 300: c_det = 0.98
    assert v["P0"]["gate"] == "fail" and v["m_det_void"] is True
    assert v["P1"]["status"] == "void" and v["P1"]["decomposition_presented"] is False
    for rule in ("P2", "P3", "P6"):
        assert v[rule]["status"] == "void"
    assert v["P4"]["status"] == "void" and v["P5b"]["scope_rule"] == "void"
    # the report says so first and stops interpreting M-det
    body = rep.split("== P0", 1)[1]
    first = [x for x in body.splitlines()[1:] if x.strip() and not x.startswith("Rule:")][0]
    assert first.startswith("P0 GATE FAILED") and "void" in first
    assert "VOID" in rep.split("== P1")[0]
    for forbidden in ("the claim holds", "the claim fails", "may write", "check passed", "P1 headline: the union",
                      "may present reconstruction", "scope rule triggered"):
        assert forbidden not in rep, forbidden
    for st in A.STRATA_ORDER:
        assert v["P1"]["sentences"][st] == f"P1 [{st}]: void under P0; no claim."
    assert all(s.endswith("void under P0.") for k, s in v["P5"]["sentences"].items() if not k.startswith("f_hardware_real"))
    # M-real is still interpreted
    assert v["M-real"]["status"] == "evaluated" and "OR-exact" in v["M-real"]["sentence"]
    assert not v["P5"]["sentences"]["f_hardware_real/t0u"].endswith("void under P0.")


def test_missing_p0_data_is_not_a_pass(tmp_path):
    run = make_run(tmp_path)
    (run / "scores" / "p0_p0_det.csv").unlink()
    v, rep = A.analyse(run, run / "scores" / "analysis",
                       {"user": tmp_path / "run_erase_user", "tenant": tmp_path / "run_erase_tenant"})
    assert v["P0"]["gate"] == "missing" and v["m_det_void"] is True
    assert "R/scores/p0_p0_det.csv" in v["inputs_missing"]


def test_c_real_below_090_reports_m_real_on_or_sem_only(tmp_path):
    v, rep, out = analyse(tmp_path, p0_real_fail=11)    # 267 of 300: c_real = 0.89
    assert v["P0"]["m_real_or_sem_only"] is True and v["M-real"]["status"] == "or_sem_only"
    assert "M-real is reported on OR-sem only and the abstract must say so" in rep
    rows = table(out, "m_real_strata")
    assert rows and all(r["or_exact_p"] == "" and r["or_exact_n"] == "" for r in rows)
    assert all(r["or_sem90_p"] != "" for r in rows if r["tier"] == "t0u")
    hw = [r for r in table(out, "p5_gaps") if r["arm"] == "f_hardware_real"]
    assert hw and all(r["arm_or_exact_p"] == "" and r["gap_or_exact"] == "" for r in hw)
    det = [r for r in table(out, "p5_gaps") if r["arm"] == "f_hardware"]
    assert all(r["arm_or_exact_p"] != "" for r in det)
    scope = {(r["arm"], r["tier"]): r for r in table(out, "p5b_scope")}
    # A11 (D5): P5b's scope is evaluated on T1
    assert scope[("r_conc_real", "t1")]["or_exact_p"] == "" and scope[("r_conc", "t1")]["or_exact_p"] != ""


# ------------------------------------------------------------------ P1 (minimal content after A10 D3)
def test_p1_claim_holds_and_fails_per_stratum(tmp_path):
    v, rep, out = analyse(tmp_path)
    s = v["P1"]["strata"]
    assert s["plain"]["holds"] is True and s["plain"]["minimal_tier"] == "t0u"
    # tool_live reaches the threshold on t0u+t, t0u+vpt and t1; t0u+t has the smallest stored bytes
    assert s["tool_live"]["holds"] is False and s["tool_live"]["minimal_tier"] == "t0u+t"
    assert s["tool_live"]["element_named"] == "tool_result"
    sent = v["P1"]["sentences"]["tool_live"]
    assert "the claim fails" in sent and "may not state" in sent and "tool results" in sent and "t0u+t" in sent
    assert "smallest mean stored bytes" in sent
    assert "OR-exact on T0u = 0.500" in sent and "< 0.9 x c_det = 0.900" in sent
    assert "the claim holds" in v["P1"]["sentences"]["plain"]
    head = v["P1"]["headline"]
    assert head["union_elements"] == "user_turn+tool_result" and head["union_tier"] == "t0u+t"


def test_p1_threshold_is_inclusive(tmp_path):
    v, _, _ = analyse(tmp_path, or_rate={("t0u", "plain"): 0.9})      # 36 of 40 = 0.9 = 0.9 x 1.0
    assert v["P1"]["strata"]["plain"]["holds"] is True


def test_p1_stratum_expected_to_pass_that_fails_is_reported(tmp_path):
    v, rep, _ = analyse(tmp_path, or_rate={("t0u", "retrieval"): 0.5, ("t0u+v", "retrieval"): 0.5,
                                           ("t0u+t", "retrieval"): 0.5})
    r = v["P1"]["strata"]["retrieval"]
    assert r["holds"] is False and r["minimal_tier"] == "t0u+p" and r["element_named"] == "passages"
    assert "retrieved passages" in v["P1"]["sentences"]["retrieval"]
    assert v["P1"]["headline"]["union_tier"] == "t0u+p"             # tool_live passes here (no live failure set)
    assert v["P1"]["strata"]["tool_live"]["holds"] is True


def test_p1_minimal_is_the_smallest_tier_not_the_first(tmp_path):
    """A10 D3: the tested tier with the smallest mean stored bytes, whatever its place in the ladder."""
    v, _, out = analyse(tmp_path, tier_bytes_offset={"t0u+t": 100000})
    s = v["P1"]["strata"]["tool_live"]
    assert s["minimal_tier"] == "t0u+vpt" and s["element_named"] == "prompt_vars+passages+tool_result"
    lad = {r["tier"]: r for r in table(out, "p1_ladder") if r["stratum"] == "tool_live"}
    assert float(lad["t0u+t"]["stored_bytes_mean"]) > float(lad["t0u+vpt"]["stored_bytes_mean"])
    assert lad["t0u+t"]["reaches"] == "1" and lad["t0u+vpt"]["reaches"] == "1"
    assert v["P1"]["headline"]["union_tier"] == "t0u+vpt"


def test_p1_union_without_a_matching_tier_has_no_bytes(tmp_path):
    """Retrieval needs passages, tool_live needs tool results: the union {user_turn, passages,
    tool_result} is not held exactly by any tier that was run."""
    rates = {("t0u", "tool_live"): 0.5, ("t0u+v", "tool_live"): 0.5, ("t0u+p", "tool_live"): 0.5,
             ("t0u+vp", "tool_live"): 0.5,
             ("t0u", "retrieval"): 0.5, ("t0u+v", "retrieval"): 0.5, ("t0u+t", "retrieval"): 0.5}
    v, _, out = analyse(tmp_path, or_rate=rates)
    s = v["P1"]["strata"]
    assert s["retrieval"]["minimal_tier"] == "t0u+p" and s["tool_live"]["minimal_tier"] == "t0u+t"
    head = v["P1"]["headline"]
    assert head["union_elements"] == "user_turn+passages+tool_result" and head["union_tier"] == ""
    assert head["union_stored_bytes_mean"] is None
    assert "no tier holding exactly that union was run" in v["P1"]["sentences"]["headline"]


def test_p1_no_tier_reaches_threshold(tmp_path):
    rates = {(t, "tool_live"): 0.5 for t in ("t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1")}
    v, rep, _ = analyse(tmp_path, or_rate=rates)
    assert v["P1"]["strata"]["tool_live"]["minimal_tier"] is None
    assert "no minimal content set" in v["P1"]["sentences"]["tool_live"]
    h = v["P1"]["sentences"]["headline"]
    assert "Strata without a minimal set (tool_live)" in h and v["P1"]["headline"]["union_tier"] == "t0u"


def test_p1_headline_bytes_against_t2(tmp_path):
    v, _, out = analyse(tmp_path)
    h = table(out, "p1_headline")[0]
    b = [r for r in table(out, "p2_bytes") if r["quantity"] == "stored_bytes"]
    u = [r for r in b if r["tier"] == "t0u+t"][0]
    t2 = [r for r in b if r["tier"] == "t2"][0]
    assert float(h["union_stored_bytes_mean"]) == pytest.approx(float(u["mean"]))
    assert float(h["t2_bytes_mean"]) == pytest.approx(float(t2["mean"]))
    assert float(h["union_over_t2"]) == pytest.approx(float(u["mean"]) / float(t2["mean"]))


def test_p1_t1_reproduction_reported_both_ways_and_flagged(tmp_path):
    """A10 D4: T1 output reproduction as measured and as c from P0; a difference above 2 points is flagged."""
    v, rep, out = analyse(tmp_path)
    rows = {r["tier"]: r for r in table(out, "p1_t1t2")}
    assert rows["t1"]["flagged"] == "0" and float(rows["t1"]["diff"]) == pytest.approx(0.0)
    assert "FLAGGED" not in v["P1"]["sentences"]["t1_reproduction"]
    v, rep, out = analyse(tmp_path / "b", or_rate={("t1", "plain"): 0.5, **{
        k: 0.5 for k in [("t0u", "tool_live"), ("t0u+v", "tool_live"), ("t0u+p", "tool_live"), ("t0u+vp", "tool_live")]}})
    rows = {r["tier"]: r for r in table(out, "p1_t1t2")}
    assert rows["t1"]["flagged"] == "1" and float(rows["t1"]["diff"]) < -0.02
    assert "T1: c from P0 = 1.000" in v["P1"]["sentences"]["t1_reproduction"]
    assert "FLAGGED: above 2 points" in v["P1"]["sentences"]["t1_reproduction"]
    assert v["P1"]["sentences"]["t1_reproduction"] in rep


def test_p1_decomposition_check_both_branches(tmp_path):
    v, _, _ = analyse(tmp_path)
    assert v["P1"]["decomposition_presented"] is True
    assert "may present reconstruction as lineage times engine consistency" in v["P1"]["sentences"]["decomposition"]
    v, _, _ = analyse(tmp_path / "b", or_rate={("t0u", "plain"): 0.95}, pr_rate={("t0u", "plain"): 1.0})
    assert v["P1"]["strata"]["plain"]["holds"] is True                   # 0.95 >= 0.9, the claim still holds
    assert v["P1"]["decomposition_presented"] is False
    assert "does not present reconstruction as \"lineage times engine consistency\"" in v["P1"]["sentences"]["decomposition"]


def test_p1_labels_t0_and_t1_t2(tmp_path):
    v, rep, out = analyse(tmp_path)
    assert "text replay is zero by construction" in rep and "(by construction)" in rep and "word-count based" in rep
    t12 = table(out, "p1_t1t2")
    assert [r["label"] for r in t12] == ["c from P0 (T1 and T2 rebuild the stored prompt)"] * 2
    assert all(float(r["reported_output_reproduction"]) == 1.0 for r in t12)


def test_tool_strata_are_split_by_call_and_kind(tmp_path):
    _, _, out = analyse(tmp_path)
    splits = {(r["stratum"], r["split"]) for r in table(out, "p1_strata") if r["tier"] == "t0u"}
    for want in [("tool_live", "called=1"), ("tool_live", "called=0"), ("tool_live", "tool_kind=live_lookup"),
                 ("tool_live", "tool_kind=clock"), ("tool_live", "tool_kind=none"), ("tool_derivable", "sub=calculator")]:
        assert want in splits, want
    assert not any(st == "plain" and sp for st, sp in splits)
    gaps = {(r["arm"], r["stratum"], r["split"]) for r in table(out, "p5_gaps")}
    assert ("f_model", "tool_live", "called=1") in gaps


def test_every_proportion_carries_n_and_wilson(tmp_path):
    _, _, out = analyse(tmp_path)
    cols = table(out, "p1_strata")[0].keys()
    for m in A.PROP_METRICS:
        for x in ("k", "n", "p", "lo", "hi"):
            assert f"{m}_{x}" in cols
    # the fixture's tool strata grew to 41 requests (40 called) for amendment A11 (D2)
    r = [r for r in table(out, "p1_strata") if r["tier"] == "t0u" and r["stratum"] == "tool_live"
         and r["split"] == "called=1"][0]
    assert (r["or_exact_k"], r["or_exact_n"], r["or_exact_p"]) == ("20", "40", "0.500000")
    assert float(r["or_exact_lo"]) == pytest.approx(0.351995, abs=1e-6)


# ------------------------------------------------------------------ P2
def test_p2_sentence_written_only_under_4kb(tmp_path):
    v, _, _ = analyse(tmp_path)
    assert v["P2"]["holds"] is True and "may write \"The metadata tier is small enough" in v["P2"]["sentence"]
    v, _, _ = analyse(tmp_path / "big", t0_record_bytes=5000)
    assert v["P2"]["holds"] is False
    assert "states the measured figures without the sentence" in v["P2"]["sentence"]
    assert "may write" not in v["P2"]["sentence"]
    v, _, _ = analyse(tmp_path / "edge", t0_record_bytes=4050, otlp_extra=0)
    assert v["P2"]["holds"] is True and "between 4,000 and 4,096 bytes" in v["P2"]["sentence"]


def test_p2_needs_both_sizes_at_most_4096(tmp_path):
    """A10 D1: the canonical-JSON row and the OTLP-protobuf form must both have a mean of at most 4,096."""
    v, _, _ = analyse(tmp_path, t0_record_bytes=4000, otlp_extra=200)     # JSON about 4,003, OTLP about 4,203
    assert v["P2"]["json_holds"] is True and v["P2"]["otlp_holds"] is False and v["P2"]["holds"] is False
    assert "the OTLP protobuf mean is above 4096 bytes" in v["P2"]["sentence"] and "may write" not in v["P2"]["sentence"]
    v, rep, out = analyse(tmp_path / "missing", otlp_extra=None)
    assert v["P2"]["holds"] is None and v["P2"]["t0_otlp_n"] == 0
    assert "D1 requires both sizes, so the sentence is not written" in v["P2"]["sentence"]
    assert "may write" not in v["P2"]["sentence"]
    v, rep, out = analyse(tmp_path / "ok")
    assert v["P2"]["holds"] is True and "includes trace and span ids, the instrumentation scope and service.name" in rep
    otl = [r for r in table(out, "p2_bytes") if r["quantity"] == "otlp_proto_bytes" and r["tier"] == "t0"][0]
    assert float(otl["mean"]) == pytest.approx(v["P2"]["t0_mean_bytes"] + 120)
    assert "Go processor parity (main): ok" in rep


# ------------------------------------------------------------------ P3
def test_p3_passes_by_design_and_states_cost_of_erasure(tmp_path):
    v, rep, out = analyse(tmp_path)
    assert v["P3"]["status"] == "pass"
    s = v["P3"]["sentence"]
    assert "the check passed as designed" in s and "by construction and is stated as the cost of erasure" in s
    assert "tenant 999 bytes" in s and "T2 is not erased by key destruction" in s
    cond = {r["condition"]: r for r in table(out, "p3_conditions")}
    assert cond["tenant"]["readability_ok"] == "0" and cond["tenant"]["metadata_records_removed"] == "0"


def test_p3_survivor_change_is_a_design_defect(tmp_path):
    v, _, out = analyse(tmp_path, p3_survivor_pr_change=1)
    assert v["P3"]["status"] == "fail" and v["P3"]["conditions"]["user"]["status"] == "fail"
    assert "FAILED" in v["P3"]["sentence"] and "defect of the design" in v["P3"]["sentence"]
    assert "passed" not in v["P3"]["sentence"]
    ch = [r for r in table(out, "p3_paired") if r["condition"] == "user" and r["tier"] == "t0u" and r["metric"] == "pr"
          and r["arm"] == "p3"][0]
    assert ch["n_changed"] == "1"


# ------------------------------------------------------------------ P4
def test_p4_reports_both_partitions_without_threshold(tmp_path):
    v, _, out = analyse(tmp_path)
    s = v["P4"]["sentence"]
    assert "G-keep:" in s and "G-digest:" in s and "provider alone" in s and "deployer alone" in s and "joined" in s
    assert "Handoff record 480 bytes per request" in s
    assert {r["tier"] for r in table(out, "p4_strata")} == {"prov_gkeep", "prov_gdigest", "dep_gkeep", "dep_gdigest",
                                                            "joint_gkeep", "joint_gdigest"}


# ------------------------------------------------------------------ P5
def test_p5_gaps_are_paired_and_labelled(tmp_path):
    v, _, out = analyse(tmp_path)
    s = v["P5"]["sentences"]
    assert "illustrative of direction" in s["f_corpus/t0u"] and "illustrative of direction" in s["f_template/t0u"]
    assert "illustrative" not in s["f_model/t0u"] and "informative figure is OR-sem" in s["f_model/t0u"]
    assert "by construction" in s["f_template/t0u"] and "PR only" in s["f_corpus/t0u@e20"]
    hw = [r for r in table(out, "p5_gaps") if r["arm"] == "f_hardware" and r["stratum"] == "plain" and r["split"] == ""][0]
    assert float(hw["arm_or_exact_p"]) == 0.5 and float(hw["base_or_exact_p"]) == 1.0
    assert float(hw["gap_or_exact"]) == -0.5 and hw["n_paired"] == "40"
    e20 = [r for r in table(out, "p5_gaps") if r["tier"] == "t0u@e20" and r["stratum"] == "retrieval" and r["split"] == ""][0]
    assert e20["arm_or_exact_n"] == "0" and float(e20["gap_pr"]) == -0.5


# ------------------------------------------------------------------ P5b
def test_p5b_scope_rule_triggered(tmp_path):
    v, _, _ = analyse(tmp_path)
    assert v["P5b"]["scope_rule"] == "triggered"
    s = v["P5b"]["sentence"]
    assert "needs the batching condition recorded or controlled" in s
    assert "scoped to one-at-a-time or batch-invariant capture" in s           # A10 D2 wording


def test_p5b_scope_rule_not_triggered(tmp_path):
    v, _, _ = analyse(tmp_path, r_conc_or_rate=1.0, r_conc_real_or_rate=1.0)
    assert v["P5b"]["scope_rule"] == "not_triggered"
    assert "need not be scoped" in v["P5b"]["sentence"] and "recorded or controlled" not in v["P5b"]["sentence"]
    assert "one-at-a-time or" not in v["P5b"]["sentence"] and v["P5b"]["scope_text"] == ""     # A12 D1


def test_p5b_real_model_alone_triggers(tmp_path):
    v, _, _ = analyse(tmp_path, r_conc_or_rate=1.0, r_conc_real_or_rate=0.5)
    assert v["P5b"]["scope_rule"] == "triggered" and "r_conc_real/t1" in v["P5b"]["sentence"]     # A11 (D5): T1
    assert "r_conc/t1" not in v["P5b"]["sentence"].replace("r_conc_real/t1", "")


def test_p5b_each_model_is_judged_against_its_own_c(tmp_path):
    """A10 D2: M-real's R-conc against 0.9 x c_real (here 0.97, threshold 0.873), not 0.9 x c_det (0.9)."""
    v, _, out = analyse(tmp_path, p0_real_fail=3, r_conc_or_rate=1.0, r_conc_real_or_rate=0.88)
    scope = {(r["arm"], r["tier"]): r for r in table(out, "p5b_scope")}
    real = scope[("r_conc_real", "t1")]           # A11 (D5): evaluated on T1
    assert real["threshold_basis"] == "c_real" and float(real["threshold"]) == pytest.approx(0.9 * 0.97)
    assert scope[("r_conc", "t1")]["threshold_basis"] == "c_det"
    assert 0.873 < float(real["or_exact_p"]) < 0.9 and real["below"] == "0"
    assert v["P5b"]["scope_rule"] == "not_triggered"
    gaps = {(r["arm"], r["tier"], r["stratum"], r["split"]): r for r in table(out, "p5b_gaps")}
    assert gaps[("r_conc_real", "t0u", "all", "")]["baseline_arm"] == "seqref_real"


# ------------------------------------------------------------------ P0 reporting (A10 D5)
def test_p0_reports_c_per_container_pair_and_no_pooled_interval(tmp_path):
    v, rep, out = analyse(tmp_path, p0_det_fail=1)
    rows = {(r["arm"], r["quantity"]): r for r in table(out, "p0")}
    c = rows[("p0_det", "c")]
    assert c["p"] != "" and c["lo"] == "" and c["hi"] == ""
    for q in ("a1_b1", "a1_c1", "b1_c1"):
        assert rows[("p0_det", q)]["lo"] != "" and rows[("p0_det", q)]["n"] == "100"
        g = rows[("p0_det", f"{q}@g1")]
        assert g["lo"] != "" and g["containers"].count("|") == 1
    assert "pooled, no interval" in v["P0"]["sentences"]["gate"]
    assert "first model call" in v["P0"]["sentences"]["first_call"] and v["P0"]["sentences"]["first_call"] in rep


# ------------------------------------------------------------------ P6
def test_p6_check_both_branches(tmp_path):
    v, _, _ = analyse(tmp_path)
    assert v["P6"]["status"] == "pass" and "detected all 1000" in v["P6"]["sentence"]
    v, _, _ = analyse(tmp_path / "f", p6_detected=999)
    assert v["P6"]["status"] == "fail" and "999 of 1000" in v["P6"]["sentence"] and "defect" in v["P6"]["sentence"]


# ------------------------------------------------------------------ inputs, outputs
def test_random_pair_pass_rates(tmp_path):
    _, rep, out = analyse(tmp_path)
    r = {(x["arm"], x["stratum"], x["threshold"]): x for x in table(out, "random_pairs")}
    assert r[("main", "plain", "0.800000")]["k"] == "4" and r[("main", "plain", "0.800000")]["n"] == "10"
    assert r[("main", "plain", "0.900000")]["k"] == "2" and r[("main", "plain", "0.950000")]["k"] == "1"
    assert "OR-sem chance baseline" in rep


def test_shares_table_counts_calls_and_requests(tmp_path):
    _, rep, out = analyse(tmp_path)
    rows = {(r["to"], r["from"]): r for r in table(out, "shares")}
    assert rows[("main/t1", "main/t0u")]["n_calls"] == "30" and rows[("main/t1", "main/t0u")]["n_requests"] == "30"


def test_missing_input_exits_2(tmp_path, capsys):
    run = make_run(tmp_path)
    (run / "scores" / "bytes_main.csv").unlink()
    with pytest.raises(SystemExit) as e:
        A.main(["--run-dir", str(run)])
    assert e.value.code == 2
    assert "R/scores/bytes_main.csv" in capsys.readouterr().out


def test_missing_random_pairs_is_listed_but_changes_no_verdict(tmp_path, capsys):
    run = make_run(tmp_path)
    full, _ = A.analyse(run, run / "scores" / "a1", {"user": tmp_path / "run_erase_user", "tenant": tmp_path / "run_erase_tenant"})
    (run / "scores" / "random_pairs_main.csv").unlink()
    assert A.main(["--run-dir", str(run)]) == 0
    out = capsys.readouterr().out
    assert "MISSING REPORTED QUANTITY" in out and "R/scores/random_pairs_main.csv" in out
    import json
    v = json.loads((run / "scores" / "analysis" / "verdicts.json").read_text())
    assert v["reported_inputs_missing"] == ["R/scores/random_pairs_main.csv"] and v["inputs_missing"] == []
    for rule in ("P1", "P2", "P3", "P5b", "P6"):
        assert json.dumps(v[rule], sort_keys=True) == json.dumps(A.jsonable(full[rule]), sort_keys=True)


def test_outputs_have_no_em_dash_and_no_absolute_paths(tmp_path):
    _, rep, out = analyse(tmp_path)
    for f in out.iterdir():
        text = f.read_text(encoding="utf-8")
        assert EM_DASH not in text, f.name
        assert str(tmp_path) not in text, f.name


# ------------------------------------------------------------------ amendment A11 (D2, D5)
def test_p1_tool_strata_judged_on_requests_that_called_a_tool(tmp_path):
    """D2: the verdict uses the requests that called a tool; the others are reported on their own line."""
    v, rep, out = analyse(tmp_path, uncalled={"tool_derivable": 5, "tool_live": 5},
                          or_rate={("t0u", "tool_live"): 0.0, ("t0u+v", "tool_live"): 0.0, ("t0u+p", "tool_live"): 0.0,
                                   ("t0u+vp", "tool_live"): 0.0})
    s = v["P1"]["strata"]["tool_live"]
    assert s["evaluated_on"] == "called=1" and s["n_tool_called"] == 36 and s["n_requests"] == 41 and s["evaluable"]
    assert s["t0u_or_exact"]["n"] == 36 and s["holds"] is False and s["minimal_tier"] == "t0u+t"
    rule = {r["stratum"]: r for r in table(out, "p1_rule")}
    assert rule["tool_live"]["not_called_t0u_or_exact_n"] == "5" and rule["plain"]["evaluated_on"] == "all"
    assert rule["plain"]["not_called_t0u_or_exact_n"] == ""
    lad = [r for r in table(out, "p1_ladder") if r["stratum"] == "tool_live"]
    assert all(r["evaluated_on"] == "called=1" and r["or_exact_n"] == "36" and r["bytes_n"] == "36" for r in lad)
    sent = v["P1"]["sentences"]
    assert "Judged on the 36 of 41 requests that called a tool at capture" in sent["tool_live"]
    nc = sent["tool_live (no tool call)"]
    assert "5 requests" in nc and "not part of the stratum's verdict" in nc and nc in rep
    # a tool stratum whose called requests all reconstruct holds, whatever the uncalled ones do
    v, _, _ = analyse(tmp_path / "b", uncalled={"tool_derivable": 5, "tool_live": 5},
                      or_rate={("t0u", "tool_live"): 1.0})
    assert v["P1"]["strata"]["tool_live"]["holds"] is True
    assert "that called a tool." in v["P1"]["sentences"]["tool_live"]


def test_p1_tool_stratum_not_evaluable_below_30_calls(tmp_path):
    """D2: fewer than 30 requests called a tool: no claim either way, excluded from the union, said so."""
    v, rep, out = analyse(tmp_path, uncalled={"tool_derivable": 1, "tool_live": 12})     # 29 called
    s = v["P1"]["strata"]["tool_live"]
    assert s["evaluable"] is False and s["holds"] is None and s["minimal_tier"] is None and s["n_tool_called"] == 29
    sent = v["P1"]["sentences"]["tool_live"]
    assert sent.startswith("P1 [tool_live]: not evaluable: only 29 of 41 requests called a tool")
    assert "the claim holds" not in sent and "the claim fails" not in sent
    head = v["P1"]["headline"]
    assert head["strata_not_evaluable"] == "tool_live" and "tool_live" not in head["strata_without_minimal"]
    assert head["union_elements"] == "user_turn" and head["union_tier"] == "t0u"
    h = v["P1"]["sentences"]["headline"]
    assert "Not evaluable" in h and "tool_live" in h and "excludes them" in h
    lad = [r for r in table(out, "p1_ladder") if r["stratum"] == "tool_live"]
    assert all(r["reaches"] == "" for r in lad)
    rule = {r["stratum"]: r for r in table(out, "p1_rule")}
    assert rule["tool_live"]["evaluable"] == "0" and rule["tool_derivable"]["evaluable"] == "1"
    # exactly 30 is evaluable
    v, _, _ = analyse(tmp_path / "b", uncalled={"tool_derivable": 1, "tool_live": 11})
    assert v["P1"]["strata"]["tool_live"]["evaluable"] is True and v["P1"]["strata"]["tool_live"]["n_tool_called"] == 30


def test_m_real_reports_the_tool_split(tmp_path):
    v, rep, out = analyse(tmp_path, uncalled={"tool_derivable": 1, "tool_live": 20})
    rows = table(out, "m_real_tool_split")
    assert {(r["stratum"], r["split"]) for r in rows} >= {("tool_live", "called=1"), ("tool_live", "called=0")}
    live = [r for r in rows if r["stratum"] == "tool_live" and r["tier"] == "t0u" and r["split"] == "called=0"][0]
    assert live["n_tool_called"] == "21" and live["evaluable"] == "0" and live["or_exact_n"] == "20"
    s = v["M-real"]["sentences"]["tool_live"]
    assert "21 of 41 requests called a tool" in s and "no rule" in s and s in rep


def test_p5b_failure_attributed_to_batching_when_reference_is_exact(tmp_path):
    """D5, first branch: the one-at-a-time reference reaches 0.9 x c on T1."""
    v, rep, out = analyse(tmp_path, r_conc_or_rate=0.5, r_conc_real_or_rate=1.0)
    assert v["P5b"]["scope_rule"] == "triggered" and v["P5b"]["attribution"]["r_conc"] == "batching"
    s = v["P5b"]["sentence"]
    assert "attributed to batching" in s and "needs the batching condition recorded or controlled" in s
    assert "not attributed" not in s
    scope = {(r["arm"], r["tier"]): r for r in table(out, "p5b_scope")}
    assert set(scope) == {("r_conc", "t1"), ("r_conc_real", "t1")}
    assert scope[("r_conc", "t1")]["reference_arm"] == "seqref" and scope[("r_conc", "t1")]["reference_reaches"] == "1"


def test_p5b_not_attributed_when_reference_itself_fails(tmp_path):
    """D5, second branch: the reference is below 0.9 x c on T1, so no batching sentence."""
    v, rep, out = analyse(tmp_path, r_conc_or_rate=1.0, r_conc_real_or_rate=0.5, seqref_real_t1_or_rate=0.6)
    assert v["P5b"]["scope_rule"] == "triggered" and v["P5b"]["attribution"]["r_conc_real"] == "not_attributed"
    s = v["P5b"]["sentence"]
    assert "default-mode serving was not exactly reproducible across request order and cache state" in s.lower()
    assert "even one request at a time" in s
    assert "exact replay was obtained only in batch-invariant mode" in s and "not attributed to batching" in s
    assert "seqref_real/t1" in s and "needs the batching condition recorded or controlled" not in s
    assert "scoped to batch-invariant capture" in s and "one-at-a-time or" not in s           # A12 D1
    assert s in rep
    # both branches at once: M-det attributed, M-real not. One abstract, so the narrower scope holds.
    v, _, _ = analyse(tmp_path / "b", r_conc_or_rate=0.5, r_conc_real_or_rate=0.5, seqref_real_t1_or_rate=0.6)
    assert v["P5b"]["attribution"] == {"r_conc": "batching", "r_conc_real": "not_attributed"}
    assert "recorded or controlled" in v["P5b"]["sentence"] and "not attributed to batching" in v["P5b"]["sentence"]
    assert v["P5b"]["scope_text"] == "batch-invariant capture" and "one-at-a-time or" not in v["P5b"]["sentence"]


# ------------------------------------------------------------------ A12 (D1): the conditional attribution
def _scope(out):
    return {r["arm"]: r for r in table(out, "p5b_scope")}


def test_a12_batching_needs_every_control(tmp_path):
    """Shortfall on both models, every control exact: batching, and the wider scope sentence."""
    v, rep, out = analyse(tmp_path, r_conc_or_rate=0.5, r_conc_real_or_rate=0.5)
    assert v["P5b"]["attribution"] == {"r_conc": "batching", "r_conc_real": "batching"}
    s = v["P5b"]["sentence"]
    assert "triggered, attributed to batching" in s and "every one-at-a-time control" in s
    assert "scoped to one-at-a-time or batch-invariant capture" in s
    assert v["P5b"]["scope_text"] == "one-at-a-time or batch-invariant capture"
    sc = _scope(out)
    for arm in ("r_conc", "r_conc_real"):
        assert sc[arm]["order_control_reaches"] == "1" and sc[arm]["order_control_k"] == sc[arm]["order_control_n"]
    assert sc["r_conc"]["cache_control_arm"] == "" and sc["r_conc"]["cache_control_reaches"] == ""
    assert sc["r_conc_real"]["cache_control_arm"] == "seqref_real_nopc" and sc["r_conc_real"]["cache_control_reaches"] == "1"


@pytest.mark.parametrize("kw, arm, words", [
    ({"order_control_rate": 0.84}, "r_conc", "the order control (0.8"),
    ({"order_control_real_rate": 0.84}, "r_conc_real", "the order control (0.8"),
    ({"nopc_t1_or_rate": 0.74}, "r_conc_real", "the reference with prefix caching off (seqref_real_nopc/t1 0.7"),
])
def test_a12_a_failing_control_withholds_batching(tmp_path, kw, arm, words):
    """The reference is exact (seqref = 1.00), R-conc falls short, and one other control fails:
    what the smoke run showed. Nothing is attributed to batching for that model."""
    v, rep, out = analyse(tmp_path, r_conc_or_rate=0.5, r_conc_real_or_rate=0.5, **kw)
    other = "r_conc_real" if arm == "r_conc" else "r_conc"
    assert v["P5b"]["attribution"] == {arm: "not_attributed", other: "batching"}
    s = v["P5b"]["sentence"]
    assert f"P5b scope rule triggered for {arm}, not attributed to batching" in s and words in s
    assert "Default-mode serving was not exactly reproducible across request order and cache state" in s
    assert "scoped to batch-invariant capture" in s and "one-at-a-time or" not in s
    assert _scope(out)[arm]["reference_reaches"] == "1" and _scope(out)[arm]["attribution"] == "not_attributed"
    assert s in rep


def test_a12_smoke_pattern_attributes_nothing(tmp_path):
    """Both order controls fail and the M-real cache control fails: no batching sentence at all."""
    v, _, _ = analyse(tmp_path, r_conc_or_rate=0.68, r_conc_real_or_rate=0.82, order_control_rate=0.84,
                      order_control_real_rate=0.84, nopc_t1_or_rate=0.74)
    assert v["P5b"]["attribution"] == {"r_conc": "not_attributed", "r_conc_real": "not_attributed"}
    s = v["P5b"]["sentence"]
    assert "attributed to batching:" not in s.replace("not attributed to batching:", "")
    assert "recorded or controlled" not in s and "one-at-a-time or" not in s
    assert v["P5b"]["scope_text"] == "batch-invariant capture"


def test_a12_controls_are_reported_in_every_case(tmp_path):
    for i, kw in enumerate([{}, {"r_conc_or_rate": 1.0, "r_conc_real_or_rate": 1.0},
                            {"r_conc_or_rate": 0.5, "order_control_rate": 0.5},
                            {"r_conc_or_rate": 1.0, "r_conc_real_or_rate": 1.0, "nopc_t1_or_rate": 0.5}]):
        v, rep, _ = analyse(tmp_path / str(i), **kw)
        s = v["P5b"]["sentence"]
        for arm in ("r_conc", "r_conc_real"):
            assert f"Controls for {arm} (A12 D1)" in s, kw
        assert s.count("(ii) order control, first-call outputs of the") == 2
        assert "(iii) prefix caching off, seqref_real_nopc/t1:" in s
        assert "(iii) prefix caching off: no such arm for this model" in s
        assert "same request order and shard boundaries, prefix caching on" in s
        assert s in rep


def test_a12_not_triggered_but_a_control_fails(tmp_path):
    v, _, _ = analyse(tmp_path, r_conc_or_rate=1.0, r_conc_real_or_rate=1.0, nopc_t1_or_rate=0.5)
    assert v["P5b"]["scope_rule"] == "not_triggered" and v["P5b"]["attribution"] == {"r_conc": "", "r_conc_real": ""}
    s = v["P5b"]["sentence"]
    assert "not exactly reproducible across request order and cache state" in s
    assert "Nothing is attributed to batching" in s and "one-at-a-time or" not in s


def test_a12_missing_order_control_is_not_evaluable(tmp_path):
    v, rep, out = analyse(tmp_path, r_conc_or_rate=0.5, r_conc_real_or_rate=1.0, order_control_missing=True)
    assert v["P5b"]["attribution"]["r_conc"] == "not_evaluable"
    assert "attribution not evaluable" in v["P5b"]["sentence"] and "one-at-a-time or" not in v["P5b"]["sentence"]
    assert "R/scores/order_control_r_conc.csv" in v["inputs_missing"]
    assert "missing (scores/order_control_r_conc.csv)" in v["P5b"]["sentence"]
    # a control that fails decides even when another is missing
    v, _, _ = analyse(tmp_path / "b", r_conc_or_rate=0.5, seqref_t1_or_rate=0.0, order_control_missing=True)
    assert v["P5b"]["attribution"]["r_conc"] == "not_attributed"


def test_a12_order_control_counts_equal_prompts_only(tmp_path):
    v, _, out = analyse(tmp_path, r_conc_or_rate=0.5, order_control_unequal_prompts=7)
    sc = _scope(out)["r_conc"]
    n = int(sc["or_exact_n"])
    assert int(sc["order_control_n"]) == n - 7 and sc["order_control_excluded"] == "7"
    assert sc["order_control_k"] == sc["order_control_n"] and sc["attribution"] == "batching"
    assert "7 requests with unequal first-call prompts excluded" in v["P5b"]["sentence"]


def test_a12_threshold_is_exact(tmp_path):
    """0.9 x c with c = 1 and n = 172: 155 equal outputs reach it (0.9012), 154 do not (0.8953)."""
    v, _, out = analyse(tmp_path, r_conc_or_rate=0.5)
    n = int(_scope(out)["r_conc"]["order_control_n"])
    assert n == 172
    v, _, out = analyse(tmp_path / "at", r_conc_or_rate=0.5, order_control_rate=155 / n)
    sc = _scope(out)["r_conc"]
    assert sc["order_control_k"] == "155" and sc["order_control_reaches"] == "1"
    assert v["P5b"]["attribution"]["r_conc"] == "batching"
    v, _, out = analyse(tmp_path / "under", r_conc_or_rate=0.5, order_control_rate=154 / n)
    sc = _scope(out)["r_conc"]
    assert sc["order_control_k"] == "154" and sc["order_control_reaches"] == "0"
    assert v["P5b"]["attribution"]["r_conc"] == "not_attributed"


def test_nopc_diagnostic_reported_next_to_seqref_real(tmp_path):
    """A11 (D6): seqref_real_nopc against seqref_real. A12 (D1): its T1 figure is a control of P5b."""
    v, rep, out = analyse(tmp_path)
    gaps = {(r["arm"], r["tier"], r["stratum"], r["split"]): r for r in table(out, "p5b_gaps")}
    g = gaps[("seqref_real_nopc", "t1", "all", "")]
    assert g["baseline_arm"] == "seqref_real" and g["baseline_tier"] == "t1"
    s = v["P5b"]["sentences"]["seqref_real_nopc/t1"]
    assert s.startswith("Diagnostic (A11 D6; its T1 figure is the cache-state control") and s in rep
    assert "seqref_real_nopc/t1" in v["P5b"]["sentence"]           # A12 D1: reported beside the verdict


def test_p3_reports_erasure_time_per_phase(tmp_path):
    """The time to complete is defined and each step is reported beside it."""
    v, rep, out = analyse(tmp_path)
    rows = {r["condition"]: r for r in table(out, "p3_conditions")}
    assert float(rows["user"]["seconds"]) == pytest.approx(0.25)
    assert float(rows["user"]["seconds_scan_surviving_refs"]) == pytest.approx(0.1)
    assert rows["user"]["seconds_key_destruction"] == ""
    assert "to complete (from the scan for references survivors hold to the last ledger tombstone" in rep
