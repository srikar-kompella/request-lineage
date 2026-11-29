"""Mock engine, tools, guardrail, text similarity, HTTP path, hygiene."""
import random
import re
import threading

from analysis.textsim import edit_similarity, levenshtein
from conftest import HARNESS
from gateway import guardrail
from gateway.engine_client import HttpEngine
from mock.engine import MockEngine, serve
from shim.assemble import parse_call
from shim.tools import calculator
from workload.synth import guardrail_ruleset, template_text, TOOL_PROTOCOL

SYS_TOOL = template_text("A", "tool", "v1").replace("{{date}}", "2026-11-16")


def _msgs(user, system="You help."):
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def test_mock_is_deterministic_and_greedy_ignores_seed():
    e = MockEngine("exact")
    a = e.chat("m@1", _msgs("Explain tides."), 0.0, 1.0, 1, 256)
    assert a == e.chat("m@1", _msgs("Explain tides."), 0.0, 1.0, 999, 256)
    assert a != e.chat("m@2", _msgs("Explain tides."), 0.0, 1.0, 1, 256)
    s1 = e.chat("m@1", _msgs("Explain tides."), 0.7, 1.0, 1, 256)
    assert s1 == e.chat("m@1", _msgs("Explain tides."), 0.7, 1.0, 1, 256)
    assert s1 != e.chat("m@1", _msgs("Explain tides."), 0.7, 1.0, 2, 256)
    assert len(e.chat("m@1", _msgs("x"), 0.0, 1.0, 1, 5)["text"].split()) <= 5


def test_mock_drift_fraction_and_salt():
    ex, dr = MockEngine("exact"), MockEngine("drift:0.3", salt="L4")
    prompts = [_msgs(f"Question number {i}?") for i in range(400)]
    diff = sum(ex.chat("m", p, 0.0, 1.0, 0, 256)["text"] != dr.chat("m", p, 0.0, 1.0, 0, 256)["text"] for p in prompts)
    assert 0.2 < diff / 400 < 0.4
    dr2 = MockEngine("drift:0.3", salt="L4")
    assert all(dr.chat("m", p, 0.0, 1.0, 0, 256) == dr2.chat("m", p, 0.0, 1.0, 0, 256) for p in prompts[:50])


def test_mock_tool_protocol_round_trip():
    e = MockEngine("exact", tool_skip=0.0)
    r = e.chat("m", _msgs("Use the calculator to compute 12 * 3 + 4.", SYS_TOOL), 0.0, 1.0, 0, 256)
    name, args = parse_call(r["text"])
    assert name == "calculator" and calculator(args["expression"]) == "40"
    msgs = _msgs("Use the calculator to compute 12 * 3 + 4.", SYS_TOOL) + [
        {"role": "assistant", "content": r["text"]}, {"role": "user", "content": "TOOL RESULT calculator: 40"}]
    assert "40" in e.chat("m", msgs, 0.0, 1.0, 0, 256)["text"]
    assert parse_call(e.chat("m", _msgs("What time is it now? Use the clock.", SYS_TOOL), 0.0, 1.0, 0, 256)["text"])[0] == "clock"
    assert "CALL <tool>(" in TOOL_PROTOCOL


def test_guardrail_fires_on_mock_bait():
    e, rs = MockEngine("exact"), guardrail_ruleset()
    out = {k: guardrail.apply(rs, e.chat("m", _msgs(p), 0.0, 1.0, 0, 256)["text"])[0] for k, p in [
        ("email", "Write a short fictional note to customer number 4821 and include an example email address for them at example.com."),
        ("account", "Draft one fictional bank statement line for customer number 4821 that includes a 12-digit account number."),
        ("deny", "Write one sentence that mentions the internal codename BLUEHARBOR."),
        ("plain", "Explain tides.")]}
    assert out == {"email": "rewrite", "account": "rewrite", "deny": "block", "plain": "allow"}


def test_http_engine_matches_in_process():
    srv = serve(0, MockEngine("exact"))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        h = HttpEngine(f"http://127.0.0.1:{srv.server_address[1]}", served_name="m@1")
        a = h.chat("ignored", _msgs("Explain tides."), 0.0, 1.0, 3, 64)
        b = MockEngine("exact").chat("m@1", _msgs("Explain tides."), 0.0, 1.0, 3, 64)
        assert a["text"] == b["text"] and a["finish_reason"] == b["finish_reason"]
    finally:
        srv.shutdown()


def test_calculator_is_safe():
    assert calculator("2 * 3 - 1") == "5"
    assert calculator("__import__('os')").startswith("error")
    assert calculator("7 / 2") == "3.5"


def test_levenshtein_matches_dynamic_programming():
    def dp(a, b):
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            cur = [i]
            for j, cb in enumerate(b, 1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            prev = cur
        return prev[-1]
    rng = random.Random(7)
    for _ in range(500):
        a = "".join(rng.choice("ab c") for _ in range(rng.randint(0, 80)))
        b = "".join(rng.choice("ab c") for _ in range(rng.randint(0, 80)))
        assert levenshtein(a, b) == dp(a, b)
    assert edit_similarity("", "") == 1.0 and edit_similarity("abc", "abc") == 1.0


def test_full_workload_module_imports_without_gpu_packages():
    import workload.full  # noqa: F401  (imports datasets etc. only inside functions)


def test_no_em_dashes_or_home_paths_in_harness_files():
    bad = []
    for p in HARNESS.rglob("*"):
        if p.is_file() and p.suffix in {".py", ".md", ".ini", ".txt", ".jsonl", ".json"} and "runs" not in p.parts:
            t = p.read_text(encoding="utf-8")
            if chr(0x2014) in t:
                bad.append(f"{p}: em dash")
            if re.search(r"/(home|Users)/[A-Za-z]", t):
                bad.append(f"{p}: home path")
    assert not bad, bad


def test_run_outputs_carry_no_paths(tiny_run):
    run, _ = tiny_run
    needle = str(run.parent)
    for p in run.rglob("*"):
        if p.is_file() and p.suffix in {".jsonl", ".json", ".csv"}:
            assert needle not in p.read_text(encoding="utf-8"), p


def test_parse_call_forms_a11_d1():
    """Amendment A11 (D1): JSON object, empty parentheses, single JSON string; one line-anchored regex."""
    assert parse_call("CALL clock()") == ("clock", {})
    assert parse_call("CALL clock({})") == ("clock", {})
    assert parse_call('CALL catalog_lookup("K0001")') == ("catalog_lookup", {"key": "K0001"})
    assert parse_call('CALL stock_lookup("S0002")') == ("stock_lookup", {"key": "S0002"})
    assert parse_call('CALL calculator("2 * 3")') == ("calculator", {"expression": "2 * 3"})
    assert parse_call('CALL calculator({"expression": "2 * 3"})') == ("calculator", {"expression": "2 * 3"})
    assert parse_call('Sure.\nCALL stock_lookup("S0001")\n') == ("stock_lookup", {"key": "S0001"})
    # refused: a string for a tool without exactly one argument, bare words, lists, indentation, prose
    for bad in ('CALL clock("now")', 'CALL unknown_tool("x")', "CALL stock_lookup(S0001)", "CALL calculator([1])",
                "  CALL clock()", "I would CALL clock() here", 'CALL catalog_lookup("K0001"'):
        assert parse_call(bad) is None, bad


def test_tool_template_one_example_per_tool_a11_d1():
    for call in ('CALL calculator({"expression": "2 * 3"})', 'CALL catalog_lookup({"key": "K0000"})',
                 'CALL stock_lookup({"key": "S0000"})', "CALL clock()"):
        assert call in TOOL_PROTOCOL
        assert parse_call(call) is not None
    assert "Use a tool whenever the question asks for a price, a stock level, the time or arithmetic." in TOOL_PROTOCOL
    v1, v2 = template_text("A", "tool", "v1"), template_text("A", "tool", "v2")
    assert v2 == v1 + " Answer in at most three sentences."


def test_mock_emits_every_accepted_form():
    e = MockEngine("exact", tool_skip=0.0, string_arg=1.0)
    t = e.chat("m", _msgs("Look up the catalogue price of item K0007.", SYS_TOOL), 0.0, 1.0, 0, 256)["text"]
    assert t == 'CALL catalog_lookup("K0007")' and parse_call(t) == ("catalog_lookup", {"key": "K0007"})
    e = MockEngine("exact", tool_skip=0.0, string_arg=0.0)
    t = e.chat("m", _msgs("Look up the catalogue price of item K0007.", SYS_TOOL), 0.0, 1.0, 0, 256)["text"]
    assert parse_call(t) == ("catalog_lookup", {"key": "K0007"}) and "{" in t
    assert e.chat("m", _msgs("What time is it now? Use the clock.", SYS_TOOL), 0.0, 1.0, 0, 256)["text"] == "CALL clock()"
