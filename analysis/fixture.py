"""Synthetic run directories for the analysis tests: the scorer's files only, with every rate set
by hand so that each rule can be driven into both of its branches. Not used by any real run.

    make_run(root, **overrides) -> Path of the run directory (erased copies are written beside it)

Rates are exact: within a group, the first k request ids (sorted) succeed and the rest fail.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from analysis.schema import BYTES_COLUMNS, ORDER_CONTROL_COLUMNS, P0_COLUMNS, SCORE_COLUMNS

# Tool strata hold 41 requests so that 40 called a tool at capture, above P1's minimum of 30 for a tool
# stratum (amendment A11, D2); the requests that made no call are set by the `uncalled` override.
N = {"plain": 40, "retrieval": 30, "tool_derivable": 41, "tool_live": 41, "guardrail": 20}
SUBS = {"plain": ["plain"], "retrieval": ["retrieval"], "guardrail": ["guardrail"],
        "tool_derivable": ["calculator", "catalog_lookup"], "tool_live": ["stock_lookup", "clock"]}
KIND = {"calculator": "calculator", "catalog_lookup": "versioned_lookup", "stock_lookup": "live_lookup",
        "clock": "clock"}
TIERS = ["t0", "t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1", "t2"]

DEFAULTS = {
    # main replay: share of OR-exact successes per (tier, stratum); PR equals OR-exact unless pr_rate says otherwise
    "or_rate": {("t0u", "tool_live"): 0.5, ("t0u+v", "tool_live"): 0.5, ("t0u+p", "tool_live"): 0.5,
                ("t0u+vp", "tool_live"): 0.5},
    "tier_bytes_offset": {},  # extra record bytes per tier, to drive the smallest-tier choice of P1 (A10 D3)
    "otlp_extra": 120,        # OTLP-protobuf bytes above the canonical-JSON bytes (None: no OTLP size)
    "pr_rate": {},
    "p0_det_fail": 0,        # P0 rows whose three cross-container pairs all disagree (of 100)
    "p0_real_fail": 0,
    "t0_record_bytes": 1500,
    "p3_survivor_pr_change": 0,   # surviving rows of the user condition whose PR flips after erasure
    "p6_detected": 1000,
    "r_conc_or_rate": 0.5,
    "r_conc_real_or_rate": 0.5,
    "real_or_rate": {},
    "f_model_or_rate": 0.0,
    "uncalled": {"tool_derivable": 1, "tool_live": 1},   # tool requests with no call at capture (A11 D2)
    "seqref_t1_or_rate": 1.0,        # the one-at-a-time references on T1 (A11 D5 attribution branch)
    "seqref_real_t1_or_rate": 1.0,
    # A12 (D1): the order control (share of equal first-call outputs on equal prompts) and the M-real
    # reference with prefix caching off, on T1. order_control_unequal_prompts: rows written with
    # prompt_equal 0, which the rule excludes. order_control_missing: no order-control files at all.
    "order_control_rate": 1.0,
    "order_control_real_rate": 1.0,
    "order_control_unequal_prompts": 0,
    "order_control_missing": False,
    "nopc_t1_or_rate": 1.0,
}


def _requests(uncalled=None):
    uncalled = uncalled or DEFAULTS["uncalled"]
    out = []
    i = 0
    for st, n in N.items():
        for j in range(n):
            sub = SUBS[st][j % len(SUBS[st])]
            called = st.startswith("tool") and j < n - uncalled.get(st, 0)   # the last ones make no call
            out.append({"request_id": f"r{i:05d}", "stratum": st, "sub": sub, "tenant": "AB"[i % 2],
                        "user_id": f"u{i % 7}", "tool_called": called,
                        "tool_kind": KIND[sub] if called else ""})
            i += 1
    return out


def _k(n, rate):
    return int(round(n * rate))


def _rows(reqs, arm, tier, rate_fn, pr_fn=None, capture_arm=None, model="det", extra=None):
    rows = []
    # Rates apply within a stratum and, for the tool strata, separately to the requests that called a
    # tool and to those that did not (A11 D2 judges the tool strata on the first group only).
    by_st = {}
    for r in reqs:
        by_st.setdefault((r["stratum"], r["tool_called"]), []).append(r)
    for (st, _called), rs in sorted(by_st.items(), key=lambda kv: (list(N).index(kv[0][0]), not kv[0][1])):
        rs = sorted(rs, key=lambda r: r["request_id"])
        k_or = _k(len(rs), rate_fn(st))
        k_pr = _k(len(rs), (pr_fn or rate_fn)(st))
        for idx, r in enumerate(rs):
            ok, pr = idx < k_or, idx < k_pr
            t0 = tier == "t0"
            pr_only = "@" in tier
            row = {c: "" for c in SCORE_COLUMNS}
            row.update({
                "request_id": r["request_id"], "arm": arm, "tier": tier, "capture_arm": capture_arm or arm,
                "model_alias": model, "stratum": st, "sub": r["sub"], "tenant": r["tenant"], "user_id": r["user_id"],
                "in_s1000": 1, "status": "unavailable" if t0 else "ok",
                "pr": 0 if t0 else int(pr),
                "or_exact": "" if pr_only else (0 if t0 else int(ok)),
                "or_delivered": "" if pr_only else (0 if t0 else int(ok)),
                "guardrail_match": "" if pr_only else 1,
                "cos": "" if (t0 or pr_only) else ("1.0" if ok else "0.5"),
                "edit_sim": "" if (t0 or pr_only) else ("1.0" if ok else "0.4"),
                "first_failing_element": "" if (pr and not t0) else ("user_turn" if t0 else (
                    "tool_result" if st == "tool_live" else "template")),
                "regen_token_share": 0.75 if t0 else 1.0, "decision_path_completeness": 1.0,
                "or_failure_attribution": "unattributed" if (pr and not ok and not t0 and not pr_only) else "",
                "n_calls_capture": 2 if r["tool_called"] else 1, "n_calls_replay": 2 if r["tool_called"] else 1,
                "tool_called_capture": int(r["tool_called"]), "tool_kind": r["tool_kind"],
                "finish_reason_capture": "stop", "capped": int(idx % 5 == 0), "guardrail_decision": "allow",
                "model_floated": 0, "gpu_class_capture": "H100", "gpu_class_replay": "H100",
                "engine_layout_capture": "c", "engine_layout_replay": "c",
                "capture_task_id": "cap-1", "replay_task_id": "rep-1", "missing": ""})
            if extra:
                row.update(extra(r))
            rows.append(row)
    return rows


def _write_csv(path: Path, cols, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def _p0(reqs, fail):
    rows = []
    for i, r in enumerate(reqs[:100]):
        bad = i < fail
        rows.append({"request_id": r["request_id"], "arm": "p0", "stratum": r["stratum"],
                     "a1_a2": 1, "a1_a3": 1, "a2_a3": 1, "a1_b1": int(not bad), "a1_c1": int(not bad),
                     "b1_c1": int(not bad), "task_a": "ta", "task_b": "tb", "task_c": "tc"})
    return rows


def make_run(root, **overrides) -> Path:
    cfg = {**DEFAULTS, **overrides}
    root = Path(root)
    run = root / "run"
    sc = run / "scores"
    reqs = _requests(cfg["uncalled"])
    or_rate, pr_rate = cfg["or_rate"], cfg["pr_rate"]

    def main_rate(tier):
        return lambda st: or_rate.get((tier, st), 1.0)

    def main_pr(tier):
        return lambda st: pr_rate.get((tier, st), or_rate.get((tier, st), 1.0))

    main = []
    for t in TIERS:
        main += _rows(reqs, "main", t, main_rate(t), main_pr(t))
    _write_csv(sc / "main.csv", SCORE_COLUMNS, main)
    real = []
    for t in TIERS:
        real += _rows(reqs, "main_real", t, lambda st, t=t: cfg["real_or_rate"].get((t, st), 1.0), model="real")
    _write_csv(sc / "main_real.csv", SCORE_COLUMNS, real)
    t0u_rate = main_rate("t0u")
    arms = {
        "f_model": [("t0u", lambda st: cfg["f_model_or_rate"], lambda st: 1.0)],
        "f_corpus": [("t0u", t0u_rate, None), ("t0u@e05", t0u_rate, None), ("t0u@e20", lambda st: 0.5 if st == "retrieval" else t0u_rate(st), None)],
        "f_template": [("t0u", lambda st: 0.0, None)],
        "f_all": [("t0u", lambda st: 0.0, None)],
        "f_hardware": [("t0u", lambda st: 0.5, lambda st: 1.0)],
        "f_hardware_real": [("t0u", lambda st: 0.5, lambda st: 1.0)],
        "seqref": [("t0u", t0u_rate, None), ("t1", lambda st: cfg["seqref_t1_or_rate"], None)],
        "r_conc": [("t0u", lambda st: cfg["r_conc_or_rate"], lambda st: 1.0), ("t1", lambda st: cfg["r_conc_or_rate"], lambda st: 1.0)],
        "r_conc_real": [("t0u", lambda st: cfg["r_conc_real_or_rate"], lambda st: 1.0), ("t1", lambda st: cfg["r_conc_real_or_rate"], lambda st: 1.0)],
        "r_seed": [("t0u", t0u_rate, None), ("t1", lambda st: 1.0, None)],
        "seqref_real": [("t0u", lambda st: cfg["real_or_rate"].get(("t0u", st), 1.0), None),
                        ("t1", lambda st: cfg["seqref_real_t1_or_rate"], None)],
        "seqref_real_nopc": [("t0u", lambda st: cfg["real_or_rate"].get(("t0u", st), 1.0), None),
                             ("t1", lambda st: cfg["nopc_t1_or_rate"], None)],   # A11 (D6); A12 (D1) control
        "p4": [("prov_gkeep", lambda st: 1.0, None), ("prov_gdigest", lambda st: 0.0, None),
               ("dep_gkeep", lambda st: 0.0, None), ("dep_gdigest", lambda st: 0.0, lambda st: 1.0),
               ("joint_gkeep", lambda st: 1.0, None), ("joint_gdigest", lambda st: 1.0, None)],
    }
    for arm, specs in arms.items():
        rows = []
        model = "real" if arm.endswith("_real") else "det"     # f_hardware_real, r_conc_real, seqref_real
        for tier, rf, pf in specs:
            rows += _rows(reqs, arm, tier, rf, pf, model=model)
        _write_csv(sc / f"{arm}.csv", SCORE_COLUMNS, rows)
    if not cfg["order_control_missing"]:
        for arm, ref, rate in (("r_conc", "seqref", cfg["order_control_rate"]),
                               ("r_conc_real", "seqref_real", cfg["order_control_real_rate"])):
            rs = sorted(reqs, key=lambda r: r["request_id"])
            n_bad = cfg["order_control_unequal_prompts"]
            good = rs[: len(rs) - n_bad]
            k = _k(len(good), rate)
            oc = [{"request_id": r["request_id"], "arm": arm, "tier": "t1", "reference_arm": ref,
                   "stratum": r["stratum"], "prompt_equal": int(i < len(good)),
                   "output_equal": int(i < k) if i < len(good) else 0,
                   "capture_task_id": "cap-ref", "replay_task_id": "rep-1"} for i, r in enumerate(rs)]
            _write_csv(sc / f"order_control_{arm}.csv", ORDER_CONTROL_COLUMNS, oc)
    (sc / "main.meta.json").write_text(json.dumps({"embedder": "synthetic"}) + "\n", encoding="utf-8")
    p0d, p0r = _p0(reqs, cfg["p0_det_fail"]), _p0(reqs, cfg["p0_real_fail"])
    for r in p0d:
        r["arm"] = "p0_det"
    for r in p0r:
        r["arm"] = "p0_real"
    _write_csv(sc / "p0_p0_det.csv", P0_COLUMNS, p0d)
    _write_csv(sc / "p0_p0_real.csv", P0_COLUMNS, p0r)
    # bytes
    brows = []
    for r in reqs:
        for i, t in enumerate(TIERS):
            rb = cfg["t0_record_bytes"] + 100 * i + int(r["request_id"][1:]) % 7 + cfg["tier_bytes_offset"].get(t, 0)
            cb = 0 if t in ("t0", "t2") else 50 * i
            brows.append({"request_id": r["request_id"], "arm": "main", "tier": t, "stratum": r["stratum"],
                          "tenant": r["tenant"], "record_bytes": rb + (2000 if t == "t2" else 0),
                          "otlp_proto_bytes": "" if cfg["otlp_extra"] is None else rb + (2000 if t == "t2" else 0) + cfg["otlp_extra"],
                          "record_free_text_bytes": 10 * i, "record_ident_num_bytes": 400,
                          "content_refs": 0 if cb == 0 else i, "content_plain_bytes": max(0, cb - 28),
                          "content_blob_bytes": cb, "content_free_text_bytes": cb // 2, "content_ident_num_bytes": 3})
    _write_csv(sc / "bytes_main.csv", BYTES_COLUMNS, brows)
    (sc / "go_parity_main.json").write_text(json.dumps(
        {"arm": "main", "shards": 1, "statuses": ["ok"], "status": "ok" if cfg["otlp_extra"] is not None else "binary_absent",
         "records_compared": len(brows), "mismatches": 0, "first_mismatch": None, "blobs_compared": 10,
         "blob_mismatches": 0, "notes": []}) + "\n", encoding="utf-8")
    p4b = []
    for r in reqs:
        for t in ["prov_gkeep", "prov_gdigest", "dep_gkeep", "dep_gdigest", "joint_gkeep", "joint_gdigest", "handoff"]:
            p4b.append({"request_id": r["request_id"], "arm": "p4", "tier": t, "stratum": r["stratum"],
                        "tenant": r["tenant"], "record_bytes": 480 if t == "handoff" else 1200,
                        "record_free_text_bytes": 0, "record_ident_num_bytes": 300, "content_refs": 1,
                        "content_plain_bytes": 60, "content_blob_bytes": 88, "content_free_text_bytes": 60,
                        "content_ident_num_bytes": 0})
    _write_csv(sc / "bytes_p4.csv", BYTES_COLUMNS, p4b)
    (sc / "stores_bytes.json").write_text(json.dumps({"corpus": 1000, "templates": 200, "tools": 300,
                                                      "guardrail": 40, "corpus/v1": 900}) + "\n", encoding="utf-8")
    for t in ("t0", "t0u", "t1", "t2"):
        d = run / "ledger" / "main" / t
        d.mkdir(parents=True, exist_ok=True)
        (d / "ingest_cost.json").write_text(json.dumps({"arm": "main", "tier": t, "n_appends": len(reqs),
                                                        "t_start": 100.0, "t_end": 100.5, "commitment_bytes": 32,
                                                        "merkle_every": 1000}) + "\n", encoding="utf-8")
    (run / "inject").mkdir(parents=True, exist_ok=True)
    (run / "inject" / "p6_summary.json").write_text(json.dumps(
        {"arm": "main", "tier": "t0u", "n": 1000, "detected": cfg["p6_detected"],
         "by_kind": {"payload": {"n": 500, "detected": min(500, cfg["p6_detected"])},
                     "payload+chain": {"n": 500, "detected": max(0, cfg["p6_detected"] - 500)}}}) + "\n",
        encoding="utf-8")
    # random pairs
    for arm in ("main", "main_real"):
        rp = []
        for st in N:
            for j in range(10):
                rp.append({"arm": arm, "stratum": st, "request_a": f"a{j}", "request_b": f"b{j}",
                           "cos": [0.5, 0.85, 0.92, 0.97, 0.3, 0.1, 0.2, 0.81, 0.6, 0.7][j]})
        _write_csv(sc / f"random_pairs_{arm}.csv", ["arm", "stratum", "request_a", "request_b", "cos"], rp)
    # share logs
    sh = run / "replay" / "main"
    sh.mkdir(parents=True, exist_ok=True)
    with (sh / "_000.shares.jsonl").open("w", encoding="utf-8") as fh:
        for r in reqs[:30]:
            for t in ("t0u+v", "t1"):
                fh.write(json.dumps({"from": "main/t0u", "to": f"main/{t}", "request_id": r["request_id"],
                                     "tier": t, "prompt_sha256": "x"}) + "\n")
    # erased copies
    for cond, erased_ids in (("user", [r["request_id"] for r in reqs[:5]]),
                             ("tenant", [r["request_id"] for r in reqs if r["tenant"] == "B"])):
        cp = root / f"run_erase_{cond}"
        gone = set(erased_ids)
        pre = {(r["request_id"], r["tier"]): r for r in main}
        p3 = []
        flips = cfg["p3_survivor_pr_change"] if cond == "user" else 0
        for t in ("t0", "t0u", "t1"):
            for r in reqs:
                row = dict(pre[(r["request_id"], t)], arm="p3")
                if r["request_id"] in gone:
                    row.update(pr=0, or_exact=0, status="unavailable", cos="", first_failing_element="user_turn")
                elif flips and t == "t0u" and str(row["pr"]) == "1":
                    row["pr"] = 0
                    flips -= 1
                p3.append(row)
        _write_csv(cp / "scores" / "p3.csv", SCORE_COLUMNS, p3)
        gen = []
        for r in reqs:
            if r["request_id"] in gone:
                continue
            row = dict(pre[(r["request_id"], "t0u")], arm=f"p3_{cond}", paired_pr_equal=1, paired_or_equal=1)
            gen.append(row)
        _write_csv(cp / "scores" / f"p3_{cond}.csv", SCORE_COLUMNS, gen)
        per_tier = {t: {"records_touched": len(gone), "records_redacted": len(gone) if cond == "user" else 0,
                        "records_removed": 0, "record_bytes_removed": 10 * len(gone) if cond == "user" else 0,
                        "content_refs": len(gone), "content_bytes_removed": 50 * len(gone),
                        "content_bytes_kept_shared": 0,
                        "record_content_bytes_readable_after": 999 if (cond == "tenant" and t == "t2") else 0}
                    for t in TIERS}
        er = {"condition": cond, "key_destroyed": cond == "tenant", "n_requests": len(gone),
              "n_requests_in_arm": len(gone), "request_ids": sorted(gone), "t_start": 5.0, "t_end": 5.25,
              "ledgers": {"t0/A": {"verify_ok": True}, "t0/B": {"verify_ok": True}},
              "per_tier": per_tier, "other_arms": {"blobs_removed": 1, "content_bytes_removed": 77},
              "readability_after": {"sampled": 10, "statuses": {"no_key": 10}} if cond == "tenant" else None,
              "unique_blob_bytes_deleted": 123, "scope": cond,
              "phases": {"scan_surviving_refs": {"t_start": 5.0, "t_end": 5.1},
                         "records_and_content": {"t_start": 5.1, "t_end": 5.2},
                         "ledger_tombstones": {"t_start": 5.2, "t_end": 5.25}}}
        (cp / "erasure.json").write_text(json.dumps(er) + "\n", encoding="utf-8")
    return run
