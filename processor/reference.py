"""Stage 1.5: reference lineage processor (Python stand-in for the Go Collector processor).

    python3 -m processor.reference --run-dir R --arm main --shard 000 [--tiers t0,t0u,...]

Input: raw/<arm>/<shard>.spans.jsonl (OTLP JSON, full content). For each request and
tier it writes one record to records/<arm>/<tier>/<shard>.jsonl and the content
that tier references to content/<tenant>/<content_id>.bin (AES-256-GCM, per-tenant
key). Records are canonical JSON (sorted keys, no spaces, UTF-8); record size is
the byte length of that serialisation. See processor/PROFILE.md for every attribute.

Tiers (PREREGISTRATION section 2): t0 metadata only; t0u + user turn by reference;
t0u+v, t0u+vp, t0u+vpt add rendered template variables, retrieved passages and
tool results by reference (the P1 ladder); t1 all content by reference; t2 all
content embedded. A held element is replaced by {element, index, id, sha256, uri}.

The user's turn is held once. In t1 the input messages store a reference part
{"type": "lineage.content_ref", "element": "user_turn"} where the end user's message was,
and the content id is content-addressed within the tenant, so the user-turn element and
every other reference to the same plaintext share one blob. In t2 the user's turn stays
literal in the first call's input messages only; later calls carry the reference part,
and a retrieval query whose text equals the user's turn (the shim queries with the user's
turn verbatim) is dropped. The processor decides this by comparing the two values, so the
profile needs no extra attribute for it.
"""
from __future__ import annotations

import argparse
import copy

from common.ckpt import ShardWriter
from common.workdir import staged
from common.constants import ALL_TIERS, CONTENT_ELEMENTS, TIER_ELEMENTS
from common.paths import RunPaths
from common.util import canonical_bytes, iter_jsonl, sha256_hex, wall_time
from gateway.otlp import spans_of, request_id_of
from processor import crypto

RECORD_VERSION = "lineage-record/1"
# Request-scoped attributes moved from every span to the record's resource.
HOIST = ["lineage.request.id", "lineage.tenant.id", "lineage.user.id", "lineage.tenant.policy_version",
         "lineage.capture.task_id", "lineage.model.revision", "lineage.hardware.gpu_class",
         "lineage.hardware.driver", "lineage.engine.layout", "lineage.engine.batch_invariant"]
VAR_PREFIX = "gen_ai.prompt.variable."
USER_REF = {"type": "lineage.content_ref", "element": "user_turn"}


def op(span: dict) -> str:
    return span["attributes"].get("gen_ai.operation.name", "")


# Content attributes of a span (never left in t0 to t1). The retrieval
# documents' `content` fields are content too; their ids and scores stay.
SYSTEM_INSTRUCTIONS = "gen_ai.system_instructions"
TOOL_DEFINITIONS = "gen_ai.tool.definitions"
DOCUMENTS = "gen_ai.retrieval.documents"
CONTENT_KEYS = ("gen_ai.input.messages", "gen_ai.output.messages", "gen_ai.retrieval.query.text",
                "gen_ai.tool.call.arguments", "gen_ai.tool.call.result", SYSTEM_INSTRUCTIONS, TOOL_DEFINITIONS)
# Which content attributes each operation's named elements consume. Content on a span that its
# operation does not consume (any attribute on a span of another operation) is held as the
# element `span_content` of that span, so it is never dropped without being stored.
CONSUMED = {
    "chat": {"gen_ai.input.messages", "gen_ai.output.messages", SYSTEM_INSTRUCTIONS, TOOL_DEFINITIONS},
    "retrieval": {"gen_ai.retrieval.query.text", DOCUMENTS},
    "execute_tool": {"gen_ai.tool.call.arguments", "gen_ai.tool.call.result"},
}


def is_content_key(k: str) -> bool:
    return k in CONTENT_KEYS or k.startswith(VAR_PREFIX)


def _malformed(what: str) -> ValueError:
    return ValueError(f"malformed request: {what}")


def user_value(msg) -> object:
    """The end user's message as the user-turn element holds it: the text when the message is
    exactly one text part ({"type": "text", "content": ...}), otherwise the whole list of parts,
    so that several parts and non-text parts are all held and restored."""
    if not isinstance(msg, dict) or not isinstance(msg.get("parts"), list):
        raise _malformed("the end user's message has no list of parts")
    parts = msg["parts"]
    if (len(parts) == 1 and isinstance(parts[0], dict) and set(parts[0]) == {"type", "content"}
            and parts[0]["type"] == "text"):
        return parts[0]["content"]
    return copy.deepcopy(parts)


def user_turn_text(value) -> str | None:
    """The user's turn as prompt text: the text itself, or the text parts joined (as
    shim.assemble.from_genai_messages joins them)."""
    if value is None or isinstance(value, str):
        return value
    return "".join(p["content"] for p in value if isinstance(p, dict) and p.get("type") == "text")


def _end_user_message(msgs, origins):
    """(index, message) of the end user's message in a chat span, or (None, None)."""
    if "end_user" not in origins:
        return None, None
    i = origins.index("end_user")
    if not isinstance(msgs, list) or i >= len(msgs):
        raise _malformed("gen_ai.input.messages has no message at the end user's position")
    return i, msgs[i]


def dedupe_messages(msgs: list[dict], origins: list[str], user_turn=None) -> list[dict]:
    """The input messages with the end user's message replaced by a reference part, only when
    the user-turn element holds exactly that message (never a reference without content)."""
    out = copy.deepcopy(msgs)
    i, msg = _end_user_message(out, origins)
    if i is not None and user_turn is not None and user_value(msg) == user_turn:
        out[i]["parts"] = [dict(USER_REF)]
    return out


def user_turn_of(spans: list[dict]):
    """The user-turn element of a request: the end user's message on the first chat span (text,
    or its list of parts), or None when that span has no end-user message."""
    for s in spans:
        if op(s) == "chat":
            a = s["attributes"]
            i, msg = _end_user_message(a.get("gen_ai.input.messages"), a.get("lineage.evidence.origin", []))
            return None if i is None else user_value(msg)
    return None


def query_is_user_turn(attrs: dict, user_turn) -> bool:
    return user_turn is not None and attrs.get("gen_ai.retrieval.query.text") == user_turn


def has_user_ref(msgs: list[dict]) -> bool:
    return any(p.get("type") == USER_REF["type"] for m in msgs for p in m["parts"])


def resolve_messages(msgs: list[dict], user_turn) -> list[dict] | None:
    """Undo dedupe_messages; None when a reference part cannot be resolved."""
    if not has_user_ref(msgs):
        return msgs
    if user_turn is None:
        return None
    out = copy.deepcopy(msgs)
    for m in out:
        parts = []
        for p in m["parts"]:
            if p.get("type") != USER_REF["type"]:
                parts.append(p)
            elif isinstance(user_turn, str):
                parts.append({"type": "text", "content": user_turn})
            else:
                parts.extend(copy.deepcopy(user_turn))
        m["parts"] = parts
    return out


def _documents(a: dict) -> list[dict]:
    docs = a[DOCUMENTS]
    if not isinstance(docs, list) or not all(isinstance(d, dict) for d in docs):
        raise _malformed(f"{DOCUMENTS} is not a list of objects")
    return docs


def passages_of(docs: list[dict]) -> list:
    """Per document its content, or None for a document without content: such a document keeps
    its id (and score) in the metadata and is marked absent here (never all or nothing)."""
    return [d["content"] if "content" in d else None for d in docs]


def leftover_content(a: dict, operation: str) -> dict:
    """Content attributes of a span that its operation's named elements do not consume."""
    used = CONSUMED.get(operation, set())
    out = {k: a[k] for k in a if is_content_key(k) and k not in used
           and not (operation == "chat" and k.startswith(VAR_PREFIX))}
    if DOCUMENTS in a and DOCUMENTS not in used:
        docs = _documents(a)
        if any("content" in d for d in docs):
            out[DOCUMENTS] = passages_of(docs)
    return out


def extract_content(spans: list[dict], dedupe: bool = False) -> list[tuple[str, int, object]]:
    """All content elements of a request as (element, index, value), in span order. With
    dedupe, input messages carry a reference in place of the user's turn (when the user-turn
    element holds exactly that message) and a retrieval query equal to the user's turn is
    omitted. Elements: user_turn, prompt_vars, system_instructions, tool_definitions,
    input_messages, output_messages (chat); retrieval_query, passages (retrieval); tool_args,
    tool_result (execute_tool); span_content (index = span position) for content the span's
    operation does not consume."""
    out = []
    chat_i = tool_i = 0
    user_turn = user_turn_of(spans)
    for si, s in enumerate(spans):
        a = s["attributes"]
        o = op(s)
        if o == "retrieval":
            if "gen_ai.retrieval.query.text" in a and not (dedupe and query_is_user_turn(a, user_turn)):
                out.append(("retrieval_query", 0, a["gen_ai.retrieval.query.text"]))
            out.append(("passages", 0, passages_of(_documents(a))))
        elif o == "chat":
            msgs = a["gen_ai.input.messages"]
            origins = a["lineage.evidence.origin"]
            if chat_i == 0:
                i, msg = _end_user_message(msgs, origins)
                if i is not None:
                    out.append(("user_turn", 0, user_value(msg)))
            pv = {k[len(VAR_PREFIX):]: v for k, v in a.items() if k.startswith(VAR_PREFIX)}
            if pv:
                out.append(("prompt_vars", chat_i, pv))
            if SYSTEM_INSTRUCTIONS in a:
                out.append(("system_instructions", chat_i, a[SYSTEM_INSTRUCTIONS]))
            if TOOL_DEFINITIONS in a:
                out.append(("tool_definitions", chat_i, a[TOOL_DEFINITIONS]))
            out.append(("input_messages", chat_i, dedupe_messages(msgs, origins, user_turn) if dedupe else msgs))
            out.append(("output_messages", chat_i, a["gen_ai.output.messages"]))
            chat_i += 1
        elif o == "execute_tool":
            out.append(("tool_args", tool_i, a["gen_ai.tool.call.arguments"]))
            out.append(("tool_result", tool_i, a["gen_ai.tool.call.result"]))
            tool_i += 1
        rest = leftover_content(a, o if o in CONSUMED else "")
        if rest:
            out.append(("span_content", si, rest))
    return out


def embed_once(spans: list[dict]) -> list[dict]:
    """t2: the user's turn literal in the first call's input messages only."""
    out, chat_i = [], 0
    user_turn = user_turn_of(spans)
    for s in spans:
        s = copy.deepcopy(s)
        a = s["attributes"]
        if op(s) == "chat":
            if chat_i > 0:
                a["gen_ai.input.messages"] = dedupe_messages(a["gen_ai.input.messages"], a["lineage.evidence.origin"],
                                                             user_turn)
            chat_i += 1
        elif op(s) == "retrieval" and query_is_user_turn(a, user_turn):
            a.pop("gen_ai.retrieval.query.text", None)
        out.append(s)
    return out


def strip_content(span: dict) -> dict:
    """The span with every content attribute removed (identifiers and numbers stay)."""
    s = copy.deepcopy(span)
    a = s["attributes"]
    for k in list(a):
        if is_content_key(k):
            del a[k]
    if DOCUMENTS in a:
        a[DOCUMENTS] = [{"id": d["id"], "score": d["score"]} for d in _documents(a)]
    return s


def hoist(spans: list[dict]) -> tuple[dict, list[dict]]:
    res, out = {}, []
    for s in spans:
        s = copy.deepcopy(s)
        for k in HOIST:
            if k in s["attributes"]:
                v = s["attributes"].pop(k)
                if k in res and res[k] != v:
                    raise ValueError(f"{k} differs across spans of one request")
                res[k] = v
        out.append(s)
    return res, out


def project(spans: list[dict], tier: str, arm: str, put=None) -> dict:
    """Project one request's decoded spans to a tier record. `put(tenant, cid, plaintext)`
    stores a content blob; it is required for tiers that hold references."""
    resource, hspans = hoist(spans)
    rec = {"lineage.record.version": RECORD_VERSION, "tier": tier, "resource": resource}
    if TIER_ELEMENTS[tier] == "embedded":
        rec["spans"] = embed_once(hspans)
        return rec
    rec["spans"] = [strip_content(s) for s in hspans]
    held = CONTENT_ELEMENTS if TIER_ELEMENTS[tier] == "all" else TIER_ELEMENTS[tier]
    tenant, rid = resource["lineage.tenant.id"], resource["lineage.request.id"]
    refs = []
    for element, index, value in extract_content(spans, dedupe=True):
        if element not in held:
            continue
        plain = canonical_bytes(value)
        psha = sha256_hex(plain)
        cid = crypto.content_address(tenant, psha)
        put(tenant, cid, plain)
        refs.append({"element": element, "index": index, "id": cid, "sha256": psha,
                     "uri": crypto.uri(tenant, cid)})
    if refs:
        rec["content"] = refs
    return rec


def process_shard(run_dir, arm: str, shard: str, tiers: list[str] | None = None, limit: int | None = None,
                  work_dir=None) -> int:
    """Project one raw shard to every tier. With work_dir it runs on local disk and
    copies its records and new content blobs back to run_dir."""
    tiers = tiers or ALL_TIERS
    rel = [f"records/{arm}/{t}/{shard}.jsonl" for t in tiers] + [
        f"records/{arm}/_{shard}.done", f"records/{arm}/_{shard}.timing.jsonl"]
    inputs = [f"raw/{arm}/{shard}.spans.jsonl", "keys"] + rel
    with staged(run_dir, work_dir, inputs, rel + ["content"]) as root:
        return _process(root, arm, shard, tiers, limit)


def _process(root, arm, shard, tiers, limit) -> int:
    paths = RunPaths(root)
    files = {t: paths.records(arm, t, shard) for t in tiers}
    files["_timing"] = paths.processor_timing(arm, shard)
    w = ShardWriter(files, paths.records_done(arm, shard),
                    key_fns={t: (lambda r: r["resource"]["lineage.request.id"]) for t in tiers})

    def put(tenant, cid, plain):
        crypto.put(paths.content, paths.keys, tenant, cid, plain)

    n = 0
    with w:
        for export in iter_jsonl(paths.raw(arm, shard, "spans")):
            rid = request_id_of(export)
            if rid in w.completed:
                continue
            if limit is not None and n >= limit:
                break
            spans = spans_of(export)
            blocks, timing = {}, []
            for t in tiers:
                t0 = wall_time()
                blocks[t] = [project(spans, t, arm, put)]
                timing.append({"request_id": rid, "tier": t, "t_start": t0, "t_end": wall_time()})
            blocks["_timing"] = timing
            w.write(rid, blocks)
            n += 1
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--shard", required=True)
    ap.add_argument("--tiers", default=",".join(ALL_TIERS))
    ap.add_argument("--work-dir", help="run on this local directory, then copy outputs back")
    a = ap.parse_args(argv)
    n = process_shard(a.run_dir, a.arm, a.shard, a.tiers.split(","), work_dir=a.work_dir)
    print(f"[processor] {a.arm}/{a.shard}: {n} new")


if __name__ == "__main__":
    main()
