"""P4: the control split. Provider and deployer records under two partitions of the
user-supplied content, plus the handoff record that joins them (PREREGISTRATION P4).

    python3 -m inject.split --run-dir R [--capture main] [--subset s1000]

Built from the capture arm's t1 and t0u records (no raw/ access). Outputs, under
records/p4/<variant>/all.jsonl, records the replay tool reads like any tier:
  prov_gkeep    model, routing, decoding, timing, guardrail, digests + the bodies it received by reference
  prov_gdigest  the same with body digests only
  dep_gkeep     template id/version, policy version, retrieval ids, tool calls, end-user id, decoding it requested
  dep_gdigest   dep_gkeep + the user's turn by reference
  joint_*       deployer record + handoff (+ provider body references under G-keep)
and records/p4/handoff/all.jsonl: correlation id + the provider's exported subset.
"""
from __future__ import annotations

import argparse
import copy

from common.paths import RunPaths
from common.workdir import staged
from common.util import write_jsonl
from processor.reference import op
from replay.replay import load_records

PROVIDER_RESOURCE = ["lineage.request.id", "lineage.tenant.id", "lineage.capture.task_id", "lineage.model.revision",
                     "lineage.hardware.gpu_class", "lineage.hardware.driver", "lineage.engine.layout",
                     "lineage.engine.batch_invariant"]
DEPLOYER_RESOURCE = ["lineage.request.id", "lineage.tenant.id", "lineage.user.id", "lineage.tenant.policy_version",
                     "lineage.capture.task_id"]
PROVIDER_CHAT = ["gen_ai.operation.name", "gen_ai.request.model", "gen_ai.response.model", "gen_ai.request.temperature",
                 "gen_ai.request.top_p", "gen_ai.request.seed", "gen_ai.request.max_tokens",
                 "gen_ai.response.finish_reasons", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                 "lineage.prompt.sha256", "lineage.output.sha256", "lineage.guardrail.decision",
                 "lineage.guardrail.ruleset_version"]
DEPLOYER_CHAT = ["gen_ai.operation.name", "gen_ai.prompt.name", "gen_ai.prompt.version", "gen_ai.request.temperature",
                 "gen_ai.request.top_p", "gen_ai.request.seed", "gen_ai.request.max_tokens"]
HANDOFF_RESOURCE = ["lineage.model.revision", "lineage.hardware.gpu_class", "lineage.hardware.driver",
                    "lineage.engine.layout", "lineage.engine.batch_invariant"]
HANDOFF_CHAT = ["gen_ai.request.model", "lineage.prompt.sha256", "lineage.guardrail.ruleset_version"]


def _pick(d: dict, keys: list[str]) -> dict:
    return {k: d[k] for k in keys if k in d}


def _chat_span(s: dict, keys: list[str]) -> dict:
    return {"name": s["name"], "start_time_unix_nano": s["start_time_unix_nano"], "attributes": _pick(s["attributes"], keys)}


def provider(t1: dict, keep: bool) -> dict:
    rec = {"lineage.record.version": t1["lineage.record.version"], "tier": "prov_gkeep" if keep else "prov_gdigest",
           "resource": _pick(t1["resource"], PROVIDER_RESOURCE),
           "spans": [_chat_span(s, PROVIDER_CHAT) for s in t1["spans"] if op(s) == "chat"]}
    if keep:
        # The body the gateway received: input messages (which reference the user's turn),
        # the user's turn they point at, and the outputs it returned.
        rec["content"] = [r for r in t1["content"] if r["element"] in ("user_turn", "input_messages", "output_messages")]
    return rec


def deployer(t1: dict, t0u: dict, keep: bool) -> dict:
    spans = []
    for s in t1["spans"]:
        if op(s) == "chat":
            spans.append(_chat_span(s, DEPLOYER_CHAT))
        else:
            spans.append(copy.deepcopy(s))   # retrieval (ids, scores, corpus version) and tool calls (handles)
    rec = {"lineage.record.version": t1["lineage.record.version"], "tier": "dep_gkeep" if keep else "dep_gdigest",
           "resource": _pick(t1["resource"], DEPLOYER_RESOURCE), "spans": spans}
    if not keep:
        rec["content"] = [r for r in t0u["content"] if r["element"] == "user_turn"]
    return rec


def handoff(t1: dict) -> dict:
    chats = [s for s in t1["spans"] if op(s) == "chat"]
    return {"correlation_id": t1["resource"]["lineage.request.id"],
            "resource": _pick(t1["resource"], HANDOFF_RESOURCE),
            "calls": [_pick(s["attributes"], HANDOFF_CHAT) for s in chats]}


def joint(dep: dict, ho: dict, prov: dict, keep: bool) -> dict:
    rec = copy.deepcopy(dep)
    rec["tier"] = "joint_gkeep" if keep else "joint_gdigest"
    rec["resource"].update(ho["resource"])
    chats = [s for s in rec["spans"] if op(s) == "chat"]
    for s, c in zip(chats, ho["calls"]):
        s["attributes"].update(c)
    if keep:
        have = {(r["element"], r["index"]) for r in rec.get("content", [])}
        rec["content"] = rec.get("content", []) + [r for r in prov.get("content", [])
                                                   if (r["element"], r["index"]) not in have]
    return rec


def build(run_dir, capture: str = "main", subset: str = "s1000", model: str = "det",
          smoke_k: int | None = None, work_dir=None) -> dict:
    """With smoke_k, only the smoke subset. With work_dir, runs on local disk."""
    inputs = [f"records/{capture}/t1", f"records/{capture}/t0u", "workload"]
    with staged(run_dir, work_dir, inputs, ["records/p4"]) as root:
        return _build(root, capture, subset, model, smoke_k)


def _build(root, capture, subset, model, smoke_k) -> dict:
    from workload.build import load_plan
    paths = RunPaths(root)
    ids = sorted(rid for lst in load_plan(paths, subset, model, smoke_k=smoke_k).values() for rid in lst)
    t1s, t0us = load_records(paths, capture, "t1"), load_records(paths, capture, "t0u")
    missing = [rid for rid in ids if rid not in t1s or rid not in t0us]
    if missing:
        raise RuntimeError(f"{len(missing)} requests of {subset} have no {capture} t1/t0u record, e.g. {missing[0]}")
    out = {k: [] for k in ["prov_gkeep", "prov_gdigest", "dep_gkeep", "dep_gdigest", "joint_gkeep",
                           "joint_gdigest", "handoff"]}
    for rid in ids:
        t1, t0u = t1s[rid], t0us[rid]
        pk, pd = provider(t1, True), provider(t1, False)
        dk, dd = deployer(t1, t0u, True), deployer(t1, t0u, False)
        ho = handoff(t1)
        out["prov_gkeep"].append(pk)
        out["prov_gdigest"].append(pd)
        out["dep_gkeep"].append(dk)
        out["dep_gdigest"].append(dd)
        out["joint_gkeep"].append(joint(dk, ho, pk, True))
        out["joint_gdigest"].append(joint(dd, ho, pd, False))
        out["handoff"].append(ho)
    for k, rows in out.items():
        write_jsonl(paths.records_dir("p4", k) / "all.jsonl", rows)
    return {k: len(v) for k, v in out.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--capture", default="main")
    ap.add_argument("--subset", default="s1000")
    ap.add_argument("--smoke-k", type=int)
    ap.add_argument("--work-dir")
    a = ap.parse_args(argv)
    print("[inject.split]", build(a.run_dir, a.capture, a.subset, smoke_k=a.smoke_k, work_dir=a.work_dir))


if __name__ == "__main__":
    main()
