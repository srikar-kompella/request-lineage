#!/usr/bin/env python3
"""Read-only acceptance check of a fetched run directory. Standard library only.

Usage:  python3 tools/check_run.py <run_dir> [launch_log ...]

Prints one PASS / FAIL / WARN / INFO row per check (detail lines indented under it),
then ACCEPT (no FAIL) or REJECT. Exit code 0 for ACCEPT, 1 for REJECT, 2 for bad usage.
It never imports the harness, never writes, and never recurses into erase_* directories.
"""
import csv, json, os, re, statistics, sys
from collections import Counter, defaultdict

ROWS = []          # (name, status, summary, [detail lines])
WARN_S, FAIL_S = 1800, 3300   # job duration thresholds in seconds
MIN_TOOL_RATE = 0.8
HUB_PATTERNS = [("huggingface.co", re.compile(r"huggingface\.co", re.I)),
                ("Retrying in", re.compile(r"Retrying in")),
                ("thrown while requesting", re.compile(r"thrown while requesting")),
                # a bare 429 is too common in logs (ports, token counts); require HTTP context
                ("429", re.compile(r"(?<![\d.:])429(?![\d.]).*(too many|client error|rate.?limit)"
                                   r"|(http|status)\S*\W+429(?![\d.])", re.I)),
                ("Connection reset", re.compile(r"Connection reset"))]
REPO_RE = re.compile(r"huggingface\.co/(?:api/models/)?([\w.-]+/[\w.-]+)")


def row(name, status, summary, details=()):
    ROWS.append((name, status, summary, list(details)))


def jload(path):
    """Parsed JSON or None. Never raises."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return json.load(f)
    except Exception:
        return None


def jlines(path):
    """Yield the dict rows of a JSON-lines file, skipping bad lines. Never raises."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if isinstance(d, dict):
                    yield d
    except OSError:
        return


def text_lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                yield line.rstrip("\n")
    except OSError:
        return


def ls(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def scan_hub(lines):
    """Count Hub request/retry lines. Returns (matching lines, per-pattern counts, repos named)."""
    n, per, repos = 0, Counter(), Counter()
    for line in lines:
        hit = False
        for label, rx in HUB_PATTERNS:
            if rx.search(line):
                per[label] += 1
                hit = True
        if hit:
            n += 1
            m = REPO_RE.search(line)
            if m:
                repos[m.group(1)] += 1
    return n, per, repos


def main(argv):
    if len(argv) < 2 or not os.path.isdir(argv[1]):
        print(__doc__)
        return 2
    run, launch_logs = argv[1], argv[2:]
    P = lambda *a: os.path.join(run, *a)

    # ---- shared inputs -------------------------------------------------------------------
    journal = list(jlines(P("_driver", "journal.jsonl")))
    run_json = jload(P("_driver", "run.json")) or {}
    plan = jload(P("_driver", "plan.json")) or {}
    plan_jobs = {j.get("id"): j for j in plan.get("jobs", []) if isinstance(j, dict)}
    ev = lambda name: [e for e in journal if e.get("event") == name]
    ok_jobs = {e.get("job") for e in ev("job_ok")}
    t_ref = num(run_json.get("t_end")) or max([num(e.get("t_start")) or 0 for e in journal] or [0]) or None

    job_sc, eng_recs, eng_logs = defaultdict(list), {}, set()   # sidecars by job; engine records by name
    for name in ls(P("sidecars")):
        if name.startswith("engine.") and name.endswith(".log"):
            eng_logs.add(name[:-4])
        elif name.startswith("engine.") and name.endswith(".json"):
            eng_recs[name[:-5]] = jload(P("sidecars", name)) or {}
        elif name.endswith(".json"):
            d = jload(P("sidecars", name))
            if isinstance(d, dict):
                d["_file"] = name
                job_sc[d.get("job") or name].append(d)

    # ---- 1. run completeness -------------------------------------------------------------
    ends = ev("run_end")
    end = ends[-1] if ends else (jload(P("_driver", "driver_done.json")) or {})
    retries = ev("job_retry")
    det = ["retry: %s attempt %s: %s" % (e.get("job"), e.get("attempt"), (e.get("error") or "").strip() or "(empty)")
           for e in retries]
    det += ["halt: %s" % e.get("reason") for e in ev("halt")]
    if not journal:
        row("1 run completeness", "FAIL", "no _driver/journal.jsonl events readable; run.json status=%r"
            % run_json.get("status"))
    else:
        done, total, failed = end.get("done"), end.get("total"), end.get("failed")
        good = end.get("status") == "complete" and done is not None and done == total and not failed
        src = "run_end" if ends else "driver_done.json (no run_end event)"
        row("1 run completeness", "FAIL" if not good else ("WARN" if retries else "PASS"),
            "%s status=%s done=%s/%s failed=%s retries=%d jobs_retried=%d"
            % (src, end.get("status"), done, total, len(failed or []), len(retries),
               len({e.get("job") for e in retries})), det)

    # ---- 2. stale sidecars ---------------------------------------------------------------
    stale, bad = [], 0
    for job, scs in sorted(job_sc.items(), key=lambda kv: str(kv[0])):
        latest = max(scs, key=lambda s: num(s.get("t_start")) or 0)
        succeeded = latest.get("status") == "ok" or job in ok_jobs
        for s in scs:
            if s.get("status") in ("running", "error"):
                age = (t_ref - s["t_start"]) if t_ref and num(s.get("t_start")) else None
                bad += 0 if succeeded else 1
                stale.append("%s status=%s age_at_run_end=%s job_later_succeeded=%s"
                             % (s["_file"], s.get("status"), "%.0f s" % age if age is not None else "unknown", succeeded))
    n_sc = sum(len(v) for v in job_sc.values())
    if not n_sc:
        row("2 stale sidecars", "WARN", "no job sidecars found under sidecars/")
    else:
        row("2 stale sidecars", "FAIL" if bad else ("WARN" if stale else "PASS"),
            "%d job sidecars, %d left running/error, %d of those on jobs that never succeeded" % (n_sc, len(stale), bad),
            stale)

    # ---- 3. engine records and logs ------------------------------------------------------
    eng_jobs = {j for j, pj in plan_jobs.items() if pj.get("engine")} or \
               {j for j, scs in job_sc.items() if any(s.get("engine_config") for s in scs)}
    rec_by_job = defaultdict(list)
    for name, rec in eng_recs.items():
        rec_by_job[rec.get("job")].append(name)
    missing, lazy, nolog = [], [], sorted(n for n in eng_recs if n not in eng_logs)
    for j in sorted(eng_jobs, key=str):
        names = set(rec_by_job.get(j, []))
        for s in job_sc.get(j, []):
            for e in ((s.get("engine_config") or {}).get("engines") or []):
                if e.get("record_name"):
                    names.add(e["record_name"])
        if not names:
            is_lazy = any((s.get("engine_config") or {}).get("lazy") for s in job_sc.get(j, []))
            (lazy if is_lazy else missing).append(j)
        missing += ["%s (record %s.json absent)" % (j, n) for n in sorted(names) if n not in eng_recs]
    starts = [s for s in (num(r.get("start_seconds")) for r in eng_recs.values()) if s is not None]
    st_txt = ("engine start min/median/max = %.0f/%.0f/%.0f s (n=%d)"
              % (min(starts), statistics.median(starts), max(starts), len(starts))) if starts else "start times not derivable"
    det = ["no engine record: %s" % m for m in missing] + ["record without log: %s" % n for n in nolog]
    det += ["lazy engine, none started (not counted as missing): %s" % ", ".join(lazy)] if lazy else []
    unhealthy = sorted(n for n, r in eng_recs.items() if r.get("healthy") is False)
    det += ["unhealthy engine record: %s" % n for n in unhealthy]
    if not eng_jobs:
        row("3 engine records", "WARN", "no engine jobs identifiable (plan.json and sidecars lack engine fields)")
    else:
        row("3 engine records", "FAIL" if (missing or nolog) else ("WARN" if unhealthy else "PASS"),
            "%d engine jobs, %d records, %d logs, %d jobs missing a record, %d records missing a log; %s"
            % (len(eng_jobs), len(eng_recs), len(eng_logs), len(missing), len(nolog), st_txt), det)

    # ---- 4. offline mode and 5. watchdog (one pass over engine logs and launch logs) ----
    env_seen = sum(1 for r in eng_recs.values() if "HF_HUB_OFFLINE" in json.dumps(r))
    env_in_logs, eng_hub, eng_per, eng_repos, wd_eng = 0, 0, Counter(), Counter(), 0
    for name in sorted(eng_logs):
        lines = list(text_lines(P("sidecars", name + ".log")))
        env_in_logs += any("HF_HUB_OFFLINE" in l for l in lines)
        n, per, repos = scan_hub(lines)
        eng_hub += n; eng_per += per; eng_repos += repos
        wd_eng += sum("[watchdog]" in l for l in lines)
    resumes = ev("resume")
    prep_ok_t = min([num(e.get("t_start")) or 0 for e in ev("job_ok") if e.get("job") == "prepare"] or [0])
    first_resume_t = min([num(e.get("t_start")) or 0 for e in resumes] or [0])
    prep_before_resume = bool(prep_ok_t and (not first_resume_t or prep_ok_t < first_resume_t))
    job_hub = prep_hub = unattr = wd_launch = 0
    det4, restart_words, unreadable = [], Counter(), []
    for path in launch_logs:
        lines = list(text_lines(path))
        if not lines:
            unreadable.append(path)
            continue
        base = os.path.basename(path)
        marker = next((i for i, l in enumerate(lines) if re.match(r"\[ok\] prepare\b", l)), None)
        resumed = any("RESUMED" in l for l in lines)
        for w in ("REFUSED", "RESUMED", "[driver]", "preemption"):
            restart_words[w] += sum(w in l for l in lines)
        wd_launch += sum("[watchdog]" in l for l in lines)
        if marker is not None:      # lines before "[ok] prepare" are prepare or image build
            a, _, _ = scan_hub(lines[:marker]); b, per, repos = scan_hub(lines[marker:])
            prep_hub += a; job_hub += b
            how = "split at '[ok] prepare' (line %d): %d before, %d after" % (marker + 1, a, b)
        else:
            b, per, repos = scan_hub(lines)
            if resumed and prep_before_resume:   # journal says prepare finished before the first resume
                job_hub += b
                how = "resumed session, prepare already done per journal: all %d at job time" % b
            else:
                unattr += b
                how = "no '[ok] prepare' marker: %d lines not attributable" % b
        det4.append("%s: %s%s%s" % (base, how, "; " + ", ".join("%s=%d" % kv for kv in sorted(per.items())) if per else "",
                                    "; repos: " + ", ".join("%s x%d" % kv for kv in repos.most_common(3)) if repos else ""))
    det4 += ["launch log unreadable or empty: %s" % p for p in unreadable]
    det4.append("HF_HUB_OFFLINE named in %d of %d engine records and %d of %d engine logs%s"
                % (env_seen, len(eng_recs), env_in_logs, len(eng_logs),
                   "" if env_seen or env_in_logs else " (the setting itself cannot be confirmed from the fetched files)"))
    if eng_hub:
        det4.append("engine logs: " + ", ".join("%s=%d" % kv for kv in sorted(eng_per.items()))
                    + "; repos: " + ", ".join("%s x%d" % kv for kv in eng_repos.most_common(3)))
    det4.append("attribution: engine logs are always job time; launch-log lines are split only by the '[ok] prepare' "
                "marker, so a Hub line cannot be tied to one job")
    total_job = eng_hub + job_hub
    st4 = "FAIL" if total_job else ("WARN" if (unattr or unreadable or not launch_logs or not eng_logs) else "PASS")
    row("4 offline mode", st4, "Hub request/retry lines at job time: %d (engine logs %d, launch logs %d); "
        "prepare stage %d; unattributed %d; launch logs given %d"
        % (total_job, eng_hub, job_hub, prep_hub, unattr, len(launch_logs)), det4)
    wd, n_read = wd_eng + wd_launch, len(launch_logs) - len(unreadable)
    row("5 watchdog", "FAIL" if wd else ("WARN" if not n_read else "PASS"),
        "[watchdog] lines: %d in %d engine logs, %d in %d launch logs%s"
        % (wd_eng, len(eng_logs), wd_launch, n_read, "" if n_read else " (no readable launch log given)"))

    # ---- 6. scheduler restart ------------------------------------------------------------
    sessions = run_json.get("sessions")
    times = [(num(e.get("t_start")), e.get("event")) for e in journal if num(e.get("t_start"))]
    gaps = sorted(((b[0] - a[0], a[1], b[1]) for a, b in zip(times, times[1:])), reverse=True)[:3]
    restarted = bool(resumes) or (isinstance(sessions, int) and sessions > 1)
    after = 0
    if resumes:
        idx = max(i for i, e in enumerate(journal) if e.get("event") == "resume")
        after = sum(1 for e in journal[idx:] if e.get("event") == "job_ok")
    continued = bool(ends) and (after > 0 or not resumes)
    det = ["journal gap %.0f s between %s and %s" % g for g in gaps if g[0] >= 300]
    det += ["%s: %s" % (e.get("event"), {k: v for k, v in e.items() if k not in ("event", "seed", "smoke", "smoke_k")})
            for e in journal if e.get("event") in ("halt", "session_interrupted", "resume", "orphans_reaped")]
    if not journal and sessions is None:
        row("6 scheduler restart", "WARN", "neither run.json sessions nor the journal is readable")
    else:
        st = "PASS" if not restarted else ("FAIL" if not continued else ("WARN" if ev("halt") else "PASS"))
        row("6 scheduler restart", st,
            "sessions=%s resume_events=%d session_interrupted=%d halts=%d; launch logs: %s; restart happened=%s; "
            "continued after it=%s (%d job_ok after last resume, run_end %s)"
            % (sessions, len(resumes), len(ev("session_interrupted")), len(ev("halt")),
               ", ".join("%s=%d" % kv for kv in sorted(restart_words.items())) or "none given",
               "yes" if restarted else "no", ("yes" if continued else "no") if restarted else "n/a",
               after, "present" if ends else "absent"), det)

    # ---- 7. job durations per function ---------------------------------------------------
    fn_of, open_sub, wall_ok, wall_fail = {}, {}, defaultdict(list), defaultdict(list)
    for e in journal:
        k, j, t = e.get("event"), e.get("job"), num(e.get("t_start"))
        if k == "job_submit":
            fn_of[j] = e.get("function") or fn_of.get(j)
            open_sub[j] = t        # a resubmit replaces an attempt that a dead session left open
        elif k in ("job_ok", "job_retry") and open_sub.get(j) is not None and t is not None:
            (wall_ok if k == "job_ok" else wall_fail)[fn_of.get(j)].append((t - open_sub.pop(j), j))
    exec_d = defaultdict(list)
    for j, scs in job_sc.items():
        fn = fn_of.get(j) or (plan_jobs.get(j) or {}).get("function") or "unknown"
        for s in scs:
            if num(s.get("t_start")) and num(s.get("t_end")):
                exec_d[fn].append((s["t_end"] - s["t_start"], j))
    det, worst = [], (0, None, None)
    for fn in sorted(set(exec_d) | set(wall_ok) | set(wall_fail), key=str):
        e, w, f = (max(d[fn]) if d.get(fn) else None for d in (exec_d, wall_ok, wall_fail))
        judged = max([x for x in (e if e else w, f) if x], default=(0, None))   # run time if known, else wall
        worst = max(worst, (judged[0], judged[1], fn))
        det.append("%-14s n=%-3d longest run %s; submit-to-ok %s; failed attempt %s%s"
                   % (fn, len(exec_d.get(fn, [])), "%.0f s (%s)" % e if e else "n/a", "%.0f s" % w[0] if w else "n/a",
                      "%.0f s (%s)" % f if f else "none",
                      "  <-- FAIL" if judged[0] > FAIL_S else ("  <-- WARN" if judged[0] > WARN_S else "")))
    if not det:
        row("7 job durations", "WARN", "no job_submit/job_ok pairs and no sidecar t_start/t_end found")
    else:
        row("7 job durations", "FAIL" if worst[0] > FAIL_S else ("WARN" if worst[0] > WARN_S else "PASS"),
            "longest %.0f s (%s, %s); warn > %d s, fail > %d s; judged on sidecar run time, and on "
            "submit-to-retry time for failed attempts" % (worst[0], worst[1], worst[2], WARN_S, FAIL_S), det)

    # ---- 8. tool-call rate ---------------------------------------------------------------
    stratum, sub = {}, {}
    for r in jlines(P("workload", "requests.jsonl")):
        stratum[r.get("request_id")], sub[r.get("request_id")] = r.get("stratum"), r.get("sub")
    parts, low, problems = [], False, []
    for arm in ("main", "main_real"):
        called = defaultdict(bool)
        files = [f for f in ls(P("raw", arm)) if f.endswith(".outputs.jsonl")]
        for f in files:
            for r in jlines(P("raw", arm, f)):
                called[r.get("request_id")] |= r.get("tool_called") is True
        if not files:
            problems.append("raw/%s has no outputs files" % arm)
            continue
        by = defaultdict(list)
        for rid, c in called.items():
            if str(stratum.get(rid, "")).startswith("tool"):
                by[stratum[rid]].append(c)
        if not by:
            problems.append("%s: no tool-stratum requests identifiable" % arm)
        for st in sorted(by):
            rate = sum(by[st]) / len(by[st])
            low |= rate < MIN_TOOL_RATE
            parts.append("%s/%s %d/%d=%.2f" % (arm, st, sum(by[st]), len(by[st]), rate))
    if not stratum:
        problems.append("workload/requests.jsonl unreadable, strata unknown")
    row("8 tool-call rate", "FAIL" if low else ("WARN" if problems else "PASS"),
        ("; ".join(parts) or "no rates computed") + " (floor %.1f)" % MIN_TOOL_RATE, problems)

    # ---- 9. analysis text ----------------------------------------------------------------
    alines = list(text_lines(P("scores", "analyse_lineage.txt")))
    if not alines:
        row("9 analysis lines", "FAIL", "scores/analyse_lineage.txt missing or empty, so the P0 gate cannot be confirmed")
    else:
        pick = []
        for i, l in enumerate(alines, 1):
            p5b_verdict = l.startswith("P5b") and " against " not in l
            if (re.match(r"(P0 gate|c_det =|c_real =|P1 headline|P6)", l) or p5b_verdict
                    or (l.startswith("P0") and re.search(r"c_(det|real) =", l))
                    or re.search(r"order control|seqref|nopc", l, re.I)):
                pick.append("L%d: %s%s" % (i, l[:700], " ...[+%d chars]" % (len(l) - 700) if len(l) > 700 else ""))
        gate = any("P0 gate passed" in l for l in alines)
        row("9 analysis lines", "PASS" if gate else "FAIL",
            "'P0 gate passed' %s; %d lines extracted" % ("present" if gate else "ABSENT", len(pick)), pick)

    # ---- 10. clock requests at tier t0u (informational) ----------------------------------
    parts = []
    for arm in ("main", "main_real"):
        try:
            with open(P("scores", arm + ".csv"), newline="", encoding="utf-8", errors="replace") as f:
                rows = [r for r in csv.DictReader(f) if r.get("tier") == "t0u"
                        and "clock" in (r.get("sub"), r.get("tool_kind"))]
            if rows:
                parts.append("%s: %d of %d clock requests OR-exact at t0u (scores/%s.csv)"
                             % (arm, sum(r.get("or_exact") == "1" for r in rows), len(rows), arm))
                continue
        except OSError:
            pass
        # fallback: compare the last call's output hash in replay/<arm>/t0u with the capture
        last = lambda rows, out: [out.__setitem__(r.get("request_id"), r) for r in rows
                                  if sub.get(r.get("request_id")) == "clock" and
                                  (r.get("call_index") or 0) >= (out.get(r.get("request_id"), {}).get("call_index") or 0)]
        cap, rep = {}, {}
        for f in ls(P("raw", arm)):
            if f.endswith(".outputs.jsonl"):
                last(jlines(P("raw", arm, f)), cap)
        for f in ls(P("replay", arm, "t0u")):
            if f.endswith(".jsonl"):
                last(jlines(P("replay", arm, "t0u", f)), rep)
        if rep:
            hit = sum(1 for k, r in rep.items() if k in cap and r.get("output_sha256") == cap[k].get("output_sha256"))
            parts.append("%s: %d of %d clock requests hash-equal at t0u (replay files)" % (arm, hit, len(rep)))
        else:
            parts.append("%s: clock replay rows not identifiable" % arm)
    row("10 clock at t0u", "INFO", "; ".join(parts))

    # ---- 11. duplicate work --------------------------------------------------------------
    n_files = dup_a = overlap = multi = 0
    det = []
    for arm in ls(P("raw")):
        for f in ls(P("raw", arm)):
            if not f.endswith(".outputs.jsonl"):
                continue
            n_files += 1
            by_req, win = defaultdict(set), {}
            for r in jlines(P("raw", arm, f)):
                t = r.get("task_id")
                by_req[r.get("request_id")].add(t)
                a, b = num(r.get("t_start")), num(r.get("t_end"))
                if a is not None and b is not None:
                    lo, hi = win.get(t, (a, b))
                    win[t] = (min(lo, a), max(hi, b))
            multi += len(win) > 1
            if arm.startswith(("p0", "consistency")) and ".A." in f:
                d = sum(1 for ts in by_req.values() if len(ts) > 1)
                dup_a += d
                det += ["raw/%s/%s: %d request_ids written by more than one task" % (arm, f, d)] if d else []
            ws = sorted(win.items(), key=lambda kv: kv[1])
            for (t1, w1), (t2, w2) in zip(ws, ws[1:]):
                if w2[0] < w1[1]:
                    overlap += 1
                    det.append("raw/%s/%s: tasks %s and %s overlap by %.0f s" % (arm, f, t1, t2, w1[1] - w2[0]))
    if not n_files:
        row("11 duplicate work", "WARN", "no raw/*/*.outputs.jsonl files found")
    else:
        row("11 duplicate work", "FAIL" if (dup_a or overlap) else "PASS",
            "%d raw outputs files; P0 group A request_ids with more than one task_id: %d; shards with overlapping "
            "writers: %d; shards written by several tasks one after another (retry or resume): %d"
            % (n_files, dup_a, overlap, multi - overlap), det)

    # ---- 12. volume scale ----------------------------------------------------------------
    n = size = skipped = 0
    stack, seen = [(run, 0)], set()
    while stack:
        d, depth = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
                if e.is_dir(follow_symlinks=False):
                    in_erase = os.path.basename(d).startswith("erase_") and depth == 1
                    if in_erase or depth >= 12 or (st.st_dev, st.st_ino) in seen:
                        skipped += 1          # erase_*: top level only; also guards against loops
                    else:
                        if st.st_ino:
                            seen.add((st.st_dev, st.st_ino))
                        stack.append((e.path, depth + 1))
                else:                          # regular files and links (links are never followed)
                    n += 1
                    size += st.st_size
            except OSError:
                continue
    row("12 volume scale", "INFO", "%d files, %d bytes (%.1f MiB); %d subdirectories not entered "
        "(inside erase_* or loop guard), only top-level files counted there" % (n, size, size / 2 ** 20, skipped))
    return report(run)


def report(run):
    print("Acceptance check of %s" % os.path.abspath(run))
    print("-" * 100)
    for name, status, summary, details in ROWS:
        print("%-22s %-5s %s" % (name, status, summary))
        for d in details:
            print("%s- %s" % (" " * 29, d))
    c = Counter(s for _, s, _, _ in ROWS)
    print("-" * 100)
    verdict = "REJECT" if c["FAIL"] else "ACCEPT"
    print("OVERALL: %s  (PASS %d, WARN %d, FAIL %d, INFO %d)" % (verdict, c["PASS"], c["WARN"], c["FAIL"], c["INFO"]))
    return 1 if c["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
