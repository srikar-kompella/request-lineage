"""A6 POST HOC. driver_done.json reports ok 137 and done 138. Which job, and why (journal plus orchestrate.py)."""
from a_common import *
P = Tee("a60_driver_ok.txt")
D = json.load(open(f"{RUN}/_driver/driver_done.json"))
J = [json.loads(l) for l in open(f"{RUN}/_driver/journal.jsonl")]
ev = Counter(j["event"] for j in J)
P("driver_done.json:", {k: D[k] for k in ("ok", "done", "total", "failed", "blocked", "pending", "halted", "status")})
P("journal events:", dict(ev))
sub = [j["job"] for j in J if j["event"] == "job_submit"]
ok = [j["job"] for j in J if j["event"] == "job_ok"]
P(f"job_submit {len(sub)} (distinct {len(set(sub))}); job_ok {len(ok)} (distinct {len(set(ok))}); attempts > 1: "
  f"{sum(j.get('attempt', 1) > 1 for j in J if j['event'] == 'job_submit')}; job_failed/job_retry/job_refused/job_blocked: "
  f"{ev.get('job_failed', 0)}/{ev.get('job_retry', 0)}/{ev.get('job_refused', 0)}/{ev.get('job_blocked', 0)}")
markers = sorted(glob.glob(f"{RUN}/_driver/done/*.json"))
st = Counter(json.load(open(f)).get("status") for f in markers)
P(f"done markers: {len(markers)}; status values: {dict(st)}")
i_cap = next(i for i, j in enumerate(J) if j["event"] == "stage_start" and j["stage"] == "capture")
before = [j["job"] for j in J[:i_cap] if j["event"] == "job_ok"]
P(f"jobs with job_ok before the first stage_start other than prepare (journal line {i_cap + 1}): {before}")
plan = json.load(open(f"{RUN}/_driver/plan.json"))
P(f"plan.json jobs: {len(plan['jobs'])}; first job: {plan['jobs'][0]['id']}; plan.json 'estimated': {plan.get('estimated')}")
src = open(os.path.join(REPO, "modal_app", "orchestrate.py")).read().split("\n")
for n in (202, 216, 312, 352, 430, 431, 434, 436, 437):
    P(f"orchestrate.py:{n}: {src[n-1].strip()}")
P("Reading: orchestrate() first runs the prepare job alone (run_jobs([plan.job('prepare')]), ok = 1 in that call), rebuilds the plan")
P("from the shards prepare wrote, then calls run_jobs() on all 138 jobs. In that second call prepare is already marked done,")
P("so it starts inside `done` and is never counted by n_ok, which only counts jobs completed in that call. The summary written")
P("to driver_done.json is the second call's: done = 138, ok = 137. The job is `prepare`. No job failed, retried or was refused.")
