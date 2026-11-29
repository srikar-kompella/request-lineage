"""Regenerate the golden files. Run only when the record format changes on purpose:

    python3 tests/golden/make_golden.py            # golden input from a tiny mock run, then every record file
    python3 tests/golden/make_golden.py --records  # keep input.spans.jsonl, rebuild the edge input and records

input.spans.jsonl: three captured requests (plain, retrieval, tool with two calls) from a
tiny mock run. <tier>.jsonl: the reference projection of each (arm id "golden").
edge.spans.jsonl: the golden requests mutated to reach the processor's edge cases (integration
W2 a to f, and the Python equality semantics); edge.<tier>.jsonl: their reference projection.
The Go processor's unit tests must reproduce every record file byte for byte (make sync-golden).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from common.constants import ALL_TIERS  # noqa: E402
from common.util import canonical_json, read_jsonl  # noqa: E402
from gateway.otlp import request_id_of, spans_of  # noqa: E402
from processor.reference import project  # noqa: E402


def capture_golden_input() -> list[dict]:
    from shim.capture import capture_shard
    from workload.build import build
    os.environ["LINEAGE_FIXED_TIME"] = "1"
    os.environ["MOCK_MODE"] = "exact"
    with tempfile.TemporaryDirectory() as tmp:
        run = Path(tmp) / "g"
        build(run, "tiny")
        capture_shard(run, "main", "000", task="golden-capture")
        reqs = {r["request_id"]: r for r in read_jsonl(run / "workload" / "requests.jsonl")}
        exports = read_jsonl(run / "raw" / "main" / "000.spans.jsonl")
    picked, want = [], ["plain", "retrieval", "tool"]
    for e in exports:
        st = reqs[request_id_of(e)]["stratum"]
        kind = "tool" if st.startswith("tool") and len([s for s in spans_of(e) if s["name"].startswith("chat")]) == 2 else st
        if want and kind == want[0]:
            picked.append(e)
            want.pop(0)
    assert not want, want
    return picked


# ------------------------------------------------------------------ edge cases (W2)
def _attr(span: dict, key: str) -> dict | None:
    return next((a for a in span["attributes"] if a["key"] == key), None)


def _get_any(span, key):
    return json.loads(_attr(span, key)["value"]["stringValue"])


def _set_any(span, key, value):
    a = _attr(span, key)
    v = {"stringValue": canonical_json(value)}
    if a is None:
        span["attributes"].append({"key": key, "value": v})
        span["attributes"].sort(key=lambda x: x["key"])
    else:
        a["value"] = v


def _spans(export):
    return export["resourceSpans"][0]["scopeSpans"][0]["spans"]


TWO_PARTS = [{"type": "text", "content": "First part of the question."},
             {"type": "text", "content": "Second part, with a non-ASCII e: é."}]


def edge_exports(golden: list[dict]) -> list[dict]:
    """One request per edge case, each with its own request id (edge00, edge01, ...)."""
    plain, retrieval, tool = golden
    out = []

    def variant(base, fn):
        e = json.loads(json.dumps(base))
        rid = f"edge{len(out):02d}"
        for s in _spans(e):
            _attr(s, "lineage.request.id")["value"] = {"stringValue": rid}
        fn(_spans(e))
        out.append(e)

    def set_user(span, parts):
        m = _get_any(span, "gen_ai.input.messages")
        m[1]["parts"] = parts
        _set_any(span, "gen_ai.input.messages", m)

    # d: passages, never all or nothing
    def empty_docs(sp):
        _set_any(sp[0], "gen_ai.retrieval.documents", [])

    def one_doc_without_content(sp):
        docs = _get_any(sp[0], "gen_ai.retrieval.documents")
        del docs[1]["content"]
        _set_any(sp[0], "gen_ai.retrieval.documents", docs)

    # a: a user message with several parts
    def two_part_user_message(sp):
        set_user(sp[0], TWO_PARTS)

    def two_part_user_message_both_calls(sp):
        set_user(sp[0], TWO_PARTS)
        set_user(sp[2], TWO_PARTS)

    # b: a non-text first part
    def non_text_user_part(sp):
        set_user(sp[0], [{"type": "uri", "modality": "image", "uri": "lineage-test://image/1"},
                         {"type": "text", "content": "What is in this picture?"}])

    # c: the user's turn on later chat spans
    def no_end_user_on_first_chat(sp):
        _attr(sp[1], "lineage.evidence.origin")["value"] = {
            "arrayValue": {"values": [{"stringValue": "template"}, {"stringValue": "template"}]}}

    def later_chat_with_another_user_message(sp):
        set_user(sp[2], [{"type": "text", "content": "A different end-user message on the second call."}])

    # e: content on spans of other operations, or not consumed by the span's operation
    def other_operation(sp):
        _attr(sp[0], "gen_ai.operation.name")["value"] = {"stringValue": "text_completion"}

    def content_not_consumed_by_operation(sp):
        _set_any(sp[1], "gen_ai.input.messages", [{"role": "user", "parts": [{"type": "text", "content": "tool input"}]}])
        sp[1]["attributes"].append({"key": "gen_ai.prompt.variable.region", "value": {"stringValue": "north"}})
        sp[1]["attributes"].sort(key=lambda x: x["key"])

    # f: system instructions and tool definitions are content
    def system_instructions_and_tool_definitions(sp):
        _set_any(sp[0], "gen_ai.system_instructions", [{"type": "text", "content": "Be brief."}])
        _set_any(sp[0], "gen_ai.tool.definitions", [{"type": "function", "name": "clock", "parameters": {}}])

    # Python equality semantics carried by the Go port
    def int_equals_bool_across_spans(sp):
        _attr(sp[-1], "lineage.engine.batch_invariant")["value"] = {"intValue": "1"}

    for base, fn in [(retrieval, empty_docs), (retrieval, one_doc_without_content), (plain, two_part_user_message),
                     (tool, two_part_user_message_both_calls), (plain, non_text_user_part),
                     (retrieval, no_end_user_on_first_chat), (tool, later_chat_with_another_user_message),
                     (plain, other_operation), (tool, content_not_consumed_by_operation),
                     (plain, system_instructions_and_tool_definitions), (tool, int_equals_bool_across_spans)]:
        variant(base, fn)
    return out


EDGE_CASES = ["empty_docs", "one_doc_without_content", "two_part_user_message", "two_part_user_message_both_calls",
              "non_text_user_part", "no_end_user_on_first_chat", "later_chat_with_another_user_message",
              "other_operation", "content_not_consumed_by_operation", "system_instructions_and_tool_definitions",
              "int_equals_bool_across_spans"]


def write_records(name: str, exports: list[dict]) -> None:
    for tier in ALL_TIERS:
        recs = [project(spans_of(e), tier, "golden", lambda *a: None) for e in exports]
        (HERE / f"{name}{tier}.jsonl").write_text("".join(canonical_json(r) + "\n" for r in recs), encoding="utf-8")


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if "--records" in argv:
        picked = read_jsonl(HERE / "input.spans.jsonl")
    else:
        picked = capture_golden_input()
        (HERE / "input.spans.jsonl").write_text("".join(canonical_json(e) + "\n" for e in picked), encoding="utf-8")
    write_records("", picked)
    edges = edge_exports(picked)
    (HERE / "edge.spans.jsonl").write_text("".join(canonical_json(e) + "\n" for e in edges), encoding="utf-8")
    write_records("edge.", edges)
    print("golden files written")


if __name__ == "__main__":
    main()
