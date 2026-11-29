"""Run a plan's jobs in dependency and priority order through an Executor.

Pure Python: no modal import. The Modal driver (app.py) and the local tests
(local_exec.py) call the same orchestrate() with different executors.

Executor interface (duck-typed):
    submit(job: dict, ctx: dict) -> handle        start one job; never blocks for long
    poll(timeout: float) -> [(handle, result, error)]
                                                   finished jobs; result is the stage's dict or
                                                   None, error a string or None
    shard_lists() -> {"<subset>@<model>": {shard: n}}   from the run's shards.json (after prepare)
    committed_requests() -> int                    request commits on the volume (for the journal)

Rules enforced here:
- a job whose done-marker exists is skipped (resume);
- a failed job is retried once with the same seed and the retry is journalled
  (PREREGISTRATION section 5); a second failure marks it failed, only its dependants
  are blocked, every other job goes on;
- a replay job never runs in a container that captured the same requests: the capture
  task ids are passed as `forbid_tasks`, the stage refuses before doing any work, and
  the job is requeued; a result whose task id still collides is discarded and requeued
  with `reset` (also used for P0 groups B and C, which must not share A's container);
- at most `gpu_limit` GPU jobs are in flight at once (A2);
- repeated identical failures halt the run (frugality: a usage-limit halt or a code bug
  must not burn the budget); re-launching with the same run id resumes;
- a job marked `soft_deps` (scoring) runs once every dependency has finished, failed or
  been blocked, so one failed shard never leaves the rest of the run unscored;
- one live driver per run: <run>/_driver/run.json carries the driver's id and a heartbeat,
  and a second driver refuses to start while the first one's heartbeat is fresh.
Everything is journalled as JSON lines in <run>/_driver/journal.jsonl. A session that
ended without a run_end line (the platform stopped the app) is journalled as
`session_interrupted` when the run is resumed.
"""
from __future__ import annotations

import json
import re
import time
import traceback
from collections import Counter, defaultdict
from pathlib import Path

MAX_ATTEMPTS = 2                 # first try plus one retry (PREREGISTRATION section 5)
MAX_REFUSALS = 3                 # container-placement refusals before a job counts as failed
HALT_SAME_ERROR = 3              # halt when this many distinct jobs fail with the same error line
HALT_CONSECUTIVE = 3             # or when this many jobs fail for good in a row with no success between
LEASE_S = 180.0                  # a driver heartbeat younger than this means the run has a live driver
HEARTBEAT_S = 30.0               # the driver refreshes run.json (and commits) at least this often


class LeaseHeld(RuntimeError):
    """Another driver holds this run. Nothing was written."""


class LaunchRefused(RuntimeError):
    """The launch does not match the run on the volume (resume of a missing run, smoke flag
    differs, or a new launch on an existing run id). Nothing was written."""


def _now() -> float:
    from common.util import wall_time   # honours LINEAGE_FIXED_TIME=1 in tests
    return wall_time()


def error_signature(err: str) -> str:
    """The last non-empty line of an error (the exception line), digits and hex ids masked."""
    lines = [ln.strip() for ln in str(err).strip().splitlines() if ln.strip()]
    last = lines[-1] if lines else "unknown"
    return re.sub(r"[0-9a-f]{6,}|\d+", "#", last)[:200]


class DirState:
    """Done-markers, journal and driver files under <run>/_driver/. `commit`/`reload` are the
    volume's (no-ops locally). Journal lines are flushed to the volume by flush()."""

    def __init__(self, run_root, commit=None, reload=None, commit_every_s: float = 10.0,
                 driver_id: str = "local-driver", clock=time.time, launch_id: str | None = None):
        self.root = Path(run_root)
        self.dir = self.root / "_driver"
        self.done_dir = self.dir / "done"
        self.journal_path = self.dir / "journal.jsonl"
        self.run_json = self.dir / "run.json"
        self._commit = commit or (lambda: None)
        self._reload = reload or (lambda: None)
        self.commit_every_s = commit_every_s
        self.driver_id = driver_id
        self.launch_id = launch_id        # id of the launch (the driver's Modal call), kept in run.json
        self._clock = clock               # real time: the lease must work even with LINEAGE_FIXED_TIME
        self._dirty = False
        self._last_commit = 0.0
        self._last_beat = 0.0
        self._run: dict | None = None

    # ------------------------------------------------------------------ lease (one driver per run)
    def read_run(self) -> dict | None:
        return json.loads(self.run_json.read_text(encoding="utf-8")) if self.run_json.exists() else None

    def check_lease(self) -> None:
        """Refuse (writing nothing) while another driver's heartbeat is fresh."""
        r = self.read_run()
        if not r or r.get("state") == "ended" or r.get("driver_id") == self.driver_id:
            return
        age = self._clock() - float(r.get("t_end") or 0)
        if age < LEASE_S:
            raise LeaseHeld(f"run {self.root.name} has a live driver (heartbeat {age:.0f} s ago). Wait "
                            f"{LEASE_S - age:.0f} s if it is dead, or stop the app that runs it first.")

    def open_session(self, info: dict) -> None:
        """Claim the run: write run.json with this driver's id and a heartbeat."""
        self.done_dir.mkdir(parents=True, exist_ok=True)
        prev = self.read_run() or {}
        now = self._clock()
        self._run = dict(prev, **info, driver_id=self.driver_id, state="running",
                         sessions=int(prev.get("sessions", 0)) + 1,
                         t_start=prev.get("t_start", now), t_end=now)
        if self.launch_id:
            self._run["launch_id"] = self.launch_id
        self._write_run()

    def close_session(self, status: str) -> None:
        if self._run is not None:
            self._run.update(state="ended", status=status, t_end=self._clock())
            self._write_run()

    def _write_run(self) -> None:
        self.run_json.write_text(json.dumps(self._run, sort_keys=True, indent=1) + "\n", encoding="utf-8")
        self._last_beat = time.monotonic()
        self._dirty = True

    def reload(self) -> None:
        self._reload()

    def _marker(self, jid: str) -> Path:
        return self.done_dir / f"{jid}.json"

    def is_done(self, jid: str) -> bool:
        return self._marker(jid).exists()

    def read(self, jid: str) -> dict:
        return json.loads(self._marker(jid).read_text(encoding="utf-8"))

    def mark_done(self, jid: str, result: dict) -> None:
        self.done_dir.mkdir(parents=True, exist_ok=True)
        p = self._marker(jid)
        p.write_text(json.dumps(result, sort_keys=True) + "\n", encoding="utf-8")
        self._dirty = True

    def unmark(self, jid: str) -> None:
        p = self._marker(jid)
        if p.exists():
            p.unlink()
            self._dirty = True

    def journal(self, event: str, **fields) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        row = {"event": event, "t_start": _now(), **fields}
        with self.journal_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
        self._dirty = True

    def events(self) -> list[dict]:
        if not self.journal_path.exists():
            return []
        return [json.loads(x) for x in self.journal_path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def write_json(self, name: str, obj) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_text(json.dumps(obj, sort_keys=True, indent=1) + "\n", encoding="utf-8")
        self._dirty = True

    def read_json(self, name: str):
        p = self.dir / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def flush(self, force: bool = False) -> None:
        if self._run is not None and self._run.get("state") == "running" and \
                time.monotonic() - self._last_beat >= HEARTBEAT_S:
            self._run["t_end"] = self._clock()           # heartbeat
            self._write_run()
            force = True
        if self._dirty and (force or time.monotonic() - self._last_commit >= self.commit_every_s):
            self._commit()
            self._dirty = False
            self._last_commit = time.monotonic()


class KillRun(BaseException):
    """Raised by test executors to simulate the driver dying. Not caught by orchestrate."""


def _task_ids(result: dict | None) -> set[str]:
    if not result:
        return set()
    return set(result.get("task_ids") or ([result["task_id"]] if result.get("task_id") else []))


def run_jobs(jobs: list[dict], executor, state: DirState, ctx_base: dict, *, gpu_limit: int = 10,
             cpu_limit: int = 20, poll_s: float = 2.0, log=print) -> dict:
    """The scheduling loop over one set of jobs. Returns counts and the failed/blocked ids."""
    by_id = {j["id"]: j for j in jobs}
    order = {j["id"]: k for k, j in enumerate(jobs)}
    done = {jid for jid in by_id if state.is_done(jid)}
    results = {jid: state.read(jid) for jid in done}
    pending = set(by_id) - done
    running: dict = {}                    # handle -> job id
    attempts: Counter = Counter()         # failed attempts per job
    refusals: Counter = Counter()
    resets: set[str] = set()
    failed: dict[str, str] = {}
    blocked: set[str] = set()
    sig_jobs: dict[str, set] = defaultdict(set)
    consecutive = 0
    halted = None
    stage_left = Counter(by_id[j]["stage"] for j in pending)
    stage_started: set[str] = set()
    n_ok = 0

    def dependants(jid: str) -> set[str]:
        out, stack = set(), [jid]
        while stack:
            cur = stack.pop()
            for j in jobs:
                if cur in j["depends_on"] and j["id"] not in out and not j.get("soft_deps"):
                    out.add(j["id"])
                    stack.append(j["id"])
        return out

    def finish_stage_if_empty(stage: str) -> None:
        if stage_left[stage] == 0 and stage in stage_started:
            state.journal("stage_end", stage=stage)
            stage_started.discard(stage)

    def drop(jid: str) -> None:
        pending.discard(jid)
        stage_left[by_id[jid]["stage"]] -= 1
        finish_stage_if_empty(by_id[jid]["stage"])

    def deps_met(jid: str) -> bool:
        job = by_id[jid]
        if job.get("soft_deps"):        # scoring: run on whatever finished, once nothing is outstanding
            return all(d in done or d in failed or d in blocked for d in job["depends_on"])
        return all(d in done for d in job["depends_on"])

    def forbidden_for(job: dict) -> list[str]:
        ids: set[str] = set()
        for other in job["distinct_from"]:
            ids |= _task_ids(results.get(other))
        for other, j in by_id.items():                 # symmetric: jobs that must avoid this one
            if job["id"] in j["distinct_from"]:
                ids |= _task_ids(results.get(other))
        return sorted(ids)

    def gpu_in_flight() -> int:
        return sum(1 for jid in running.values() if by_id[jid]["gpu"])

    def cpu_in_flight() -> int:
        return sum(1 for jid in running.values() if not by_id[jid]["gpu"])

    while pending or running:
        # ---------------------------------------------------------- submit what is ready
        if halted is None:
            ready = [jid for jid in pending if jid not in running.values() and deps_met(jid)]
            ready.sort(key=lambda jid: (by_id[jid]["priority"], order[jid]))
            for jid in ready:
                job = by_id[jid]
                if job["gpu"] and gpu_in_flight() >= gpu_limit:
                    continue
                if not job["gpu"] and cpu_in_flight() >= cpu_limit:
                    continue
                if job["stage"] not in stage_started:
                    stage_started.add(job["stage"])
                    state.journal("stage_start", stage=job["stage"])
                ctx = dict(ctx_base, attempt=attempts[jid] + 1, forbid_tasks=forbidden_for(job),
                           reset=jid in resets)
                h = executor.submit(job, ctx)
                running[h] = jid
                call_id = executor.call_id(h) if hasattr(executor, "call_id") else None
                state.journal("job_submit", job=jid, attempt=ctx["attempt"], function=job["function"],
                              forbid_tasks=len(ctx["forbid_tasks"]), reset=ctx["reset"], call_id=call_id)
                state.flush(force=True)   # A submit is never lost, so a later driver can reap it
        if not running:
            if pending:   # nothing runnable: every remaining job waits on a failed or halted job
                for jid in sorted(pending):
                    blocked.add(jid)
                    state.journal("job_blocked", job=jid)
                for jid in list(pending):
                    drop(jid)
            break
        state.flush()

        # ---------------------------------------------------------- collect what finished
        finished = executor.poll(poll_s)
        for h, result, error in finished:
            jid = running.pop(h)
            job = by_id[jid]
            if error is None and result is not None and result.get("status") == "refused":
                error_kind = "refused"
            elif error is None and result is not None and result.get("status") == "error":
                error_kind, error = "error", str(result.get("error") or "stage returned status error")
            elif error is None and result is not None:
                clash = _task_ids(result) & set(forbidden_for(job))
                error_kind = "collision" if clash else None
            else:
                error_kind = "error"
            if error_kind is None:
                state.mark_done(jid, result)
                results[jid] = result
                done.add(jid)
                resets.discard(jid)
                drop(jid)
                consecutive = 0
                n_ok += 1
                state.journal("job_ok", job=jid, task_ids=sorted(_task_ids(result)),
                              n_requests=result.get("n_requests"), n_new=result.get("n_new"))
                log(f"[ok] {jid}")
                continue
            if error_kind in ("refused", "collision"):
                refusals[jid] += 1
                if error_kind == "collision":
                    resets.add(jid)
                state.journal("job_refused", job=jid, kind=error_kind, task_ids=sorted(_task_ids(result)),
                              refusals=refusals[jid])
                log(f"[refused] {jid}: {error_kind}, requeued")
                if refusals[jid] < MAX_REFUSALS:
                    continue
                error = f"placement refused {refusals[jid]} times ({error_kind})"
            attempts[jid] += 1
            sig = error_signature(error)
            sig_jobs[sig].add(jid)
            if attempts[jid] < MAX_ATTEMPTS and error_kind == "error":
                state.journal("job_retry", job=jid, attempt=attempts[jid], error=str(error)[-2000:])
                log(f"[retry] {jid}: {sig}")
            else:
                failed[jid] = str(error)[-2000:]
                consecutive += 1
                state.journal("job_failed", job=jid, attempts=attempts[jid], error=failed[jid])
                log(f"[FAILED] {jid}: {sig}")
                drop(jid)
                for dep in sorted(dependants(jid)):
                    if dep in pending and not by_id[dep].get("soft_deps"):
                        blocked.add(dep)
                        state.journal("job_blocked", job=dep, because=jid)
                        drop(dep)
            if halted is None and (len(sig_jobs[sig]) >= HALT_SAME_ERROR or consecutive >= HALT_CONSECUTIVE):
                halted = (f"{len(sig_jobs[sig])} jobs failed with: {sig}" if len(sig_jobs[sig]) >= HALT_SAME_ERROR
                          else f"{consecutive} jobs failed in a row")
                state.journal("halt", reason=halted, running=len(running), pending=len(pending))
                log(f"[HALT] {halted}; waiting for {len(running)} running jobs, submitting nothing new")
        if halted is not None and not running:
            break
    state.flush(force=True)
    return {"ok": n_ok, "done": len(done), "total": len(by_id), "failed": failed, "blocked": sorted(blocked),
            "pending": sorted(pending), "halted": halted}


CLOSING_EVENTS = ("job_ok", "job_failed", "job_retry", "job_refused")


def open_calls(events: list[dict]) -> list[str]:
    """Call ids of jobs submitted in earlier sessions whose outcome was never journalled."""
    open_ = {}
    for e in events:
        if e["event"] == "job_submit":
            open_[e["job"]] = e.get("call_id")
        elif e["event"] in CLOSING_EVENTS:
            open_.pop(e.get("job"), None)
    return sorted(c for c in open_.values() if c)


def restarted_launch(record: dict | None, expect_existing: bool | None, launch_id: str | None = None) -> bool:
    """True when a launch of a NEW run (expect_existing False) finds a run record that
    its own earlier container left: Modal restarted the driver call (preemption), so this is a
    resume of our own run, not a second launch on a taken run id.

    The record must say "running": a driver that returned wrote "ended" and is not started again.
    When the record and this container both carry a launch id (the Modal call id of the driver),
    they must be equal, so a different launch that happens to have the same run id is still refused
    by check_launch. When either id is unknown the state alone decides; a second launch is then
    still held off by the lease (a live driver keeps its heartbeat fresh, and the wait ends in a
    refusal), and check_launch still compares the smoke flag."""
    if expect_existing or not record or record.get("state") != "running":
        return False
    theirs = record.get("launch_id")
    if theirs and launch_id and theirs != launch_id:
        return False
    return True


def check_launch(state: DirState, smoke: bool, expect_existing: bool | None) -> bool:
    """Is this launch a resume? Refuses, writing nothing, when the launch does not match the
    volume: expect_existing=True and no such run, expect_existing=False and the run id is
    taken, or the smoke flag differs from the run's. None accepts either."""
    r = state.read_run()
    exists = r is not None or bool(state.events())
    if expect_existing and not exists:
        raise LaunchRefused(f"no run {state.root.name} on the volume; omit run_id to start a new run")
    if expect_existing is False and exists:
        raise LaunchRefused(f"run {state.root.name} already exists; pass it as run_id to resume it")
    if r is not None and bool(r.get("smoke")) != bool(smoke):
        raise LaunchRefused(f"run {state.root.name} is a {'smoke' if r.get('smoke') else 'main'} run; "
                            f"resume it with the {'smoke' if r.get('smoke') else 'main'} entrypoint")
    return exists


def orchestrate(plan, executor, state: DirState, ctx_base: dict | None = None, *, gpu_limit: int = 10,
                cpu_limit: int = 20, poll_s: float = 2.0, log=print, expect_existing: bool | None = None) -> dict:
    """Run a whole plan. If the plan's shard lists are synthetic, the prepare job runs first and
    the plan is rebuilt from the run's own shards.json. Returns the run summary.
    Raises LaunchRefused or LeaseHeld, having written nothing, when the run is not ours to drive."""
    ctx_base = dict(ctx_base or {})
    ctx_base.setdefault("seed", plan.seed)
    ctx_base.setdefault("smoke_k", plan.smoke_k)
    resumed = check_launch(state, plan.smoke, expect_existing)
    state.check_lease()
    before = executor.committed_requests()
    events = state.events()
    if events and events[-1]["event"] != "run_end":
        state.journal("session_interrupted", last_event=events[-1]["event"], requests_committed_now=before)
    state.open_session({"run_id": state.root.name, "smoke": plan.smoke, "smoke_k": plan.smoke_k, "seed": plan.seed})
    state.journal("resume" if resumed else "run_start", requests_committed_before=before,
                  smoke=plan.smoke, smoke_k=plan.smoke_k, seed=plan.seed, driver_id=state.driver_id)
    orphans = open_calls(events)
    if orphans and hasattr(executor, "reap"):       # never two containers on one shard
        state.flush(force=True)
        state.journal("orphans_reaped", n=len(orphans), outcome=executor.reap(orphans))
    state.flush(force=True)
    kw = dict(gpu_limit=gpu_limit, cpu_limit=cpu_limit, poll_s=poll_s, log=log)
    try:
        if plan.estimated:
            first = run_jobs([plan.job("prepare")], executor, state, ctx_base, **kw)
            if first["done"] < 1:
                return _end(state, executor, before, first, plan)
            state.reload()
            plan = plan.resolve(executor.shard_lists())
        state.write_json("plan.json", plan.to_dict())
        out = run_jobs(plan.jobs, executor, state, ctx_base, **kw)
    except KillRun:
        raise
    except Exception as exc:  # a driver defect: journal it, release the run, then fail loudly
        state.journal("driver_error", error=traceback.format_exc()[-3000:])
        state.close_session("driver_error")
        state.flush(force=True)
        raise exc
    return _end(state, executor, before, out, plan)


def _end(state: DirState, executor, before: int, out: dict, plan) -> dict:
    after = executor.committed_requests()
    if out["halted"]:
        status = "halted"
    elif out["failed"] or out["blocked"] or out["pending"] or out["done"] < out["total"]:
        status = "incomplete"
    else:
        status = "complete"
    summary = dict(out, status=status, requests_committed_before=before, requests_committed_after=after,
                   smoke=plan.smoke)
    state.journal("run_end", status=status, requests_committed_before=before, requests_committed_after=after,
                  failed=sorted(out["failed"]), blocked=len(out["blocked"]), done=out["done"], total=out["total"])
    state.write_json("driver_done.json", summary)
    state.close_session(status)
    state.flush(force=True)
    return summary
