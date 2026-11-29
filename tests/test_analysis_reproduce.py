"""reproduce.py: passes on what analyse_lineage wrote, and catches a corrupted table, a corrupted
verdict, a dropped row and a report that does not state a verdict sentence."""
import ast
import csv
import json
from pathlib import Path

import pytest

from analysis import analyse_lineage as A
from analysis import reproduce as R
from analysis.fixture import make_run

HARNESS = Path(__file__).resolve().parents[1]


def setup(tmp_path, **kw):
    run = make_run(tmp_path, **kw)
    out = run / "scores" / "analysis"
    A.analyse(run, out, {"user": tmp_path / "run_erase_user", "tenant": tmp_path / "run_erase_tenant"})
    return run, out


def repro(run, capsys):
    try:
        code = R.main(["--run-dir", str(run), "--quiet"])
    except SystemExit as e:
        code = e.code
    return code, capsys.readouterr().out


@pytest.mark.parametrize("kw", [{}, {"p0_det_fail": 2}, {"p0_real_fail": 11}, {"t0_record_bytes": 5000},
                                {"p3_survivor_pr_change": 1}, {"r_conc_or_rate": 1.0, "r_conc_real_or_rate": 1.0}])
def test_reproduce_passes_on_every_branch(tmp_path, capsys, kw):
    run, _ = setup(tmp_path, **kw)
    code, out = repro(run, capsys)
    assert code == 0, out[-3000:]
    assert out.strip().splitlines()[-1].startswith("ALL ") and out.strip().endswith("CHECKS PASSED")


def _edit_csv(path, match, col, value):
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    hit = 0
    for r in rows:
        if all(r[k] == v for k, v in match.items()):
            r[col] = value
            hit += 1
    assert hit == 1
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def test_reproduce_catches_a_corrupted_number(tmp_path, capsys):
    run, out = setup(tmp_path)
    _edit_csv(out / "p1_rule.csv", {"stratum": "tool_live"}, "t0u_or_exact_p", "0.600000")
    code, text = repro(run, capsys)
    assert code == 1
    assert "[FAIL] p1_rule['tool_live'].t0u_or_exact_p" in text and "CHECKS FAILED" in text


def test_reproduce_catches_a_corrupted_interval(tmp_path, capsys):
    run, out = setup(tmp_path)
    _edit_csv(out / "p1_strata.csv", {"tier": "t0u", "stratum": "plain", "split": ""}, "or_exact_lo", "0.950000")
    code, text = repro(run, capsys)
    assert code == 1 and "or_exact_lo" in text


def test_reproduce_catches_a_flipped_verdict(tmp_path, capsys):
    run, out = setup(tmp_path)
    v = json.loads((out / "verdicts.json").read_text())
    v["P1"]["strata"]["tool_live"]["holds"] = True
    (out / "verdicts.json").write_text(json.dumps(v))
    code, text = repro(run, capsys)
    assert code == 1 and "verdict P1.tool_live.holds" in text


def test_reproduce_catches_a_dropped_row(tmp_path, capsys):
    run, out = setup(tmp_path)
    lines = (out / "p5_gaps.csv").read_text().splitlines()
    (out / "p5_gaps.csv").write_text("\n".join(lines[:-1]) + "\n")
    code, text = repro(run, capsys)
    assert code == 1 and "p5_gaps: row keys" in text


def test_reproduce_catches_a_report_that_softens_a_sentence(tmp_path, capsys):
    run, out = setup(tmp_path)
    rep = (out / "report.txt").read_text()
    assert "the claim fails" in rep
    (out / "report.txt").write_text(rep.replace("the claim fails", "the claim mostly holds"))
    code, text = repro(run, capsys)
    assert code == 1 and "report.txt states verdicts.P1.sentences.tool_live" in text


def test_reproduce_is_independent_of_the_analysis_code():
    tree = ast.parse((HARNESS / "analysis" / "reproduce.py").read_text())
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add(node.module or "")
            mods |= {f"{node.module}.{a.name}" for a in node.names}
    assert not any("analyse_lineage" in m or m.endswith("stats") or "analysis.stats" in m for m in mods), mods
    assert {m for m in mods if m.split(".")[0] in ("analysis", "common", "replay", "shim")} <= {"common", "common.constants"}


def test_fetched_layout_with_erased_copies_inside_the_run(tmp_path, capsys):
    """A run fetched from the volume holds the erased copies as R/erase_<cond>/."""
    run = make_run(tmp_path)
    for cond in ("user", "tenant"):
        (tmp_path / f"run_erase_{cond}").rename(run / f"erase_{cond}")
    assert A.main(["--run-dir", str(run)]) == 0
    capsys.readouterr()
    code, text = repro(run, capsys)
    assert code == 0, text[-2000:]


@pytest.mark.parametrize("kw", [{"uncalled": {"tool_derivable": 1, "tool_live": 12}},          # A11 D2 not evaluable
                                {"uncalled": {"tool_derivable": 6, "tool_live": 6}},           # A11 D2 evaluable split
                                {"r_conc_real_or_rate": 0.5, "seqref_real_t1_or_rate": 0.6},   # A11 D5 not attributed
                                {"r_conc_or_rate": 0.5, "seqref_t1_or_rate": 0.0},            # A11 D5 both refs fail
                                {"order_control_rate": 0.84},                                 # A12 D1 order control fails
                                {"order_control_rate": 0.84, "order_control_real_rate": 0.84, "nopc_t1_or_rate": 0.74},
                                {"nopc_t1_or_rate": 0.74},                                    # A12 D1 cache control fails
                                {"order_control_missing": True},                              # A12 D1 not evaluable
                                {"order_control_unequal_prompts": 7},
                                {"r_conc_or_rate": 1.0, "r_conc_real_or_rate": 1.0, "nopc_t1_or_rate": 0.5}])
def test_reproduce_passes_on_a11_branches(tmp_path, capsys, kw):
    run, _ = setup(tmp_path, **kw)
    code, out = repro(run, capsys)
    assert code == 0, out[-3000:]


def test_reproduce_catches_a12_tampering(tmp_path, capsys):
    """A12 (D1): the order-control figure, its verdict and the scope wording are re-derived."""
    run, out = setup(tmp_path / "a", order_control_rate=0.84)
    _edit_csv(out / "p5b_scope.csv", {"arm": "r_conc"}, "order_control_reaches", "1")
    code, text = repro(run, capsys)
    assert code == 1 and "p5b_scope['r_conc', 't1'].order_control_reaches" in text
    run, out = setup(tmp_path / "b", order_control_rate=0.84, order_control_real_rate=0.84)
    vf = out / "verdicts.json"
    v = json.loads(vf.read_text())
    v["P5b"]["sentence"] = v["P5b"]["sentence"].replace("scoped to batch-invariant capture",
                                                        "scoped to one-at-a-time or batch-invariant capture")
    vf.write_text(json.dumps(v))
    code, text = repro(run, capsys)
    assert code == 1 and "says 'one-at-a-time or' only when" in text


def test_reproduce_catches_a_flipped_attribution(tmp_path, capsys):
    run, out = setup(tmp_path, r_conc_real_or_rate=0.5, seqref_real_t1_or_rate=0.6)
    _edit_csv(out / "p5b_scope.csv", {"arm": "r_conc_real"}, "attribution", "batching")
    code, text = repro(run, capsys)
    assert code == 1 and "p5b_scope['r_conc_real', 't1'].attribution" in text
