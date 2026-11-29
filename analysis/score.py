"""Per-request scoring CSVs (inputs to analyse_lineage.py and reproduce.py, built later).

    python3 -m analysis.score scores --run-dir R --arm main [--embedder fake|bge] [--truth-run-dir R0]
    python3 -m analysis.score p0     --run-dir R --arm p0_det
    python3 -m analysis.score bytes  --run-dir R --arm main          (records/<arm>/<tier>, or records/p4)
    python3 -m analysis.score order_control --run-dir R --arm r_conc (A12 D1: scores/order_control_<arm>.csv)

Ground truth (capture prompts, outputs, decision path) comes from raw/ of the truth
run; scoring is not replay and may read raw/. Columns: analysis/schema.py.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

from analysis.schema import BYTES_COLUMNS, ORDER_CONTROL_COLUMNS, P0_COLUMNS, SCORE_COLUMNS, SCORE_LABELS
from analysis.textsim import cosines, edit_similarity, make_scoring_embedder
from common.arms import CAPTURE_ARMS, ORDER_CONTROL, ORDER_CONTROL_TIER, REPLAY_ARMS
from common.constants import ELEMENT_ORDER
from common.paths import RunPaths
from common.util import canonical_json, iter_jsonl, normalise_output, read_json, read_jsonl, write_json
from common.workdir import copy_tree
from gateway.otlp import request_id_of, spans_of
from processor import crypto
from replay.replay import load_records, records_arm, tier_source
from replay.view import decision_path, view_from_record, view_from_spans


def _by_request(rows) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        out[r["request_id"]].append(r)
    for v in out.values():
        v.sort(key=lambda r: r["call_index"])
    return out


def capture_truth(paths: RunPaths, arm: str) -> dict[str, list[dict]]:
    rows = []
    for f in sorted((paths.root / "raw" / arm).glob("*.outputs.jsonl")):
        if f.name.count(".") == 2:   # <shard>.outputs.jsonl (P0 files are <shard>.<group>.outputs.jsonl)
            rows.extend(iter_jsonl(f))
    return _by_request(rows)


def capture_spans(paths: RunPaths, arm: str) -> dict[str, list[dict]]:
    out = {}
    for f in sorted((paths.root / "raw" / arm).glob("*.spans.jsonl")):
        for e in iter_jsonl(f):
            out[request_id_of(e)] = spans_of(e)
    return out


def first_failing(cap: list[dict], rep: list[dict]) -> str:
    for i in range(max(len(cap), len(rep))):
        if i >= len(cap) or i >= len(rep):
            return "intermediate_output"      # the regenerated output decided a different number of calls
        if rep[i]["prompt_sha256"] == cap[i]["prompt_sha256"]:
            continue
        ce, re_ = cap[i]["element_sha256"], rep[i]["element_sha256"]
        if not re_:
            return "stored_prompt"
        for k in ELEMENT_ORDER:
            if k in ce and re_.get(k) != ce[k]:
                return k
        return "unattributed"
    return ""


def regen_share(cap: list[dict], rep: list[dict]) -> float:
    tot = got = 0
    for i, c in enumerate(cap):
        r = rep[i] if i < len(rep) else None
        for j, (d, t) in enumerate(zip(c["message_sha256"], c["message_tokens"])):
            tot += t
            if r is not None and j < len(r["message_sha256"]) and r["message_sha256"][j] == d:
                got += t
    return round(got / tot, 6) if tot else 0.0


TOOL_KIND = {"calculator": "calculator", "catalog_lookup": "versioned_lookup", "stock_lookup": "live_lookup",
             "clock": "clock"}


def tool_kind(spans: list[dict]) -> str:
    for s in spans:
        if s["attributes"].get("gen_ai.operation.name") == "execute_tool":
            return TOOL_KIND.get(s["attributes"].get("gen_ai.tool.name"), "other")
    return ""


def or_attribution(cf: dict, rf: dict) -> str:
    """First post-prompt element that differs between capture and replay."""
    if (rf["model_repo"], rf["model_revision"]) != (cf["model_repo"], cf["model_revision"]):
        return "model"
    if rf["gpu_class"] != cf["gpu_class"]:
        return "hardware"
    if rf["engine_layout"] != cf["engine_layout"]:
        return "engine_condition"
    return "unattributed"


def _out(paths: RunPaths, work_dir, name: str) -> Path:
    return (Path(work_dir) / "scores" / name) if work_dir else (paths.scores / name)


def _back(paths: RunPaths, work_dir, names: list[str]) -> None:
    if work_dir:
        for n in names:
            copy_tree(Path(work_dir) / "scores" / n, paths.scores / n)


def _eq(a, b) -> int:
    return int(a is not None and b is not None and normalise_output(a) == normalise_output(b))


ENGINE_FACTS = ("batch_invariant", "batch_invariant_requested", "flags", "ran_as_specified", "prefix_caching_from_log")


def engine_facts(paths: RunPaths, tpaths: RunPaths, arm: str, cap_arm: str) -> list[dict]:
    """A11 (D4, D6): the engine facts the capture and replay sidecars of an arm record (batch-invariant
    mode as set in the engine's environment, engine flags, whether the engine ran as specified)."""
    out = []
    for source, files in (("capture", sorted((tpaths.root / "raw" / cap_arm).glob("*.engine.*.json"))),
                          ("replay", sorted(paths.replay_dir(arm).glob("_*.engine.*.json")))):
        for f in files:
            side = read_json(f)
            eng = side.get("engine") or {}
            out.append(dict({"source": source, "task_id": side.get("task_id"), "engine": eng.get("engine")},
                            **{k: eng.get(k) for k in ENGINE_FACTS}))
    return out


def score_arm(run_dir, arm: str, embedder: str = "fake", truth_run_dir=None, work_dir=None) -> Path:
    """Inputs are read from run_dir (and truth_run_dir); with work_dir the CSV is
    written on local disk and copied to run_dir/scores."""
    paths = RunPaths(run_dir)
    tpaths = RunPaths(truth_run_dir or run_dir)
    cfg = REPLAY_ARMS[arm]
    cap_arm = cfg["capture"]
    reqs = {r["request_id"]: r for r in read_jsonl(tpaths.requests)}
    truth = capture_truth(tpaths, cap_arm)
    tspans = capture_spans(tpaths, cap_arm)
    truth_paths = {rid: set(decision_path(view_from_spans(s))) for rid, s in tspans.items()}
    emb = make_scoring_embedder(embedder)
    paired = {}
    if cfg.get("paired_with"):
        parm, ptier = cfg["paired_with"]
        pdir = tpaths.replay_dir(parm) / ptier
        paired = _by_request(r for f in sorted(pdir.glob("*.jsonl")) for r in iter_jsonl(f))
    out_rows = []
    for tdir in sorted(p for p in paths.replay_dir(arm).iterdir() if p.is_dir()):
        tier = tdir.name
        reps = _by_request(r for f in sorted(tdir.glob("*.jsonl")) for r in iter_jsonl(f))
        recs = load_records(paths, records_arm(arm), tier_source(arm, tier))
        pending = []
        for rid in sorted(reps):
            rep, cap, req = reps[rid], truth[rid], reqs[rid]
            pr_only = "@" in tier
            st = rep[0]["status"]
            complete = all(r["prompt_sha256"] for r in rep)
            if st == "pr_partial" and len(rep) < len(cap):
                pr = ""
            else:
                pr = int(st != "unavailable" and complete and len(rep) == len(cap)
                         and all(r["prompt_sha256"] == c["prompt_sha256"] for r, c in zip(rep, cap)))
            rf, cf = rep[-1], cap[-1]
            gen = rf["output_text"] is not None and not pr_only
            rec = recs.get(rid)
            dp = ""
            if rec is not None:
                have = set(decision_path(view_from_record(rec, None, None, resolve_content=False)))
                dp = round(len(have & truth_paths[rid]) / len(truth_paths[rid]), 6)
            row = {
                "request_id": rid, "arm": arm, "tier": tier, "capture_arm": cap_arm,
                "model_alias": CAPTURE_ARMS[cap_arm]["model"], "stratum": req["stratum"], "sub": req["sub"],
                "tenant": req["tenant"], "user_id": req["user_id"], "in_s1000": int(req["in_s1000"]),
                "status": st, "pr": pr, "pr_record": "" if rf["pr_record"] is None else rf["pr_record"],
                "or_exact": _eq(rf["output_text"], cf["output_text"]) if not pr_only else "",
                "or_delivered": _eq(rf["delivered_text"], cf["delivered_text"]) if not pr_only else "",
                "guardrail_match": int(len(rep) == len(cap) and all(
                    r["guardrail_decision"] == c["guardrail_decision"] for r, c in zip(rep, cap))) if not pr_only else "",
                "cos": "", "edit_sim": round(edit_similarity(rf["output_text"], cf["output_text"]), 6) if gen else "",
                "first_failing_element": "" if pr == 1 else first_failing(cap, rep),
                "or_failure_attribution": or_attribution(cf, rf) if (gen and pr == 1 and not _eq(
                    rf["output_text"], cf["output_text"])) else "",
                "tool_kind": tool_kind(tspans.get(rid, [])), "capped": int(cf["finish_reason"] == "length"),
                "guardrail_decision": cf["guardrail_decision"],
                "model_floated": int((rf["model_repo"], rf["model_revision"]) != (cf["model_repo"], cf["model_revision"]))
                if rf["model_revision"] else int("model" in cfg["float"] or tier.startswith("dep_")),
                "gpu_class_capture": cf["gpu_class"], "gpu_class_replay": rf["gpu_class"],
                "engine_layout_capture": cf["engine_layout"], "engine_layout_replay": rf["engine_layout"],
                "shared_replay_from": (rf["shared_from"] or "").split("/", 1)[0],
                "paired_pr_equal": "" if not paired else int(
                    rid in paired and [r["prompt_sha256"] for r in rep] == [r["prompt_sha256"] for r in paired[rid]]),
                "paired_or_equal": "" if not paired else int(
                    rid in paired and _eq(rf["output_text"], paired[rid][-1]["output_text"])),
                "regen_token_share": regen_share(cap, rep), "decision_path_completeness": dp,
                "n_calls_capture": len(cap), "n_calls_replay": len(rep), "tool_called_capture": int(cf["n_calls"] > 1),
                "finish_reason_capture": cf["finish_reason"], "finish_reason_replay": rf["finish_reason"] or "",
                "shared_from": rf["shared_from"] or "", "capture_task_id": rf["capture_task_id"] or "",
                "replay_task_id": rf["task_id"], "generated_by_task": rf["generated_by_task"] or "",
                "missing": ";".join(rf["missing"]),
            }
            if gen:
                pending.append((len(out_rows), rf["output_text"], cf["output_text"]))
            out_rows.append(row)
        for (k, _, _), c in zip(pending, cosines(emb, [(a, b) for _, a, b in pending])):
            out_rows[k]["cos"] = c
    out = _out(paths, work_dir, f"{arm}.csv")
    _write_csv(out, SCORE_COLUMNS, out_rows)
    write_json(_out(paths, work_dir, f"{arm}.meta.json"), {
        "embedder": emb.name, "truth_run": "self" if truth_run_dir is None else "separate", "labels": SCORE_LABELS,
        "engines": engine_facts(paths, tpaths, arm, cap_arm)})
    _back(paths, work_dir, [f"{arm}.csv", f"{arm}.meta.json"])
    return paths.scores / f"{arm}.csv"


def score_p0(run_dir, arm: str, work_dir=None) -> Path:
    paths = RunPaths(run_dir)
    reqs = {r["request_id"]: r for r in read_jsonl(paths.requests)}
    runs: dict[str, dict[str, dict]] = defaultdict(dict)
    for f in sorted((paths.root / "raw" / arm).glob("*.*.outputs.jsonl")):
        for r in iter_jsonl(f):
            runs[r["request_id"]][r["run"]] = r
    rows = []
    for rid in sorted(runs):
        x = runs[rid]
        e = lambda a, b: _eq(x[a]["output_text"], x[b]["output_text"]) if a in x and b in x else ""
        rows.append({"request_id": rid, "arm": arm, "stratum": reqs[rid]["stratum"],
                     "a1_a2": e("A1", "A2"), "a1_a3": e("A1", "A3"), "a2_a3": e("A2", "A3"),
                     "a1_b1": e("A1", "B1"), "a1_c1": e("A1", "C1"), "b1_c1": e("B1", "C1"),
                     "task_a": x.get("A1", {}).get("task_id", ""), "task_b": x.get("B1", {}).get("task_id", ""),
                     "task_c": x.get("C1", {}).get("task_id", "")})
    _write_csv(_out(paths, work_dir, f"p0_{arm}.csv"), P0_COLUMNS, rows)
    _back(paths, work_dir, [f"p0_{arm}.csv"])
    return paths.scores / f"p0_{arm}.csv"


def order_control(run_dir, arm: str, work_dir=None) -> Path:
    """A12 (D1), the order control of P5b. `arm` is an R-conc replay arm. Its replay ran one request
    at a time in default mode, and so did the capture of the same model's sequential reference
    (common.arms.ORDER_CONTROL), over the same S1000 requests but in another request order and
    with other shard boundaries. One row per request present in both: whether the first model
    call had the same prompt digest, and whether its output was equal after the normalisation of
    OR-exact. Two one-at-a-time default-mode engines given the same prompts should agree; where
    they do not, default-mode output depends on something other than batching. Uses only files
    the run already has: raw/<reference>/<shard>.outputs.jsonl and replay/<arm>/t1/<shard>.jsonl."""
    paths = RunPaths(run_dir)
    ref = ORDER_CONTROL[arm]
    if CAPTURE_ARMS[ref]["model"] != CAPTURE_ARMS[REPLAY_ARMS[arm]["capture"]]["model"]:
        raise ValueError(f"order control of {arm}: {ref} is another model")
    reqs = {r["request_id"]: r for r in read_jsonl(paths.requests)}
    cap = capture_truth(paths, ref)
    tdir = paths.replay_dir(arm) / ORDER_CONTROL_TIER
    rep = _by_request(r for f in sorted(tdir.glob("*.jsonl")) for r in iter_jsonl(f)) if tdir.exists() else {}
    rows = []
    for rid in sorted(set(cap) & set(rep)):
        c, r = cap[rid][0], rep[rid][0]
        if c["call_index"] != 0 or r["call_index"] != 0:
            continue
        same_prompt = bool(c["prompt_sha256"]) and c["prompt_sha256"] == r["prompt_sha256"]
        rows.append({"request_id": rid, "arm": arm, "tier": ORDER_CONTROL_TIER, "reference_arm": ref,
                     "stratum": reqs[rid]["stratum"], "prompt_equal": int(same_prompt),
                     "output_equal": _eq(r["output_text"], c["output_text"]) if r["output_text"] is not None else "",
                     "capture_task_id": c.get("task_id", ""), "replay_task_id": r.get("task_id", "")})
    name = f"order_control_{arm}.csv"
    _write_csv(_out(paths, work_dir, name), ORDER_CONTROL_COLUMNS, rows)
    _back(paths, work_dir, [name])
    return paths.scores / name


def _classify(obj) -> tuple[int, int]:
    """(free-text bytes, identifier-and-number bytes) over JSON leaves. A string leaf that
    contains whitespace is free text; every other leaf (ids, digests, versions, numbers,
    booleans) is an identifier or number. Bytes are canonical JSON bytes of the leaf."""
    if isinstance(obj, dict):
        parts = [_classify(v) for v in obj.values()]
    elif isinstance(obj, list):
        parts = [_classify(v) for v in obj]
    else:
        n = len(canonical_json(obj).encode("utf-8"))
        return (n, 0) if isinstance(obj, str) and any(c.isspace() for c in obj) else (0, n)
    return sum(p[0] for p in parts), sum(p[1] for p in parts)


def go_sizes(paths: RunPaths, arm: str) -> dict[tuple[str, str], int]:
    """(tier, request id) -> OTLP-protobuf bytes from the Go parity stage, for records whose Go
    line is byte-identical to the reference record (processor/go_parity.py)."""
    out = {}
    for f in sorted((paths.root / "records" / arm).glob("_*.go_sizes.jsonl")):
        for r in iter_jsonl(f):
            if r["match"]:
                out[(r["tier"], r["request_id"])] = r["otlp_proto_bytes"]
    return out


def bytes_table(run_dir, arm: str, work_dir=None) -> Path:
    from processor.go_parity import summarise as go_summary
    paths = RunPaths(run_dir)
    reqs = {r["request_id"]: r for r in read_jsonl(paths.requests)}
    rows = []
    base = paths.root / "records" / arm
    otlp = go_sizes(paths, arm)
    for tdir in sorted(p for p in base.iterdir() if p.is_dir()):
        for f in sorted(tdir.glob("*.jsonl")):
            with f.open("rb") as fh:
                for raw in fh:
                    rec = json.loads(raw)
                    rid = rec["resource"]["lineage.request.id"] if "resource" in rec and "lineage.request.id" in rec["resource"] else rec.get("correlation_id")
                    tenant = reqs[rid]["tenant"]
                    rft, rid_n = _classify(rec)
                    plain = blob = cft = cin = 0
                    distinct = {ref["id"]: ref for ref in rec.get("content", [])}.values()
                    for ref in distinct:
                        p = crypto.blob_path(paths.content, tenant, ref["id"])
                        if p.exists():
                            blob += p.stat().st_size
                            plain += p.stat().st_size - 28    # 12-byte nonce + 16-byte GCM tag
                            pt, status = crypto.get(paths.content, paths.keys, tenant, ref["id"])
                            if pt is not None:
                                a, b = _classify(json.loads(pt))
                                cft, cin = cft + a, cin + b
                    rows.append({"request_id": rid, "arm": arm, "tier": tdir.name, "stratum": reqs[rid]["stratum"],
                                 "tenant": tenant, "record_bytes": len(raw) - 1,
                                 "otlp_proto_bytes": otlp.get((tdir.name, rid), ""),
                                 "record_free_text_bytes": rft, "record_ident_num_bytes": rid_n,
                                 "content_refs": len(rec.get("content", [])), "content_plain_bytes": plain,
                                 "content_blob_bytes": blob, "content_free_text_bytes": cft,
                                 "content_ident_num_bytes": cin})
    _write_csv(_out(paths, work_dir, f"bytes_{arm}.csv"), BYTES_COLUMNS, rows)
    write_json(_out(paths, work_dir, "stores_bytes.json"), store_sizes(paths))
    write_json(_out(paths, work_dir, f"go_parity_{arm}.json"), go_summary(paths.root, arm))
    _back(paths, work_dir, [f"bytes_{arm}.csv", "stores_bytes.json", f"go_parity_{arm}.json"])
    return paths.scores / f"bytes_{arm}.csv"


def store_sizes(paths: RunPaths) -> dict:
    """P2: storage for retaining the referenced artifacts (templates, corpus versions, tool tables, rulesets)."""
    out = {}
    for sub in sorted(p for p in paths.stores.rglob("*") if p.is_dir() and p.parent != paths.stores.parent):
        rel = sub.relative_to(paths.stores).as_posix()
        if rel.count("/") <= 1:
            out[rel] = sum(f.stat().st_size for f in sub.rglob("*") if f.is_file())
    return out


def _write_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["scores", "p0", "bytes", "order_control"])
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--embedder", default="fake")
    ap.add_argument("--truth-run-dir")
    ap.add_argument("--work-dir")
    a = ap.parse_args(argv)
    if a.cmd == "scores":
        out = score_arm(a.run_dir, a.arm, a.embedder, a.truth_run_dir, work_dir=a.work_dir)
    elif a.cmd == "p0":
        out = score_p0(a.run_dir, a.arm, work_dir=a.work_dir)
    elif a.cmd == "order_control":
        out = order_control(a.run_dir, a.arm, work_dir=a.work_dir)
    else:
        out = bytes_table(a.run_dir, a.arm, work_dir=a.work_dir)
    print(f"[score] wrote {out}")


if __name__ == "__main__":
    main()
