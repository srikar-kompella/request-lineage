"""
Engine probe for the request lineage experiment: timings and exactness of the candidate engine
layouts, on three GPU classes, for both models. No lineage code is involved
and nothing here is a result of the paper. It exists to choose the GPU class
and engine layout for the main run (PREREGISTRATION.md amendments A4 to A6).

    python3 -m modal run --detach probe.py::main    # launch; the terminal and the laptop can then be closed
    python3 -m modal run probe.py::fetch            # print the table from the volume, at any time

Detached by design: the local entrypoint makes one call, to a remote driver that
spawns the six GPU containers and waits for them on Modal's side. Nothing after
launch depends on the local process. Every container writes its results to the
volume after each layout, so `fetch` also shows partial progress.

Layouts measured per model:
    a       one engine, default mode, one request at a time
    b       several engines on one GPU, one request at a time each (small model only)
    c_seq   one engine, batch-invariant mode, one request at a time
    c_conc  same engine as c_seq, CONC requests in flight
    d_conc  default-mode engine, CONC requests in flight (preview of the R-conc arm)

Two containers per GPU class, so every layout is also compared across containers.
"""

import os

import modal

APP_NAME = "lineage-engine-probe"
VLLM_VERSION = "0.33.0"
MODELS = {
    "det": ("Qwen/Qwen2.5-1.5B-Instruct", "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"),
    "real": ("Qwen/Qwen2.5-7B-Instruct", "a09a35458c702b33eeacc393d103063234e8bc28"),
}
N_PROMPTS = {"det": 60, "real": 30}
MAX_TOKENS = 256
CONC = 16
ENGINES_B = 4
OASST_REV = "fdf72ae0827c1cda404aff25b6603abec9e3399b"
GPU_CLASSES = ["L4", "L40S", "H100"]
REPLICAS = 2
# Main-run load in one-at-a-time request equivalents (amendment A5), used only
# for the wall-time projection printed at the end.
LOAD = {"det": 16650, "real": 3500}
GPU_LIMIT = 10

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(f"vllm=={VLLM_VERSION}", "datasets", "huggingface_hub")
    .env({"VLLM_USE_FLASHINFER_SAMPLER": "0"})
)
app = modal.App(APP_NAME, image=image)
results_vol = modal.Volume.from_name("lineage-probe-results", create_if_missing=True)
hf_cache = modal.Volume.from_name("hf-cache", create_if_missing=True)
VOLS = {"/results": results_vol, "/root/.cache/huggingface": hf_cache}


# ------------------------------------------------------------------ prompts
def fallback_prompts(n):
    topics = ["a hash table", "the water cycle", "compound interest", "a binary search",
              "photosynthesis", "the French Revolution", "a neural network", "plate tectonics",
              "public-key cryptography", "supply and demand", "the immune system", "a sorting algorithm"]
    asks = ["Explain {} to a ten-year-old.", "Give three common mistakes people make about {}.",
            "Write a short quiz with answers about {}.", "Summarise the history of {} in a paragraph.",
            "Compare {} with something from everyday life."]
    out = []
    i = 0
    while len(out) < n:
        out.append(asks[i % len(asks)].format(topics[(i * 7) % len(topics)]) + f" (case {i})")
        i += 1
    return out


def load_prompts(n):
    """First n English root prompts of oasst1 validation, ordered by message id."""
    try:
        from datasets import load_dataset
        ds = load_dataset("OpenAssistant/oasst1", split="validation", revision=OASST_REV)
        rows = [r for r in ds if r["role"] == "prompter" and r["lang"] == "en"
                and r["parent_id"] is None and 20 <= len(r["text"]) <= 1500]
        rows.sort(key=lambda r: r["message_id"])
        if len(rows) >= n:
            return [r["text"] for r in rows[:n]], "oasst1"
    except Exception as exc:
        print("[prompts] oasst1 unavailable, using built-in prompts:", exc, flush=True)
    return fallback_prompts(n), "builtin"


# ------------------------------------------------------------------ engine
def _help_text():
    """The server's own --help. Flags get renamed between releases, so every flag
    except --model and --port is passed only if this build lists it."""
    import subprocess
    import sys
    try:
        return subprocess.run([sys.executable, "-m", "vllm.entrypoints.openai.api_server", "--help"],
                              capture_output=True, text=True, timeout=240).stdout
    except Exception:
        return ""


def build_flags(help_text, rev, mem):
    """Returns (argv tail, flags dropped, served model name or None)."""
    wanted = [("--revision", rev), ("--served-model-name", "m"), ("--seed", "0"),
              ("--gpu-memory-utilization", str(mem)), ("--max-model-len", "4096"),
              ("--no-enable-prefix-caching", None)]
    argv, dropped, served = [], [], None
    for flag, val in wanted:
        if help_text and flag not in help_text:
            dropped.append(flag)
            continue
        argv.append(flag)
        if val is not None:
            argv.append(val)
        if flag == "--served-model-name":
            served = val
    return argv, dropped, served


def start_engine(model, port, invariant, log_path, flag_argv):
    import subprocess
    import sys
    cmd = [sys.executable, "-m", "vllm.entrypoints.openai.api_server",
           "--model", model, "--port", str(port)] + flag_argv
    env = dict(os.environ)
    if invariant:
        env["VLLM_BATCH_INVARIANT"] = "1"
    print("[engine] start:", " ".join(cmd), "| invariant =", invariant, flush=True)
    return subprocess.Popen(cmd, stdout=open(log_path, "w"), stderr=subprocess.STDOUT,
                            start_new_session=True, env=env)


def wait_healthy(port, proc, timeout_s=1200):
    import time
    import urllib.request
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(4)
    return False


def stop_engine(proc):
    import signal
    import time
    if proc.poll() is None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
            proc.wait(timeout=45)
        except Exception:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                pass
    time.sleep(4)


def ask(port, prompt, name="m"):
    import json
    import urllib.request
    body = json.dumps({"model": name, "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": MAX_TOKENS, "temperature": 0, "seed": 1234}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        d = json.loads(r.read())
    ch = d["choices"][0]
    return {"text": ch["message"]["content"] or "", "finish": ch.get("finish_reason"),
            "tokens": (d.get("usage") or {}).get("completion_tokens", 0)}


def run_pass(ports, prompts, in_flight, name="m"):
    """Send every prompt. `ports` is a list of engines; prompt i goes to ports[i % len].
    in_flight is the number of requests in flight per engine."""
    import hashlib
    import time
    from concurrent.futures import ThreadPoolExecutor
    out = [None] * len(prompts)

    def one(i):
        try:
            out[i] = ask(ports[i % len(ports)], prompts[i], name)
        except Exception as exc:
            out[i] = {"text": "", "finish": "error", "tokens": 0, "error": str(exc)[:200]}

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=len(ports) * in_flight) as ex:
        if in_flight == 1 and len(ports) > 1:
            # one worker per engine, each working through its own prompts in order
            def lane(k):
                for i in range(k, len(prompts), len(ports)):
                    one(i)
            list(ex.map(lane, range(len(ports))))
        else:
            list(ex.map(one, range(len(prompts))))
    wall = time.time() - t0
    toks = sum(o["tokens"] for o in out)
    return {"wall_s": round(wall, 2), "n": len(prompts), "tokens": toks,
            "s_per_request": round(wall / len(prompts), 3),
            "tokens_per_s": round(toks / wall, 1) if wall else 0,
            "errors": sum(1 for o in out if o["finish"] == "error"),
            "capped": sum(1 for o in out if o["finish"] == "length"),
            "sha": [hashlib.sha256(o["text"].encode()).hexdigest()[:16] for o in out],
            "texts": [o["text"] for o in out]}


def probe_body(gpu_class, replica, run_id):
    import json
    import subprocess
    task = os.environ.get("MODAL_TASK_ID", "unknown")
    out_dir = f"/results/{run_id}"
    os.makedirs(out_dir, exist_ok=True)
    try:
        smi = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total",
                              "--format=csv,noheader"], capture_output=True, text=True).stdout.strip()
    except Exception:
        smi = "unknown"
    help_text = _help_text()
    res = {"gpu_class": gpu_class, "replica": replica, "task_id": task, "gpu": smi,
           "vllm": VLLM_VERSION, "help_read": bool(help_text), "flags_dropped": [],
           "max_tokens": MAX_TOKENS, "conc": CONC, "models": {}}

    def save():
        slim = json.loads(json.dumps(res))
        with open(f"{out_dir}/{gpu_class}_r{replica}.json", "w") as fh:
            json.dump(res, fh)
        for m in slim["models"].values():
            for lay in m["layouts"].values():
                lay.pop("texts", None)
        results_vol.commit()
        return slim

    for key, (model, rev) in MODELS.items():
        prompts, source = load_prompts(N_PROMPTS[key])
        entry = {"model": model, "revision": rev, "prompt_source": source, "layouts": {}}
        res["models"][key] = entry
        plans = [("default", False, 1, [("a", 1), ("d_conc", CONC)]),
                 ("invariant", True, 1, [("c_seq", 1), ("c_conc", CONC)])]
        if key == "det":
            plans.insert(1, ("multi", False, ENGINES_B, [("b", 1)]))
        for label, invariant, n_eng, passes in plans:
            procs, ports = [], []
            try:
                mem = 0.90 if n_eng == 1 else round(0.84 / n_eng, 2)
                flag_argv, dropped, served = build_flags(help_text, rev, mem)
                res["flags_dropped"] = dropped
                name = served or model
                for k in range(n_eng):
                    port = 8000 + k
                    procs.append(start_engine(model, port, invariant,
                                              f"{out_dir}/{gpu_class}_r{replica}_{key}_{label}_{k}.log", flag_argv))
                    ports.append(port)
                ok = all(wait_healthy(p, pr) for p, pr in zip(ports, procs))
                if not ok:
                    for lname, _ in passes:
                        entry["layouts"][lname] = {"error": f"engine did not start ({label}); see the .log files on the volume"}
                else:
                    for lname, in_flight in passes:
                        entry["layouts"][lname] = run_pass(ports, prompts, in_flight, name)
                        print(f"[{gpu_class} r{replica}] {key} {lname}: "
                              f"{entry['layouts'][lname]['s_per_request']} s/request", flush=True)
            except Exception as exc:
                for lname, _ in passes:
                    entry["layouts"].setdefault(lname, {"error": str(exc)[:300]})
            finally:
                for pr in procs:
                    stop_engine(pr)
                save()
    return save()


@app.function(gpu="L4", timeout=60 * 50, volumes=VOLS)
def probe_l4(replica: int, run_id: str) -> dict:
    return probe_body("L4", replica, run_id)


@app.function(gpu="L40S", timeout=60 * 50, volumes=VOLS)
def probe_l40s(replica: int, run_id: str) -> dict:
    return probe_body("L40S", replica, run_id)


@app.function(gpu="H100", timeout=60 * 50, volumes=VOLS)
def probe_h100(replica: int, run_id: str) -> dict:
    return probe_body("H100", replica, run_id)


RUNNERS = {"L4": probe_l4, "L40S": probe_l40s, "H100": probe_h100}


@app.function(timeout=60 * 70, volumes={"/results": results_vol})
def driver(run_id: str) -> list:
    """Runs on Modal, not on the laptop: spawns every container, then waits."""
    import json
    handles = []
    for g in GPU_CLASSES:
        for rep in range(1, REPLICAS + 1):
            handles.append((g, rep, RUNNERS[g].spawn(rep, run_id)))
            print(f"spawned {g} replica {rep}", flush=True)
    results = []
    for g, rep, h in handles:
        try:
            results.append(h.get())
            print(f"finished {g} replica {rep}", flush=True)
        except Exception as exc:
            print(f"FAILED {g} replica {rep}: {exc}", flush=True)
            results.append({"gpu_class": g, "replica": rep, "error": str(exc)[:300]})
    os.makedirs(f"/results/{run_id}", exist_ok=True)
    try:
        lines, summary = summarise(results)
        print("\n".join(lines), flush=True)          # the table is also in the driver's log on the dashboard
        with open(f"/results/{run_id}/probe_table.txt", "w") as fh:
            fh.write("\n".join(lines) + "\n")
        with open(f"/results/{run_id}/probe_summary.json", "w") as fh:
            json.dump(summary, fh, indent=1)
    except Exception as exc:
        print("summary failed:", exc, flush=True)
    with open(f"/results/{run_id}/driver_done.json", "w") as fh:
        json.dump({"run_id": run_id, "containers": len(results),
                   "failed": [f"{r.get('gpu_class')} r{r.get('replica')}" for r in results if "models" not in r]}, fh)
    results_vol.commit()
    return results


@app.function(timeout=600, volumes={"/results": results_vol})
def read_volume(run_id: str = "") -> dict:
    import glob
    import json
    results_vol.reload()
    runs = sorted(d for d in os.listdir("/results") if d.startswith("probe_"))
    if not runs:
        return {"run_id": "", "done": False, "results": []}
    rid = run_id or runs[-1]
    out = []
    for path in sorted(glob.glob(f"/results/{rid}/*_r*.json")):
        with open(path) as fh:
            d = json.load(fh)
        for m in d["models"].values():
            for lay in m["layouts"].values():
                lay.pop("texts", None)
        out.append(d)
    return {"run_id": rid, "done": os.path.exists(f"/results/{rid}/driver_done.json"), "results": out}


# ------------------------------------------------------------------ summary
def _match(x, y):
    if not x or not y or "sha" not in x or "sha" not in y:
        return None
    n = min(len(x["sha"]), len(y["sha"]))
    return sum(1 for i in range(n) if x["sha"][i] == y["sha"][i]), n


def _fmt(m):
    return "   n/a" if m is None else f"{m[0]:>3}/{m[1]:<3}"


def summarise(results):
    """Pure function: list of per-container dicts -> (lines, machine-readable summary)."""
    by = {}
    for r in results:
        if isinstance(r, dict) and "models" in r:
            by[(r["gpu_class"], r["replica"])] = r
    lines, summary = [], {"rows": [], "projection": []}
    lines.append("s/req = seconds per request. Exactness = identical outputs / requests.")
    lines.append("x-cont: same layout, two containers. vs-ref: against the layout named.")
    for key in MODELS:
        lines.append("")
        lines.append(f"MODEL {key}: {MODELS[key][0]}")
        lines.append(f"{'GPU':5} {'layout':7} {'s/req':>7} {'tok/s':>7} {'capped':>6} {'err':>4} {'x-cont':>8} {'vs-ref':>8}  ref")
        for g in GPU_CLASSES:
            r1, r2 = by.get((g, 1)), by.get((g, 2))
            l1 = ((r1 or {}).get("models", {}).get(key) or {}).get("layouts", {})
            l2 = ((r2 or {}).get("models", {}).get(key) or {}).get("layouts", {})
            for name, ref in [("a", None), ("b", "a"), ("c_seq", None), ("c_conc", "c_seq"), ("d_conc", "a")]:
                x1, x2 = l1.get(name), l2.get(name)
                if x1 is None and x2 is None:
                    continue
                good = [x for x in (x1, x2) if x and "s_per_request" in x]
                if not good:
                    lines.append(f"{g:5} {name:7}  FAILED: {(x1 or x2 or {}).get('error', 'no data')}")
                    summary["rows"].append({"model": key, "gpu": g, "layout": name, "failed": True})
                    continue
                spr = sum(x["s_per_request"] for x in good) / len(good)
                tps = sum(x["tokens_per_s"] for x in good) / len(good)
                xc = _match(x1, x2)
                vr = _match(x1, l1.get(ref)) if ref else None
                lines.append(f"{g:5} {name:7} {spr:7.2f} {tps:7.1f} {good[0]['capped']:>6} "
                             f"{sum(x['errors'] for x in good):>4} {_fmt(xc):>8} {_fmt(vr):>8}  {ref or ''}")
                summary["rows"].append({"model": key, "gpu": g, "layout": name, "s_per_request": round(spr, 3),
                                        "tokens_per_s": round(tps, 1), "cross_container": xc, "vs_ref": vr,
                                        "ref": ref, "errors": sum(x["errors"] for x in good)})
    lines.append("")
    lines.append("Cross-class check, layout a, replica 1 (informational: is replay exact across GPU classes?)")
    for key in MODELS:
        base = ((by.get(("L4", 1)) or {}).get("models", {}).get(key) or {}).get("layouts", {}).get("a")
        for g in GPU_CLASSES[1:]:
            other = ((by.get((g, 1)) or {}).get("models", {}).get(key) or {}).get("layouts", {}).get("a")
            lines.append(f"  {key:5} L4 vs {g:5}: {_fmt(_match(base, other))}")
    lines.append("")
    lines.append(f"Projected main-run GPU time on {GPU_LIMIT} GPUs (hours), eligible layouts only")
    lines.append("(eligible = no errors, exact across containers, and exact against its reference)")
    for row in summary["rows"]:
        if row.get("failed") or row["layout"] == "d_conc":
            continue
        xc, vr = row["cross_container"], row["vs_ref"]
        exact = bool(xc and xc[0] == xc[1]) and (row["ref"] is None or bool(vr and vr[0] == vr[1])) and row["errors"] == 0
        if row["layout"] == "c_conc":
            seq = next((q for q in summary["rows"] if q["model"] == row["model"] and q["gpu"] == row["gpu"]
                        and q["layout"] == "c_seq" and not q.get("failed")), None)
            exact = exact and bool(seq and seq["cross_container"] and seq["cross_container"][0] == seq["cross_container"][1])
        hours = LOAD[row["model"]] * row["s_per_request"] / 3600 / GPU_LIMIT
        row["eligible"], row["projected_hours"] = exact, round(hours, 2)
        summary["projection"].append({k: row[k] for k in ("model", "gpu", "layout", "eligible", "projected_hours")})
        lines.append(f"  {row['model']:5} {row['gpu']:5} {row['layout']:7} {hours:6.2f} h  {'ELIGIBLE' if exact else 'not exact'}")
    return lines, summary


def _report(results, run_id):
    import json
    lines, summary = summarise(results)
    print("\n".join(lines))
    dest = os.path.join("..", "..", "runs", run_id)
    os.makedirs(dest, exist_ok=True)
    with open(os.path.join(dest, "probe_results.json"), "w") as fh:
        json.dump(results, fh, indent=1)
    with open(os.path.join(dest, "probe_summary.json"), "w") as fh:
        json.dump(summary, fh, indent=1)
    with open(os.path.join(dest, "probe_table.txt"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"\nWritten to {dest}/ (probe_table.txt, probe_summary.json, probe_results.json)")


@app.local_entrypoint()
def main():
    import datetime
    run_id = datetime.datetime.now().strftime("probe_%Y-%m-%d_%H%M%S")
    call = driver.spawn(run_id)
    print(f"\nLAUNCHED {run_id}  (driver call {call.object_id})")
    print(f"{len(GPU_CLASSES) * REPLICAS} GPU containers are being started by a driver running on Modal.")
    print("If you launched with --detach you can close this terminal and the laptop now.")
    print("Table at any time:  python3 -m modal run probe.py::fetch")
    print("Expect 25 to 40 minutes. Waiting here is optional.\n")
    try:
        results = call.get()
    except KeyboardInterrupt:
        print("\nStopped waiting. The run continues on Modal if it was launched with --detach.")
        return
    _report(results, run_id)


@app.local_entrypoint()
def fetch(run_id: str = ""):
    got = read_volume.remote(run_id)
    results = got["results"]
    if not results:
        print("no probe results on the volume yet; containers report after their first layout (a few minutes)")
        return
    total = len(GPU_CLASSES) * REPLICAS
    state = "COMPLETE" if got["done"] else "STILL RUNNING, table is partial"
    print(f"{got['run_id']}: {len(results)} of {total} containers have reported. {state}.\n")
    _report(results, got["run_id"])
