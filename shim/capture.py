"""Stage 1: capture. Shim (deployer side) plus gateway (provider side) against an engine.

    python3 -m shim.capture --run-dir R --arm main --shard 000 [--engine mock|http://...] [--concurrency N]
    python3 -m shim.capture --run-dir R --arm p0_det --shard 000 --group A     (P0: A runs A1-A3; B; C)

Writes raw/<arm>/<shard>.spans.jsonl (one OTLP JSON export request per request,
full content) and raw/<arm>/<shard>.outputs.jsonl (one row per model call).
Resumable: completed request ids are skipped; final files are byte-identical to an
uninterrupted run. The container id comes from LINEAGE_TASK_ID (or --task-id).
GPU class and driver come from LINEAGE_GPU_CLASS / LINEAGE_GPU_DRIVER.
"""
from __future__ import annotations

import argparse
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from common.arms import CAPTURE_ARMS
from common.ckpt import ShardWriter
from common.constants import LAYOUTS
from common.paths import RunPaths
from common.util import read_jsonl, task_id as get_task_id, utc_date, write_json
from gateway.engine_client import make_engine
from gateway.gateway import Gateway
from gateway.otlp import export_request, request_id_of
from shim import assemble as A
from shim.retrieval import make_embedder
from shim.stores import Stores
from shim.tools import ToolEnv, execute
from workload.build import load_plan, load_requests
from workload.synth import POLICY_VERSIONS

TOOL_DELAY_MS = 1000  # logical time between call 0 and the tool execution


class Capture:
    def __init__(self, run_dir, arm: str, engine_spec: str = "mock", task: str | None = None, engine=None):
        """`engine`: an object with chat() and describe() (gateway/engine_client.py's interface) to use
        instead of building one from engine_spec; the Modal driver passes its router this way."""
        self.paths = RunPaths(run_dir)
        self.arm = arm
        self.cfg = CAPTURE_ARMS[arm]
        self.stores = Stores(self.paths.stores)
        self.requests = load_requests(self.paths)
        self.task = get_task_id(task)
        self.engine = engine if engine is not None else make_engine(engine_spec)
        self.model = self.stores.model_by_alias(self.cfg["model"])
        self.gpu = os.environ.get("LINEAGE_GPU_CLASS", self.cfg["gpu"])
        self.driver = os.environ.get("LINEAGE_GPU_DRIVER", "mock")
        self.ruleset = self.stores.guardrail(self.stores.guardrail_current())
        self.gw = Gateway(self.engine, self.model, self.cfg["decoding"], self.cfg["layout"], self.gpu,
                          self.driver, self.ruleset, self.task)
        self._embedder = None
        self._embedder_lock = threading.Lock()

    @property
    def embedder(self):
        # Built once, under a lock. Without it the 16 capture threads race here and each builds
        # its own model, and one such concurrent load can hang.
        if self._embedder is None:
            with self._embedder_lock:
                if self._embedder is None:
                    m = self.stores.corpus_manifest()
                    self._embedder = make_embedder(m["embedder"], m["embedder_revision"])
        return self._embedder

    def warm(self, ids) -> None:
        """Load the retrieval embedder before the thread pool starts, if any request needs it."""
        if any(self.requests[r]["stratum"] == "retrieval" for r in ids):
            self.embedder

    # ------------------------------------------------------------ assembly of call 0
    def call0(self, req: dict):
        """Returns (messages, elements, retrieval span or None, template version)."""
        tid = req["template_id"]
        ver = self.stores.template_alias(tid, "prod")
        if ver != req["template_version"]:
            raise RuntimeError(f"template alias resolves to {ver}, request pins {req['template_version']}")
        template = self.stores.template(tid, ver)
        variables = {"date": utc_date(req["timestamp_ms"])}
        rspan, texts = None, []
        if req["stratum"] == "retrieval":
            cver = self.stores.corpus_alias("current")
            q = self.embedder.embed([req["user_turn"]], is_query=True)[0]
            hits = self.stores.corpus_index(cver).search(q, 3)
            texts = self.stores.passages(cver, [h[0] for h in hits])
            rspan = {"name": "retrieval", "ts_ms": req["timestamp_ms"], "attributes": {
                "gen_ai.operation.name": "retrieval",
                "gen_ai.data_source.id": self.stores.corpus_manifest()["corpus_id"],
                "gen_ai.retrieval.top_k": 3,
                "gen_ai.retrieval.query.text": req["user_turn"],
                "gen_ai.retrieval.documents": [{"id": i, "score": s, "content": t} for (i, s), t in zip(hits, texts)],
                "lineage.corpus.version": cver,
                "lineage.evidence.origin": ["retrieval"],
                # The shim queries with the user's turn verbatim; tiers that hold the user's
                # turn store it once and drop this duplicate (by value comparison).
            }}
        block = A.passages_block(texts)
        msgs = A.call0_messages(A.system_message(template, variables, block), req["user_turn"])
        ev = A.element_values(template, variables, block, req["user_turn"])
        return msgs, ev, rspan, ver, variables

    def _common(self, req: dict) -> dict:
        return {"lineage.request.id": req["request_id"], "lineage.tenant.id": req["tenant"],
                "lineage.user.id": req["user_id"], "lineage.tenant.policy_version": POLICY_VERSIONS[req["tenant"]],
                "lineage.capture.task_id": self.task}

    def _row(self, req, call_index, r, ev, msgs) -> dict:
        mdig, mtok = A.message_digests(msgs)
        return {"request_id": req["request_id"], "arm": self.arm, "call_index": call_index,
                "prompt_sha256": r["prompt_sha256"], "output_sha256": r["output_sha256"],
                "output_text": r["text"], "delivered_text": r["delivered_text"],
                "guardrail_decision": r["guardrail_decision"], "finish_reason": r["finish_reason"],
                "model_repo": self.model["repo"], "model_revision": self.model["revision"],
                "decoding": {"temperature": self.cfg["decoding"]["temperature"],
                             "top_p": self.cfg["decoding"]["top_p"], "max_tokens": self.gw.max_tokens},
                "seed": req["seed"], "task_id": self.task, "gpu_class": self.gpu,
                "engine_layout": self.cfg["layout"], "t_start": r["t_start"], "t_end": r["t_end"],
                "element_sha256": A.element_digests(ev), "message_sha256": mdig, "message_tokens": mtok}

    # ------------------------------------------------------------ one request
    def capture_one(self, rid: str) -> dict[str, list[dict]]:
        req = self.requests[rid]
        ts = req["timestamp_ms"]
        common = self._common(req)
        msgs0, ev0, rspan, ver, variables = self.call0(req)
        spans = []
        if rspan:
            rspan["attributes"].update(common)
            spans.append(rspan)
        chat_meta = dict(common, **{"gen_ai.prompt.name": req["template_id"], "gen_ai.prompt.version": ver},
                         **{f"gen_ai.prompt.variable.{k}": v for k, v in variables.items()})
        r0, s0 = self.gw.call(msgs0, chat_meta, ["template", "end_user"], req["seed"], ts)
        spans.append(s0)
        rows = [self._row(req, 0, r0, ev0, msgs0)]
        call = A.parse_call(r0["delivered_text"]) if A.offers_tools(ev0["template"]) else None
        if call:
            name, args = call
            env = ToolEnv(self.stores.catalog, self.stores.catalog_alias("current"), self.stores.stock_live,
                          lambda: ts + TOOL_DELAY_MS)
            result, tmeta = execute(name, args, env)
            spans.append({"name": f"execute_tool {name}", "ts_ms": ts + TOOL_DELAY_MS, "attributes": dict(
                common, **tmeta, **{"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name,
                                    "gen_ai.tool.type": "function", "gen_ai.tool.call.arguments": args,
                                    "gen_ai.tool.call.result": result, "lineage.evidence.origin": ["tool"]})})
            msgs1 = A.call1_messages(msgs0, r0["delivered_text"], name, result)
            r1, s1 = self.gw.call(msgs1, chat_meta, ["template", "end_user", "model", "tool"], req["seed"],
                                  ts + TOOL_DELAY_MS)
            spans.append(s1)
            ev1 = A.element_values(ev0["template"], variables, ev0["passages"], req["user_turn"],
                                   r0["delivered_text"], A.tool_message(name, result))
            rows.append(self._row(req, 1, r1, ev1, msgs1))
        for row in rows:
            row["n_calls"] = len(rows)
            row["tool_called"] = bool(call)
        return {"spans": [export_request(spans, rid, self.arm, "lineage-capture")], "outputs": rows}

    # ------------------------------------------------------------ P0 (engine consistency, call 0 only)
    def describe(self, shard: str, in_flight: int | None = None) -> dict:
        """Engine and placement facts for this container, kept on the volume (DESIGN invariant 10).
        `in_flight` is the number of requests this capture kept in flight; the analysis reads it."""
        return {"arm": self.arm, "shard": shard, "task_id": self.task, "engine": self.engine.describe(),
                "model": self.model, "layout": self.cfg["layout"], "gpu_class": self.gpu, "driver": self.driver,
                "decoding": self.cfg["decoding"], "guardrail": self.ruleset["version"], "in_flight": in_flight}

    def p0_one(self, rid: str, run: str) -> dict:
        req = self.requests[rid]
        msgs0, _, _, _, _ = self.call0(req)
        r = self.gw.generate(msgs0, req["seed"])
        return {"request_id": rid, "run": run, "arm": self.arm, "prompt_sha256": r["prompt_sha256"],
                "output_sha256": r["output_sha256"], "output_text": r["text"], "finish_reason": r["finish_reason"],
                "model_revision": self.model["revision"], "task_id": self.task, "gpu_class": self.gpu,
                "engine_layout": self.cfg["layout"], "t_start": r["t_start"], "t_end": r["t_end"]}


def _concurrency(cfg: dict, override: int | None) -> int:
    return override or LAYOUTS[cfg["layout"]]["in_flight"]


def capture_shard(run_dir, arm: str, shard: str, engine_spec: str = "mock", task: str | None = None,
                  concurrency: int | None = None, limit: int | None = None, smoke_k: int | None = None,
                  engine=None) -> int:
    """Capture one shard. `limit` stops after that many new requests (used to test resume).
    `engine` (an object with chat() and describe()) overrides engine_spec."""
    cap = Capture(run_dir, arm, engine_spec, task, engine=engine)
    if cap.cfg.get("p0"):
        raise ValueError("use capture_p0 for P0 arms")
    ids = load_plan(cap.paths, cap.cfg["subset"], cap.cfg["model"], smoke_k=smoke_k)[shard]
    w = ShardWriter({"spans": cap.paths.raw(arm, shard, "spans"), "outputs": cap.paths.raw(arm, shard, "outputs")},
                    cap.paths.raw_done(arm, shard), key_fns={"spans": request_id_of})
    todo = [r for r in ids if r not in w.completed][: limit if limit is not None else None]
    cap.warm(todo)
    in_flight = _concurrency(cap.cfg, concurrency)
    write_json(cap.paths.root / "raw" / arm / f"{shard}.engine.{cap.task}.json", cap.describe(shard, in_flight))
    with w, ThreadPoolExecutor(max_workers=in_flight) as ex:
        for rid, blocks in zip(todo, ex.map(cap.capture_one, todo)):
            w.write(rid, blocks)
    write_json(cap.paths.root / "raw" / arm / f"{shard}.engine.{cap.task}.json", cap.describe(shard, in_flight))
    return len(todo)


def capture_p0(run_dir, arm: str, shard: str, group: str, engine_spec: str = "mock", task: str | None = None,
               concurrency: int | None = None, smoke_k: int | None = None, engine=None) -> int:
    """P0: group A runs A1, A2, A3 in this one container; groups B and C run once each.
    `engine` (an object with chat() and describe()) overrides engine_spec."""
    cap = Capture(run_dir, arm, engine_spec, task, engine=engine)
    runs = {"A": ["A1", "A2", "A3"], "B": ["B1"], "C": ["C1"]}[group]
    ids = load_plan(cap.paths, cap.cfg["subset"], cap.cfg["model"], smoke_k=smoke_k)[shard]
    key = lambda row: f"{row['run']}/{row['request_id']}"
    out_path, done_path = cap.paths.raw(arm, f"{shard}.{group}", "outputs"), cap.paths.raw_done(arm, shard, group)
    if group == "A" and done_path.exists():
        # DESIGN invariant 9: A1-A3 must share one container. A resume in another container
        # re-queues the whole group; the discarded attempt is logged.
        done = set(done_path.read_text().split())
        prior = [r for r in read_jsonl(out_path) if key(r) in done]
        if any(r["task_id"] != cap.task for r in prior):
            log = cap.paths.root / "raw" / arm / f"{shard}.A.requeue.jsonl"
            with log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"discarded_rows": len(prior), "new_task_id": cap.task,
                                     "old_task_ids": sorted({r["task_id"] for r in prior})}, sort_keys=True) + "\n")
            out_path.unlink()
            done_path.unlink()
    cap.warm(ids)
    in_flight = _concurrency(cap.cfg, concurrency)
    write_json(cap.paths.root / "raw" / arm / f"{shard}.{group}.engine.{cap.task}.json", cap.describe(shard, in_flight))
    w = ShardWriter({"outputs": out_path}, done_path, key_fns={"outputs": key})
    n = 0
    with w, ThreadPoolExecutor(max_workers=in_flight) as ex:
        for run in runs:
            todo = [r for r in ids if f"{run}/{r}" not in w.completed]
            for rid, row in zip(todo, ex.map(lambda r: cap.p0_one(r, run), todo)):
                w.write(f"{run}/{rid}", {"outputs": [row]})
                n += 1
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--arm", required=True, choices=sorted(CAPTURE_ARMS))
    ap.add_argument("--shard", required=True)
    ap.add_argument("--group", choices=["A", "B", "C"], help="P0 container group")
    ap.add_argument("--engine", default="mock")
    ap.add_argument("--task-id")
    ap.add_argument("--concurrency", type=int)
    ap.add_argument("--smoke-k", type=int, help="run only the stratified k-request smoke subset")
    a = ap.parse_args(argv)
    if CAPTURE_ARMS[a.arm].get("p0"):
        if not a.group:
            ap.error("P0 arms need --group")
        n = capture_p0(a.run_dir, a.arm, a.shard, a.group, a.engine, a.task_id, a.concurrency, smoke_k=a.smoke_k)
    else:
        n = capture_shard(a.run_dir, a.arm, a.shard, a.engine, a.task_id, a.concurrency, smoke_k=a.smoke_k)
    print(f"[capture] {a.arm}/{a.shard}: {n} new")


if __name__ == "__main__":
    main()
