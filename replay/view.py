"""A replay view: what one record (of any tier or partition) makes available.

Handles come from span attributes; content comes from references (decrypted from
the content tier and checked against the recorded SHA-256) or, for t2, from the
embedded attributes. Missing handles are None. A reference that cannot be read is
listed in `missing` with its status (missing_blob, no_key, bad_tag, digest_mismatch).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from common.util import sha256_hex
from processor import crypto
from processor.reference import extract_content, op, resolve_messages


@dataclass
class View:
    request_id: str
    tenant: str
    capture_task_id: str | None
    ts_ms: int | None
    model_repo: str | None
    model_revision: str | None
    decoding: dict | None
    template: tuple[str, str] | None
    retrieval: dict | None
    tools: list[dict]
    n_calls: int
    prompt_sha256: list[str] | None
    guardrail_version: str | None
    guardrail_decisions: list[str] | None
    policy_version: str | None
    user_id: str | None
    content: dict = field(default_factory=dict)   # (element, index) -> value
    missing: dict = field(default_factory=dict)   # (element, index) -> status


def _handles(resource: dict, spans: list[dict]) -> dict:
    chats = [s for s in spans if op(s) == "chat"]
    rets = [s for s in spans if op(s) == "retrieval"]
    tools = [s for s in spans if op(s) == "execute_tool"]
    c0 = chats[0]["attributes"] if chats else {}
    dec = None
    if "gen_ai.request.temperature" in c0:
        dec = {"temperature": c0["gen_ai.request.temperature"], "top_p": c0["gen_ai.request.top_p"],
               "seed": c0["gen_ai.request.seed"], "max_tokens": c0["gen_ai.request.max_tokens"]}
    tpl = (c0["gen_ai.prompt.name"], c0["gen_ai.prompt.version"]) if "gen_ai.prompt.name" in c0 else None
    retrieval = None
    if rets:
        a = rets[0]["attributes"]
        retrieval = {"corpus_id": a.get("gen_ai.data_source.id"), "version": a.get("lineage.corpus.version"),
                     "doc_ids": [d["id"] for d in a["gen_ai.retrieval.documents"]]}
    digests = [s["attributes"].get("lineage.prompt.sha256") for s in chats]
    decisions = [s["attributes"].get("lineage.guardrail.decision") for s in chats]
    ts = int(chats[0]["start_time_unix_nano"]) // 1_000_000 if chats and "start_time_unix_nano" in chats[0] else None
    return {
        "request_id": resource["lineage.request.id"], "tenant": resource["lineage.tenant.id"],
        "capture_task_id": resource.get("lineage.capture.task_id"), "ts_ms": ts,
        "model_repo": c0.get("gen_ai.request.model"), "model_revision": resource.get("lineage.model.revision"),
        "decoding": dec, "template": tpl, "retrieval": retrieval,
        "tools": [{"name": t["attributes"].get("gen_ai.tool.name"),
                   "version": t["attributes"].get("lineage.tool.version"),
                   "table_version": t["attributes"].get("lineage.tool.table_version"),
                   "key": t["attributes"].get("lineage.tool.key")} for t in tools],
        "n_calls": len(chats),
        "prompt_sha256": digests if digests and all(digests) else None,
        "guardrail_version": c0.get("lineage.guardrail.ruleset_version"),
        "guardrail_decisions": decisions if decisions and all(decisions) else None,
        "policy_version": resource.get("lineage.tenant.policy_version"),
        "user_id": resource.get("lineage.user.id"),
    }


def _resolve(v: View) -> View:
    """Input messages that reference the user's turn are completed from the
    user-turn element; without it they cannot be rebuilt."""
    user = v.content.get(("user_turn", 0))
    for k in sorted(k for k in v.content if k[0] == "input_messages"):
        msgs = resolve_messages(v.content[k], user)
        if msgs is None:
            del v.content[k]
            v.missing[k] = "needs_user_turn"
        else:
            v.content[k] = msgs
    return v


def view_from_record(rec: dict, content_dir, keys_dir, resolve_content: bool = True) -> View:
    v = View(**_handles(rec["resource"], rec["spans"]))
    if not resolve_content:
        return v
    if rec["tier"] == "t2":
        for element, index, value in extract_content(rec["spans"]):
            v.content[(element, index)] = value
        return _resolve(v)
    for ref in rec.get("content", []):
        k = (ref["element"], ref["index"])
        tenant = ref["uri"][len(crypto.URI_SCHEME):].split("/", 1)[0]
        plain, status = crypto.get(content_dir, keys_dir, tenant, ref["id"])
        if plain is None:
            v.missing[k] = status
        elif sha256_hex(plain) != ref["sha256"]:
            v.missing[k] = "digest_mismatch"
        else:
            v.content[k] = json.loads(plain)
    return _resolve(v)


def view_from_spans(spans: list[dict]) -> View:
    """Ground-truth view from raw capture spans (for scoring only; replay never calls this)."""
    from processor.reference import hoist
    resource, hspans = hoist(spans)
    v = View(**_handles(resource, hspans))
    for element, index, value in extract_content(spans):
        v.content[(element, index)] = value
    return v


def decision_path(v: View) -> list[str]:
    """Decision path as comparable steps (P1: completeness against ground truth)."""
    steps = []
    if v.model_revision:
        steps.append(f"model:{v.model_repo}@{v.model_revision}")
    if v.decoding:
        d = v.decoding
        steps.append(f"decoding:{d['temperature']}:{d['top_p']}:{d['seed']}:{d['max_tokens']}")
    if v.template:
        steps.append(f"template:{v.template[0]}@{v.template[1]}")
    if v.policy_version:
        steps.append(f"policy:{v.policy_version}")
    if v.retrieval:
        r = v.retrieval
        steps.append(f"retrieval:{r['corpus_id']}@{r['version']}:{','.join(r['doc_ids'])}")
    for i, t in enumerate(v.tools):
        steps.append(f"tool{i}:{t['name']}@{t['version']}:{t['table_version'] or ''}:{t['key'] or ''}")
    if v.guardrail_version and v.guardrail_decisions:
        steps.append(f"guardrail:{v.guardrail_version}:{'/'.join(v.guardrail_decisions)}")
    steps.append(f"calls:{v.n_calls}")
    return steps
