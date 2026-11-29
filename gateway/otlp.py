"""OTLP JSON encoding of spans (one ExportTraceServiceRequest per line).

Attributes of registry type `any` (messages, documents, tool arguments and
results) are serialised as JSON strings in stringValue, as common
instrumentations do. Trace and span ids are derived from the request id so that
files are deterministic. Span start and end times are the logical request
timestamp (wall-clock timing lives only in outputs.jsonl t_start/t_end).
"""
from __future__ import annotations

import json

from common.util import canonical_json, sha256_hex

# Registry attributes of type `any` (genai_registry_e6658f14.yaml).
ANY_KEYS = {"gen_ai.input.messages", "gen_ai.output.messages", "gen_ai.retrieval.documents",
            "gen_ai.tool.call.arguments", "gen_ai.tool.call.result", "gen_ai.system_instructions",
            "gen_ai.tool.definitions"}


def encode_value(key: str, v):
    if key in ANY_KEYS:
        return {"stringValue": canonical_json(v)}
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, str):
        return {"stringValue": v}
    if isinstance(v, list) and all(isinstance(x, str) for x in v):
        return {"arrayValue": {"values": [{"stringValue": x} for x in v]}}
    raise TypeError(f"cannot encode {key}={v!r}")


def decode_value(key: str, v: dict):
    if "stringValue" in v:
        s = v["stringValue"]
        return json.loads(s) if key in ANY_KEYS else s
    if "boolValue" in v:
        return v["boolValue"]
    if "intValue" in v:
        return int(v["intValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "arrayValue" in v:
        return [x["stringValue"] for x in v["arrayValue"].get("values", [])]
    raise TypeError(f"cannot decode {key}")


def trace_id(request_id: str, arm: str) -> str:
    return sha256_hex(f"trace|{arm}|{request_id}")[:32]


def span_id(request_id: str, arm: str, n: int) -> str:
    return sha256_hex(f"span|{arm}|{request_id}|{n}")[:16]


def export_request(spans: list[dict], request_id: str, arm: str, service: str) -> dict:
    """spans: list of {"name", "attributes": {...}, "ts_ms"}; returns one OTLP JSON export request."""
    tid = trace_id(request_id, arm)
    out = []
    for n, s in enumerate(spans):
        ns = str(int(s["ts_ms"]) * 1_000_000)
        out.append({
            "traceId": tid, "spanId": span_id(request_id, arm, n),
            "parentSpanId": "", "name": s["name"], "kind": 3 if s["attributes"].get("gen_ai.operation.name") == "chat" else 1,
            "startTimeUnixNano": ns, "endTimeUnixNano": ns,
            "attributes": [{"key": k, "value": encode_value(k, s["attributes"][k])} for k in sorted(s["attributes"])],
        })
    return {"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
        "scopeSpans": [{"scope": {"name": "lineage-harness", "version": "1"}, "spans": out}],
    }]}


def spans_of(export: dict) -> list[dict]:
    """Decode one export request into [{"name", "start_time_unix_nano", "attributes"}]."""
    out = []
    for rs in export["resourceSpans"]:
        for ss in rs["scopeSpans"]:
            for s in ss["spans"]:
                out.append({"name": s["name"], "start_time_unix_nano": s["startTimeUnixNano"],
                            "attributes": {a["key"]: decode_value(a["key"], a["value"]) for a in s["attributes"]}})
    return out


def request_id_of(export: dict) -> str:
    for s in spans_of(export):
        if "lineage.request.id" in s["attributes"]:
            return s["attributes"]["lineage.request.id"]
    raise KeyError("no lineage.request.id")
