"""Amendment A12: its two measurement changes.

D2  the replay clock differs from the capture clock in date, hour, minute and second
D1  the order control of P5b, as the scorer writes it (the rule itself is tested in
    test_analysis_rules.py and re-derived in test_analysis_reproduce.py)
"""
import json
import random

import pytest

from analysis.schema import ORDER_CONTROL_COLUMNS
from analysis.score import or_attribution, order_control
from common.arms import CACHE_CONTROL, CAPTURE_ARMS, ORDER_CONTROL, REPLAY_ARMS
from common.constants import OR_ATTRIBUTION_ORDER
from common.util import utc_iso_seconds
from conftest import read_csv, read_jsonl
from replay import replay as RP
from shim.capture import TOOL_DELAY_MS
from shim.tools import ToolEnv, execute


# ------------------------------------------------------------------ D2: replay clock
def test_d2_offset_value():
    assert RP.REPLAY_EPOCH_OFFSET_MS == ((30 * 24 + 7) * 3600 + 13 * 60 + 29) * 1000
    assert RP.REPLAY_EPOCH_OFFSET_MS % (24 * 3600 * 1000) != 0            # not a whole number of days


def _parts(iso: str):
    date, clock = iso.rstrip("Z").split("T")
    return (date,) + tuple(clock.split(":"))


def test_d2_every_field_of_the_clock_answer_differs():
    """For any capture time, the clock tool's answer at replay differs in date, hour, minute and
    second, so no answer built from any of them reproduces by accident."""
    rng = random.Random(1)
    base = 1_794_000_000_000
    times = [base + i * 37_000 + rng.randrange(30_000) for i in range(4000)]
    times += [base + s * 1000 for s in range(0, 86_400, 61)]              # every minute and second value
    for ts in times:
        cap = _parts(utc_iso_seconds(ts + TOOL_DELAY_MS))
        rep = _parts(utc_iso_seconds(ts + RP.REPLAY_EPOCH_OFFSET_MS + TOOL_DELAY_MS))
        assert all(a != b for a, b in zip(cap, rep)), (cap, rep)


def test_d2_replayer_clock_and_other_tools(tiny_run):
    """The replayer's clock is the capture time of the request plus the offset. The versioned
    lookup and the live lookup do not read the clock: their results are the same at any time."""
    run, _ = tiny_run
    rp = RP.Replayer(run, "main", task="test-a12", generate="share_only")
    man = json.loads((run / "workload" / "manifest.json").read_text())
    assert rp.epoch_ms == man["base_timestamp_ms"] + RP.REPLAY_EPOCH_OFFSET_MS
    req = next(r for r in read_jsonl(run / "workload" / "requests.jsonl") if r["sub"] == "clock")

    class V:
        tools, ts_ms = [], req["timestamp_ms"]
    env = rp.tool_env(V)
    at_replay, _ = execute("clock", {}, env)
    at_capture = utc_iso_seconds(req["timestamp_ms"] + TOOL_DELAY_MS)
    assert at_replay == utc_iso_seconds(req["timestamp_ms"] + TOOL_DELAY_MS + RP.REPLAY_EPOCH_OFFSET_MS)
    assert all(a != b for a, b in zip(_parts(at_capture), _parts(at_replay)))
    for now in (0, 10 ** 13):
        e = ToolEnv(env.catalog, env.catalog_version, env.stock, lambda: now)
        for tool, key in (("catalog_lookup", sorted(e.catalog(e.catalog_version))[0]),
                          ("stock_lookup", sorted(e.stock())[0])):
            assert execute(tool, {"key": key}, e) == execute(tool, {"key": key}, env)
        assert execute("calculator", {"expression": "2+3"}, e)[0] == "5"


# ------------------------------------------------------------------ D1: order control
def test_d1_arms():
    assert ORDER_CONTROL == {"r_conc": "seqref", "r_conc_real": "seqref_real"}
    assert CACHE_CONTROL == {"r_conc_real": "seqref_real_nopc"}
    for arm, ref in ORDER_CONTROL.items():
        cap = CAPTURE_ARMS[REPLAY_ARMS[arm]["capture"]]
        assert CAPTURE_ARMS[ref]["model"] == cap["model"]                 # same model
        assert CAPTURE_ARMS[ref]["layout"] == "a" and REPLAY_ARMS[arm]["layout"] == "a"   # both one at a time
        assert CAPTURE_ARMS[ref]["subset"] == "s1000q" and cap["subset"] == "s1000"       # same requests, other order
        assert "t1" in REPLAY_ARMS[arm]["tiers"]
    assert "A12 D1" in CAPTURE_ARMS["seqref_real_nopc"]["rule"] and "no rule" not in REPLAY_ARMS["seqref_real_nopc"]["rule"]


def test_d1_label_says_condition_not_cause():
    base = {"model_repo": "m", "model_revision": "r", "gpu_class": "H100", "engine_layout": "d"}
    assert or_attribution(base, dict(base, engine_layout="a")) == "engine_condition"
    assert OR_ATTRIBUTION_ORDER == ["model", "hardware", "engine_condition"]


@pytest.mark.parametrize("arm", sorted(ORDER_CONTROL))
def test_d1_run_local_writes_the_order_control(tiny_run, arm):
    run, _ = tiny_run
    rows = read_csv(run / "scores" / f"order_control_{arm}.csv")
    scored = [r for r in read_csv(run / "scores" / f"{arm}.csv") if r["tier"] == "t1"]
    assert rows and list(rows[0]) == ORDER_CONTROL_COLUMNS
    assert sorted(r["request_id"] for r in rows) == sorted(r["request_id"] for r in scored)
    assert {r["reference_arm"] for r in rows} == {ORDER_CONTROL[arm]} and {r["tier"] for r in rows} == {"t1"}
    assert {r["prompt_equal"] for r in rows} == {"1"}          # same request, same pins: the same first prompt
    assert {r["output_equal"] for r in rows} <= {"0", "1"}
    assert all(r["capture_task_id"] and r["replay_task_id"] and r["capture_task_id"] != r["replay_task_id"]
               for r in rows)


def _row(rid, psha, text, task, call=0):
    return {"request_id": rid, "call_index": call, "prompt_sha256": psha, "output_text": text, "task_id": task}


def test_d1_order_control_definition(tmp_path):
    """First call only; requests in both sets only; prompt equality recorded, not assumed; outputs
    compared after the normalisation of OR-exact."""
    run = tmp_path / "run"
    (run / "workload").mkdir(parents=True)
    (run / "workload" / "requests.jsonl").write_text("".join(
        json.dumps({"request_id": f"r{i}", "stratum": "plain"}) + "\n" for i in range(6)))
    cap = [_row("r0", "p0", "same", "cap"), _row("r0", "p0b", "second call differs", "cap", 1),
           _row("r1", "p1", "trailing space  \r\n", "cap"), _row("r2", "p2", "capture text", "cap"),
           _row("r3", "p3", "x", "cap"), _row("r4", "p4", "only in the capture", "cap")]
    rep = [_row("r0", "p0", "same", "rep"), _row("r0", "p0b", "another second call", "rep", 1),
           _row("r1", "p1", "trailing space\n", "rep"), _row("r2", "p2", "replay text", "rep"),
           _row("r3", "other prompt", "x", "rep"), _row("r5", "p5", "only in the replay", "rep")]
    (run / "raw" / "seqref").mkdir(parents=True)
    (run / "raw" / "seqref" / "000.outputs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in cap))
    (run / "raw" / "seqref" / "000.A.outputs.jsonl").write_text(json.dumps(_row("r5", "p5", "a P0 file", "x")) + "\n")
    (run / "replay" / "r_conc" / "t1").mkdir(parents=True)
    (run / "replay" / "r_conc" / "t1" / "000.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rep))
    (run / "replay" / "r_conc" / "t0u").mkdir()
    (run / "replay" / "r_conc" / "t0u" / "000.jsonl").write_text(json.dumps(_row("r4", "p4", "t0u is not used", "rep")) + "\n")
    out = order_control(run, "r_conc")
    got = {r["request_id"]: (r["prompt_equal"], r["output_equal"]) for r in read_csv(out)}
    assert got == {"r0": ("1", "1"), "r1": ("1", "1"), "r2": ("1", "0"), "r3": ("0", "1")}
    assert out.name == "order_control_r_conc.csv"


def test_d1_score_stage_writes_the_order_control():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "modal_app"))
    import inspect
    import stages
    assert stages.score_arms(40)["order_control"] == ["r_conc", "r_conc_real"]
    src = inspect.getsource(stages.stage_score)
    assert src.index("order_control, view.local") < src.index("analysis.analyse_lineage")
