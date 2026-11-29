"""Tier definitions (DESIGN.md invariant 5), content encryption, registry conformance, golden records."""
import json
import re
from pathlib import Path

import pytest

from common.constants import ALL_TIERS, CONTENT_ELEMENTS
from conftest import HARNESS, read_jsonl
from gateway.otlp import spans_of
from processor import crypto
from processor.reference import project

GOLDEN = HARNESS / "tests" / "golden"
CONTENT_ATTRS = {"gen_ai.input.messages", "gen_ai.output.messages", "gen_ai.retrieval.query.text",
                 "gen_ai.tool.call.arguments", "gen_ai.tool.call.result"}


def _golden_spans():
    return [spans_of(e) for e in read_jsonl(GOLDEN / "input.spans.jsonl")]


def _attr_keys(rec):
    return {k for s in rec["spans"] for k in s["attributes"]} | set(rec["resource"])


def test_golden_records(tmp_path):
    """The reference projection of three fixed requests (plain, retrieval, tool). The Go
    processor must produce the same canonical records."""
    stored = {}
    put = lambda t, cid, plain: stored.setdefault(cid, plain)
    for tier in ALL_TIERS:
        got = [project(sp, tier, "golden", put) for sp in _golden_spans()]
        want = read_jsonl(GOLDEN / f"{tier}.jsonl")
        assert got == want, tier


def test_tier_contents():
    seen = {}
    put = lambda t, cid, plain: None
    for spans in _golden_spans():
        for tier in ALL_TIERS:
            rec = project(spans, tier, "golden", put)
            elements = {r["element"] for r in rec.get("content", [])}
            keys = _attr_keys(rec)
            if tier == "t2":
                assert "content" not in rec and "gen_ai.input.messages" in keys
                continue
            assert not keys & CONTENT_ATTRS and not any(k.startswith("gen_ai.prompt.variable.") for k in keys), tier
            assert "lineage.prompt.sha256" in keys
            if tier == "t0":
                assert elements == set()
            elif tier == "t0u":
                assert elements == {"user_turn"}
            elif tier == "t1":
                assert elements <= set(CONTENT_ELEMENTS) and {"user_turn", "input_messages", "output_messages"} <= elements
            seen.setdefault(tier, set()).update(elements)
    assert seen["t0u+v"] == {"user_turn", "prompt_vars"}
    assert seen["t0u+vp"] == {"user_turn", "prompt_vars", "passages"}
    assert seen["t0u+vpt"] == {"user_turn", "prompt_vars", "passages", "tool_result"}
    # the retrieval query is the user's turn verbatim, so it is held once, as user_turn;
    # the harness emits no system instructions, tool definitions or content on other operations
    assert seen["t1"] == set(CONTENT_ELEMENTS) - {"retrieval_query", "system_instructions", "tool_definitions",
                                                  "span_content"}


def test_user_turn_held_once_in_t1_and_t2():
    """One blob holds the user's turn in t1; t2 embeds it once."""
    for spans in _golden_spans():
        user = next(v for e, i, v in __import__("processor.reference", fromlist=["x"]).extract_content(spans)
                    if e == "user_turn")
        blobs = {}
        rec = project(spans, "t1", "golden", lambda t, cid, plain: blobs.setdefault(cid, plain))
        needle = json.dumps(user, ensure_ascii=False)[1:-1].encode()
        holding = [cid for cid, plain in blobs.items() if needle in plain]
        assert len(holding) == 1
        uref = [r for r in rec["content"] if r["element"] == "user_turn"][0]
        assert holding == [uref["id"]]
        t2 = json.dumps(project(spans, "t2", "golden"), ensure_ascii=False)
        assert t2.count(json.dumps(user, ensure_ascii=False)[1:-1]) == 1


def test_content_store_dedupes_by_plaintext(tmp_path):
    cdir, kdir = tmp_path / "c", tmp_path / "k"
    from common.util import sha256_hex
    a = crypto.content_address("A", sha256_hex(b'"same"'))
    assert a == crypto.content_address("A", sha256_hex(b'"same"')) != crypto.content_address("B", sha256_hex(b'"same"'))
    crypto.put(cdir, kdir, "A", a, b'"same"')
    crypto.put(cdir, kdir, "A", a, b'"same"')
    assert len(list((cdir / "A").iterdir())) == 1


def test_crypto_roundtrip_key_destruction_and_tamper(tmp_path):
    cdir, kdir = tmp_path / "c", tmp_path / "k"
    cid = crypto.content_address("A", "ab" * 32)
    crypto.put(cdir, kdir, "A", cid, b'"hello"')
    assert crypto.get(cdir, kdir, "A", cid) == (b'"hello"', "ok")
    assert crypto.blob_path(cdir, "A", cid).read_bytes()[12:].find(b"hello") == -1   # encrypted at rest
    p = crypto.blob_path(cdir, "A", cid)
    b = bytearray(p.read_bytes()); b[-1] ^= 1; p.write_bytes(bytes(b))
    assert crypto.get(cdir, kdir, "A", cid)[1] == "bad_tag"
    crypto.key_path(kdir, "A").unlink()
    assert crypto.get(cdir, kdir, "A", cid) == (None, "no_key")
    assert crypto.get(cdir, kdir, "A", "0" * 32)[1] == "missing_blob"


def _registry_keys():
    text = (HARNESS / "processor" / "genai_registry_e6658f14.yaml").read_text()
    return set(re.findall(r"^\s*- key: (gen_ai\.[a-z0-9_.]+)", text, re.M))


def test_every_gen_ai_name_is_in_the_registry_and_every_lineage_name_in_the_profile():
    reg = _registry_keys()
    profile = (HARNESS / "processor" / "PROFILE.md").read_text()
    keys = set()
    for spans in _golden_spans():
        for s in spans:
            keys |= set(s["attributes"])
    gen = {k for k in keys if k.startswith("gen_ai.")}
    lin = {k for k in keys if k.startswith("lineage.")}
    assert gen and lin
    for k in gen:
        base = "gen_ai.prompt.variable" if k.startswith("gen_ai.prompt.variable.") else k
        assert base in reg, k
    for k in lin:
        assert f"`{k}`" in profile, k
    assert keys == gen | lin


def test_raw_spans_of_a_run_use_only_registry_names(tiny_run):
    run, _ = tiny_run
    reg = _registry_keys()
    profile = (HARNESS / "processor" / "PROFILE.md").read_text()
    for f in run.glob("raw/*/*.spans.jsonl"):
        for e in read_jsonl(f):
            for s in spans_of(e):
                for k in s["attributes"]:
                    if k.startswith("gen_ai."):
                        assert (k if not k.startswith("gen_ai.prompt.variable.") else "gen_ai.prompt.variable") in reg, k
                    else:
                        assert k.startswith("lineage.") and f"`{k}`" in profile, k


# ---------------------------------------------------------------------------- edge cases
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("make_golden", GOLDEN / "make_golden.py")
MG = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MG)


def _edge():
    exports = read_jsonl(GOLDEN / "edge.spans.jsonl")
    assert len(exports) == len(MG.EDGE_CASES)
    return {name: spans_of(e) for name, e in zip(MG.EDGE_CASES, exports)}


def _store():
    blobs = {}
    return blobs, (lambda t, cid, plain: blobs.setdefault(cid, plain))


def _view(rec, blobs):
    """A replay view built from in-memory blobs (same decoding as replay.view)."""
    from replay.view import View, _handles, _resolve
    v = View(**_handles(rec["resource"], rec["spans"]))
    if rec["tier"] == "t2":
        from processor.reference import extract_content
        for e, i, val in extract_content(rec["spans"]):
            v.content[(e, i)] = val
    for ref in rec.get("content", []):
        v.content[(ref["element"], ref["index"])] = json.loads(blobs[ref["id"]])
    return _resolve(v)


def _chat_inputs(spans):
    return [s["attributes"]["gen_ai.input.messages"] for s in spans if s["attributes"].get("gen_ai.operation.name") == "chat"]


def test_edge_golden_records():
    """The edge corpus (tests/golden/edge.*) regenerates byte for byte; the Go processor's tests use it too."""
    from common.util import canonical_json
    exports = read_jsonl(GOLDEN / "edge.spans.jsonl")
    for tier in ALL_TIERS:
        got = "".join(canonical_json(project(spans_of(e), tier, "golden", lambda *a: None)) + "\n" for e in exports)
        assert got == (GOLDEN / f"edge.{tier}.jsonl").read_text(encoding="utf-8"), tier


def test_no_tier_writes_a_reference_without_content():
    """Every user-turn reference part in any record resolves from the record's own content."""
    for name, spans in _edge().items():
        for tier in ALL_TIERS:
            blobs, put = _store()
            rec = project(spans, tier, "golden", put)
            text = json.dumps(rec)
            held = {r["element"] for r in rec.get("content", [])}
            refs_in_record = text.count("lineage.content_ref")
            refs_in_blobs = sum(b.decode().count("lineage.content_ref") for b in blobs.values())
            if refs_in_record or refs_in_blobs:
                assert "user_turn" in held or tier == "t2", (name, tier)
                v = _view(rec, blobs)
                assert not v.missing, (name, tier, v.missing)


def test_w2a_several_user_parts_are_held_and_restored():
    for name in ("two_part_user_message", "two_part_user_message_both_calls"):
        spans = _edge()[name]
        for tier in ("t0u", "t1", "t2"):
            blobs, put = _store()
            rec = project(spans, tier, "golden", put)
            v = _view(rec, blobs)
            assert v.content[("user_turn", 0)] == MG.TWO_PARTS, (name, tier)
            if tier in ("t1", "t2"):    # the stored input messages come back exactly as captured
                for i, msgs in enumerate(_chat_inputs(spans)):
                    assert v.content[("input_messages", i)] == msgs, (name, tier, i)
        from processor.reference import user_turn_text
        assert user_turn_text(MG.TWO_PARTS) == "".join(p["content"] for p in MG.TWO_PARTS)
    t2 = json.dumps(project(_edge()["two_part_user_message_both_calls"], "t2", "golden"), ensure_ascii=False)
    assert t2.count(MG.TWO_PARTS[1]["content"]) == 1        # held once in t2 as well


def test_w2b_non_text_first_part_is_stored():
    spans = _edge()["non_text_user_part"]
    original = _chat_inputs(spans)[0][1]["parts"]
    for tier in ("t0u", "t0u+v", "t0u+vp", "t0u+vpt", "t1"):
        blobs, put = _store()
        rec = project(spans, tier, "golden", put)
        v = _view(rec, blobs)
        assert v.content[("user_turn", 0)] == original and not v.missing, tier
    blobs, put = _store()
    v = _view(project(spans, "t1", "golden", put), blobs)
    assert v.content[("input_messages", 0)] == _chat_inputs(spans)[0]


def test_w2c_later_user_turns_get_a_reference_only_when_held():
    # a later chat span with another end-user message keeps it literally
    spans = _edge()["later_chat_with_another_user_message"]
    blobs, put = _store()
    rec = project(spans, "t1", "golden", put)
    v = _view(rec, blobs)
    assert v.content[("input_messages", 1)] == _chat_inputs(spans)[1]
    msgs1 = json.loads(blobs[[r for r in rec["content"] if r["element"] == "input_messages" and r["index"] == 1][0]["id"]])
    assert msgs1[1]["parts"][0]["type"] == "text"           # literal, not a reference
    # no end-user message on the first chat span: no user turn held and no reference anywhere
    spans = _edge()["no_end_user_on_first_chat"]
    for tier in ALL_TIERS:
        blobs, put = _store()
        rec = project(spans, tier, "golden", put)
        assert "lineage.content_ref" not in json.dumps(rec) + "".join(b.decode() for b in blobs.values()), tier
        assert "user_turn" not in {r["element"] for r in rec.get("content", [])}, tier


def test_w2d_passages_are_never_all_or_nothing():
    spans = _edge()["one_doc_without_content"]
    docs = spans[0]["attributes"]["gen_ai.retrieval.documents"]
    for tier in ("t0u+vp", "t0u+vpt", "t1"):
        blobs, put = _store()
        rec = project(spans, tier, "golden", put)
        v = _view(rec, blobs)
        assert v.content[("passages", 0)] == [docs[0]["content"], None, docs[2]["content"]], tier
        kept = rec["spans"][0]["attributes"]["gen_ai.retrieval.documents"]
        assert [d["id"] for d in kept] == [d["id"] for d in docs] and all(set(d) == {"id", "score"} for d in kept)
    blobs, put = _store()
    v = _view(project(_edge()["empty_docs"], "t0u+vp", "golden", put), blobs)
    assert v.content[("passages", 0)] == []


def test_w2e_content_on_other_operations_is_held_under_t1_and_removed_under_t0():
    for name in ("other_operation", "content_not_consumed_by_operation"):
        spans = _edge()[name]
        stray = {k for s in spans for k in s["attributes"]
                 if (k.startswith("gen_ai.input") or k.startswith("gen_ai.output") or k.startswith("gen_ai.prompt.variable"))
                 and s["attributes"].get("gen_ai.operation.name") not in ("chat",)}
        assert stray, name
        for tier in ("t0", "t0u", "t0u+v", "t0u+vp", "t0u+vpt", "t1"):
            blobs, put = _store()
            rec = project(spans, tier, "golden", put)
            assert not _attr_keys(rec) & (CONTENT_ATTRS | stray), (name, tier)
            held = [r for r in rec.get("content", []) if r["element"] == "span_content"]
            if tier == "t1":
                assert held, name
                for r in held:
                    span = spans[r["index"]]["attributes"]
                    value = json.loads(blobs[r["id"]])
                    assert value and all(span[k] == x for k, x in value.items()), (name, value)
            else:
                assert not held, (name, tier)
        t2 = project(spans, "t2", "golden")
        assert stray <= _attr_keys(t2) and "content" not in t2


def test_w2f_system_instructions_and_tool_definitions_are_content():
    spans = _edge()["system_instructions_and_tool_definitions"]
    keys = {"gen_ai.system_instructions", "gen_ai.tool.definitions"}
    for tier in ("t0", "t0u", "t0u+v", "t0u+vp", "t0u+vpt", "t1"):
        blobs, put = _store()
        rec = project(spans, tier, "golden", put)
        assert not _attr_keys(rec) & keys, tier
        els = {r["element"] for r in rec.get("content", [])}
        assert ({"system_instructions", "tool_definitions"} <= els) == (tier == "t1"), tier
    blobs, put = _store()
    v = _view(project(spans, "t1", "golden", put), blobs)
    assert v.content[("system_instructions", 0)] == spans[0]["attributes"]["gen_ai.system_instructions"]
    assert v.content[("tool_definitions", 0)] == spans[0]["attributes"]["gen_ai.tool.definitions"]
    assert keys <= _attr_keys(project(spans, "t2", "golden"))


def test_go_parity_stage_without_a_usable_binary_reports_and_carries_on(tmp_path):
    """An absent or unusable Go binary never stops the run; the report says which."""
    from processor.go_parity import check_shard
    run = tmp_path / "run"
    (run / "raw" / "main").mkdir(parents=True)
    (run / "raw" / "main" / "000.spans.jsonl").write_bytes((GOLDEN / "input.spans.jsonl").read_bytes())
    r = check_shard(run, "main", "000", binary=tmp_path / "missing-binary")
    assert r["status"] == "binary_absent" and "missing-binary" in r["note"] and r["records_compared"] == 0
    assert (run / "records" / "main" / "_000.go_parity.json").exists()
    assert (run / "records" / "main" / "_000.go_sizes.jsonl").read_text() == ""
    fake = tmp_path / "not-an-executable"
    fake.write_bytes(b"\x00\x01 not a program")
    r = check_shard(run, "main", "000", binary=fake)
    assert r["status"] == "binary_unusable" and "continues on the reference records" in r["note"]
