"""Stage 2: replay. Rebuild every model-call prompt from tier records plus the pinned
artifact stores, generate in a container that did not capture, and write one row
per model call. Never reads raw/.

    python3 -m replay.replay --run-dir R --arm main --shard 000 [--engine mock|http://...]
        [--share-from main,f_model] [--generate engine|share_only] [--tiers t0u,t1]

Arms and tiers: common/arms.py. Floating arms resolve aliases at replay time
(template "prod", corpus "current", model alias). A prompt that is bit-identical,
for the same model, decoding, engine layout and GPU class, to one already
generated in this invocation or in a --share-from arm is not generated again: the
earlier output is reused and the share is logged with both arm ids (A4 (1)).
--generate share_only never calls the engine (CPU passes such as P3).
Resumable per request, like every stage.
"""
from __future__ import annotations

import argparse
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from common.arms import CAPTURE_ARMS, REPLAY_ARMS, SHARE_FROM, default_mode
from common.constants import LAYOUTS
from common.ckpt import ShardWriter
from common.paths import RunPaths
from common.util import (canonical_json, iter_jsonl, prompt_sha256, read_json, sha256_hex,
                         task_id as get_task_id, utc_date, wall_time)
from gateway import guardrail
from gateway.engine_client import make_engine
from processor.reference import user_turn_text
from replay.view import View, view_from_record
from shim import assemble as A
from shim.capture import TOOL_DELAY_MS
from shim.stores import Stores
from shim.tools import ToolEnv, execute

# Replay clock: capture base + 30 days 7 h 13 min 29 s (amendment A12 D2).
# With an offset of exactly 30 days the clock tool gives the same hour, minute and second at
# replay as at capture, and an answer that states only a time of day reproduces by accident. With
# this offset the date, the hour, the minute and the second all differ. Only the clock tool reads
# this clock; the catalog lookup (recorded table version) and the live stock lookup do not.
REPLAY_EPOCH_OFFSET_MS = (30 * 24 * 3600 + 7 * 3600 + 13 * 60 + 29) * 1000


class Unavailable(Exception):
    pass


def records_arm(arm: str) -> str:
    return REPLAY_ARMS[arm].get("records", REPLAY_ARMS[arm]["capture"])


def tier_source(arm: str, tier: str) -> str:
    """Directory under records/<arm>/ that a replay tier reads (pr-only levels read t0u)."""
    return tier.split("@", 1)[0]


def load_records(paths: RunPaths, arm: str, tier: str) -> dict[str, dict]:
    out = {}
    d = paths.records_dir(arm, tier)
    for f in sorted(d.glob("*.jsonl")) if d.exists() else []:
        for rec in iter_jsonl(f):
            out[rec["resource"]["lineage.request.id"]] = rec
    return out


def share_key(model: dict, decoding: dict, layout: str, gpu: str, psha: str) -> str:
    return canonical_json([f"{model['repo']}@{model['revision']}", model.get("kwargs", {}),
                           decoding["temperature"], decoding["top_p"], decoding["max_tokens"],
                           decoding["seed"], layout, gpu, psha])


class Replayer:
    def __init__(self, run_dir, arm: str, engine_spec: str = "mock", task: str | None = None,
                 share_from: list[str] | None = None, generate: str = "engine", epoch_ms: int | None = None,
                 window: int = 1, engine=None):
        self.paths = RunPaths(run_dir)
        self.window = max(1, window)
        self._lock = threading.Lock()
        self.arm = arm
        self.cfg = REPLAY_ARMS[arm]
        self.stores = Stores(self.paths.stores)
        self.task = get_task_id(task)
        # `engine`: an object with chat() and describe() used instead of make_engine(engine_spec)
        self.engine = (engine if engine is not None else make_engine(engine_spec)) if generate == "engine" else None
        self.mode = generate
        self.layout = self.cfg["layout"]
        self.gpu = os.environ.get("LINEAGE_GPU_CLASS", self.cfg["gpu"])
        self.model_alias = CAPTURE_ARMS[self.cfg["capture"]]["model"]
        base = read_json(self.paths.workload_manifest)["base_timestamp_ms"]
        self.base_ms = base
        self.epoch_ms = epoch_ms if epoch_ms is not None else base + REPLAY_EPOCH_OFFSET_MS
        self.cache: dict[str, dict[int, dict]] = {}
        self.share_from = list(share_from if share_from is not None else SHARE_FROM.get(arm, []))
        self._load_shares()

    # ------------------------------------------------------------ sharing
    def _load_shares(self) -> None:
        for src in self.share_from:
            d = self.paths.replay_dir(src)
            for f in sorted(d.glob("*/*.jsonl")) if d.exists() else []:
                self.warm(f)

    # Share cache. Each entry carries `pos`, the shard position of the request that generated
    # it (-1 for --share-from arms). A request at position p may reuse an entry only if it
    # came from a share-from arm, from p itself (an earlier tier), or from a window before p's
    # window. Requests of one window run concurrently, so this rule makes every share, and
    # therefore every output file, independent of thread timing and of where a resume starts.
    def _put(self, key: str, entry: dict) -> None:
        with self._lock:
            self.cache.setdefault(key, {}).setdefault(entry["pos"], entry)

    def _get(self, key: str, pos: int) -> dict | None:
        """Allowed entries: share-from arms (pos -1), this request (pos == p), and windows before
        p's window. All of them existed before p's window started or were written by p's own
        thread, so the choice below never depends on timing. Priority: -1, then lowest pos."""
        lo = (pos // self.window) * self.window
        with self._lock:
            entries = self.cache.get(key, {})
            allowed = [q for q in entries if q == -1 or q == pos or q < lo]
            return entries[min(allowed)] if allowed else None

    def warm(self, path: Path, positions: dict[str, int] | None = None) -> None:
        """Add generated outputs from an existing replay file to the share cache. Also used on
        resume, with this shard's own committed rows, so that a resumed run shares exactly
        what an uninterrupted run would have shared."""
        if not Path(path).exists():
            return
        for row in iter_jsonl(path):
            if row.get("output_text") is not None and row.get("share_key"):
                self._put(row["share_key"], {
                    "text": row["output_text"], "finish_reason": row["finish_reason"],
                    "generated_by_task": row["generated_by_task"],
                    "origin": row.get("shared_from") or f"{row['arm']}/{row['tier']}",
                    "pos": -1 if positions is None else positions[row["request_id"]]})

    def generate(self, model: dict, decoding: dict, messages: list[dict], origin: str, shares: list,
                 allow_engine: bool = True, pos: int = 0) -> dict:
        psha = prompt_sha256(messages)
        key = share_key(model, decoding, self.layout, self.gpu, psha)
        hit = self._get(key, pos)
        t0 = wall_time()
        if hit is not None:
            shares.append({"prompt_sha256": psha, "from": hit["origin"], "to": origin})
            hit = {k: v for k, v in hit.items() if k != "pos"}
            return dict(hit, prompt_sha256=psha, share_key=key, shared_from=hit["origin"], t_start=t0, t_end=t0)
        if self.mode != "engine" or not allow_engine:
            return {"text": None, "finish_reason": None, "prompt_sha256": psha, "share_key": key,
                    "shared_from": None, "generated_by_task": None, "t_start": t0, "t_end": t0}
        r = self.engine.chat(f"{model['repo']}@{model['revision']}", messages, decoding["temperature"],
                             decoding["top_p"], decoding["seed"], decoding["max_tokens"], **model.get("kwargs", {}))
        entry = {"text": r["text"], "finish_reason": r["finish_reason"], "generated_by_task": self.task,
                 "origin": origin, "pos": pos}
        self._put(key, entry)
        entry = {k: v for k, v in entry.items() if k != "pos"}
        return dict(entry, prompt_sha256=psha, share_key=key, shared_from=None, t_start=t0, t_end=wall_time())

    # ------------------------------------------------------------ resolution of handles
    def model_for(self, tier: str, v: View) -> dict | None:
        if "model" in self.cfg["float"] or tier.startswith("dep_"):
            return self.stores.model_by_alias(self.model_alias)
        if v.model_repo and v.model_revision:
            return self.stores.model_by_revision(v.model_repo, v.model_revision)
        return None

    def template_text(self, v: View) -> str:
        if v.template is None:
            raise Unavailable("template")
        name, ver = v.template
        if "template" in self.cfg["float"]:
            ver = self.stores.template_alias(name, "prod")
        return self.stores.template(name, ver)

    def passages(self, tier: str, v: View) -> list[str | None]:
        if v.retrieval is None:
            return []
        if ("passages", 0) in v.content:
            return v.content[("passages", 0)]
        if "@" in tier:
            version = "v1-" + tier.split("@", 1)[1]
        elif "corpus" in self.cfg["float"]:
            version = self.stores.corpus_alias("current")
        else:
            version = v.retrieval["version"]
        return self.stores.passages(version, v.retrieval["doc_ids"])

    def tool_env(self, v: View) -> ToolEnv:
        tv = next((t["table_version"] for t in v.tools if t.get("table_version")), None)
        offset = (v.ts_ms or self.base_ms) - self.base_ms
        return ToolEnv(self.stores.catalog, tv or self.stores.catalog_alias("current"), self.stores.stock_live,
                       lambda: self.epoch_ms + offset + TOOL_DELAY_MS)

    # ------------------------------------------------------------ one request, one tier
    def replay_one(self, v: View, tier: str, pos: int = 0) -> tuple[list[dict], list[dict]]:
        origin = f"{self.arm}/{tier}"
        shares: list[dict] = []
        model = self.model_for(tier, v)
        dec = v.decoding
        ruleset = self.stores.guardrail(v.guardrail_version or self.stores.guardrail_current())
        stored = all(("input_messages", i) in v.content for i in range(v.n_calls)) and v.n_calls > 0
        calls: list[dict] = []   # each: messages (with None for unknown), ev, gen or None
        status, missing = "ok", sorted(f"{e}:{i}:{s}" for (e, i), s in v.missing.items())
        pr_only = "@" in tier
        try:
            if stored:
                for i in range(v.n_calls):
                    msgs = A.from_genai_messages(v.content[("input_messages", i)])
                    calls.append({"messages": msgs, "ev": {}})
            else:
                tpl = self.template_text(v)
                variables = v.content.get(("prompt_vars", 0)) or ({"date": utc_date(v.ts_ms)} if v.ts_ms else None)
                if variables is None:
                    raise Unavailable("date")
                block = A.passages_block(self.passages(tier, v))
                system = A.system_message(tpl, variables, block)
                # a held user turn is its text, or (several or non-text parts) its parts,
                # whose text parts make the prompt text as shim.assemble.from_genai_messages does
                user = user_turn_text(v.content.get(("user_turn", 0)))
                ev0 = A.element_values(tpl, variables, block, user)
                if user is None:
                    calls.append({"messages": [{"role": "system", "content": system}, None], "ev": ev0})
                    for _ in range(1, v.n_calls):
                        calls.append({"messages": [{"role": "system", "content": system}, None, None, None],
                                      "ev": A.element_values(tpl, variables, block, None, None, None)})
                    raise Unavailable("user_turn")
                calls.append({"messages": A.call0_messages(system, user), "ev": ev0})
            if model is None or dec is None:
                raise Unavailable("model" if model is None else "decoding")
            # generate call by call; in assembly mode, call 1 depends on call 0's output
            i = 0
            while i < len(calls):
                c = calls[i]
                c["gen"] = self.generate(model, dec, c["messages"], origin, shares, allow_engine=not pr_only, pos=pos)
                if c["gen"]["text"] is None:
                    status = "not_generated"
                    break
                dec_, delivered, _ = guardrail.apply(ruleset, c["gen"]["text"])
                c["decision"], c["delivered"] = dec_, delivered
                if not stored and i == 0 and A.offers_tools(tpl):
                    call = A.parse_call(delivered)
                    if call:
                        name, args = call
                        if ("tool_result", 0) in v.content:
                            result = v.content[("tool_result", 0)]
                        else:
                            result, _ = execute(name, args, self.tool_env(v))
                        msgs1 = A.call1_messages(c["messages"], delivered, name, result)
                        calls.append({"messages": msgs1, "ev": A.element_values(
                            tpl, variables, block, user, delivered, A.tool_message(name, result))})
                i += 1
        except Unavailable as exc:
            status = "unavailable"
            missing = missing + [f"{exc.args[0]}:unavailable"]
        if pr_only and status == "not_generated":
            status = "pr_partial"
        rows = []
        n = len(calls)
        rebuilt = [None if any(m is None for m in c["messages"]) else prompt_sha256(c["messages"]) for c in calls]
        pr_record = None   # PR against the digests the record itself carries; None when unknowable
        if v.prompt_sha256 is not None:
            if status == "unavailable":
                pr_record = 0
            elif status == "ok" or len(rebuilt) == len(v.prompt_sha256):
                pr_record = int(rebuilt == v.prompt_sha256)
        for i, c in enumerate(calls or [{"messages": [], "ev": {}}]):
            g = c.get("gen") or {}
            mdig, mtok = A.message_digests(c["messages"])
            rows.append({
                "request_id": v.request_id, "arm": self.arm, "tier": tier, "call_index": i, "n_calls": n,
                "status": status, "missing": missing, "pr_record": pr_record,
                "prompt_sha256": rebuilt[i] if i < len(rebuilt) else None,
                "output_text": g.get("text"), "output_sha256": sha256_hex(g["text"]) if g.get("text") is not None else None,
                "delivered_text": c.get("delivered"), "guardrail_decision": c.get("decision"),
                "finish_reason": g.get("finish_reason"),
                "model_repo": model["repo"] if model else None, "model_revision": model["revision"] if model else None,
                "decoding": {k: dec[k] for k in ("temperature", "top_p", "max_tokens")} if dec else None,
                "seed": dec["seed"] if dec else None,
                "task_id": self.task, "capture_task_id": v.capture_task_id,
                "generated_by_task": g.get("generated_by_task"), "shared_from": g.get("shared_from"),
                "share_key": g.get("share_key"),
                "gpu_class": self.gpu, "engine_layout": self.layout,
                "t_start": g.get("t_start"), "t_end": g.get("t_end"),
                "element_sha256": A.element_digests(c["ev"]), "message_sha256": mdig, "message_tokens": mtok,
                "tool_called": n > 1,
            })
        return rows, [dict(s, request_id=v.request_id) for s in shares]


def tiers_of(arm: str) -> list[str]:
    cfg = REPLAY_ARMS[arm]
    return list(cfg["tiers"]) + [f"t0u@{lvl}" for lvl in cfg.get("pr_only_corpus_levels", [])]


def replay_shard(run_dir, arm: str, shard: str, engine_spec: str = "mock", task: str | None = None,
                 share_from: list[str] | None = None, generate: str = "engine", tiers: list[str] | None = None,
                 limit: int | None = None, concurrency: int | None = None, smoke_k: int | None = None,
                 engine=None) -> int:
    """Replay one shard. Requests run `concurrency` at a time (default: the layout's requests
    in flight) in fixed windows of shard positions; see Replayer._get for why. `engine` (an
    object with chat() and describe()) overrides engine_spec; with generate share_only no engine
    is used at all."""
    cfg = REPLAY_ARMS[arm]
    window = concurrency or (LAYOUTS[cfg["layout"]]["in_flight"] if generate == "engine" else 1)
    if default_mode(cfg["layout"]) and generate == "engine":
        # A11 (D3): a default-mode arm has its own replay, one request at a time, in capture order
        # (the shard's request order, as captured), and never shares another arm's replay
        if window != 1:
            raise ValueError(f"A11 D3: default-mode arm {arm} replays one request at a time, not {window}")
        if share_from:
            raise ValueError(f"A11 D3: default-mode arm {arm} may not share replays from {share_from}")
    rp = Replayer(run_dir, arm, engine_spec, task, share_from, generate, window=window, engine=engine)
    paths = rp.paths
    from workload.build import load_plan
    from common.util import write_json
    ids = load_plan(paths, rp.cfg["subset"], rp.model_alias, smoke_k=smoke_k)[shard]
    if rp.cfg.get("survivors_of"):
        # P3 generation path: only the requests that survived this copy's erasure.
        er = read_json(paths.root / "erasure.json")
        if er["condition"] != rp.cfg["survivors_of"]:
            raise RuntimeError(f"{arm} needs a {rp.cfg['survivors_of']} erasure, run dir has {er['condition']}")
        gone = set(er["request_ids"])
        ids = [r for r in ids if r not in gone]
    pos_of = {rid: k for k, rid in enumerate(ids)}
    tiers = tiers or tiers_of(arm)
    rarm = records_arm(arm)
    recs = {t: load_records(paths, rarm, tier_source(arm, t)) for t in tiers}
    files = {t: paths.replay(arm, t, shard) for t in tiers}
    files["_shares"] = paths.replay_shares(arm, shard)
    w = ShardWriter(files, paths.replay_done(arm, shard))
    def sidecar():
        write_json(paths.replay_dir(arm) / f"_{shard}.engine.{rp.task}.json", {
            "arm": arm, "shard": shard, "task_id": rp.task, "engine": rp.engine.describe() if rp.engine else None,
            "generate": rp.mode, "layout": rp.layout, "gpu_class": rp.gpu, "share_from": rp.share_from,
            "epoch_ms": rp.epoch_ms, "tiers": tiers, "window": window})
    sidecar()
    for t in tiers:            # resume: re-learn what this shard already generated, at its positions
        rp.warm(files[t], pos_of)

    def one(rid: str) -> dict[str, list[dict]]:
        blocks, shares = {}, []
        for t in tiers:
            rec = recs[t].get(rid)
            if rec is None:
                raise RuntimeError(f"no {tier_source(arm, t)} record for {rid} in records/{rarm}")
            v = view_from_record(rec, paths.content, paths.keys)
            if v.capture_task_id is not None and v.capture_task_id == rp.task:
                raise RuntimeError(f"replay task id equals capture task id for {rid}; refusing")
            rows, sh = rp.replay_one(v, t, pos_of[rid])
            blocks[t] = rows
            shares += [dict(s, tier=t) for s in sh]
        blocks["_shares"] = shares
        return blocks

    n = 0
    with w, ThreadPoolExecutor(max_workers=window) as ex:
        for start in range(0, len(ids), window):
            todo = [r for r in ids[start:start + window] if r not in w.completed]
            if limit is not None:
                todo = todo[: max(0, limit - n)]
            for rid, blocks in zip(todo, ex.map(one, todo)):   # barrier: the window finishes first
                w.write(rid, blocks)
                n += 1
            if limit is not None and n >= limit:
                break
    sidecar()        # again at the end: an engine started during the shard (lazy, P4) is now described
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--arm", required=True, choices=sorted(REPLAY_ARMS))
    ap.add_argument("--shard", required=True)
    ap.add_argument("--engine", default="mock")
    ap.add_argument("--task-id")
    ap.add_argument("--share-from", help="comma-separated earlier arms; default from common/arms.py")
    ap.add_argument("--generate", choices=["engine", "share_only"], default="engine")
    ap.add_argument("--tiers")
    ap.add_argument("--concurrency", type=int, help="requests in flight; default from the arm's layout")
    ap.add_argument("--smoke-k", type=int, help="replay only the stratified k-request smoke subset")
    a = ap.parse_args(argv)
    share = a.share_from.split(",") if a.share_from else None
    n = replay_shard(a.run_dir, a.arm, a.shard, a.engine, a.task_id, share, a.generate,
                     a.tiers.split(",") if a.tiers else None, concurrency=a.concurrency, smoke_k=a.smoke_k)
    print(f"[replay] {a.arm}/{a.shard}: {n} new")


if __name__ == "__main__":
    main()
