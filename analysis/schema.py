"""Column names of the result CSVs (DESIGN.md section 4). Names only; no logic.

scores/<arm>.csv          one row per request per replay tier
scores/p0_<arm>.csv       one row per request (P0 pairs)
scores/bytes_<arm>.csv    one row per request per tier (record and content bytes)
"""

SCORE_COLUMNS = [
    "request_id", "arm", "tier", "capture_arm", "model_alias", "stratum", "sub", "tenant", "user_id", "in_s1000",
    "status",                       # ok | unavailable | not_generated | pr_partial (replay)
    "pr",                           # 1 if every rebuilt prompt digest equals the capture digest (ground truth)
    "pr_record",                    # same, against the digests the record itself carries (blank when it has none)
    "or_exact",                     # final model output byte-equal after normalisation (section 4)
    "or_delivered",                 # delivered (post-guardrail) output byte-equal after normalisation
    "guardrail_match",              # guardrail decision of every call equal
    "cos",                          # cosine of capture vs replay final outputs (embedder named in score_meta.json)
    "edit_sim",                     # 1 - Levenshtein(chars) / max(len)
    "first_failing_element",        # first element in assembly order whose rebuilt value differs; blank if none
    "regen_token_share",            # share of capture prompt words in messages the record rebuilt exactly
    "decision_path_completeness",   # share of ground-truth decision-path steps present in this tier's record
    "or_failure_attribution",       # OR failure with PR 1: model | hardware | engine_condition | unattributed
    "n_calls_capture", "n_calls_replay", "tool_called_capture",
    "tool_kind",                    # calculator | versioned_lookup | live_lookup | clock | blank (no tool call at capture)
    "finish_reason_capture", "finish_reason_replay",
    "capped",                       # capture's final call stopped on the 256-token cap (finish_reason length)
    "guardrail_decision",           # capture's final guardrail decision
    "model_floated",                # replay model differs from the capture model (F-model, deployer-alone)
    "gpu_class_capture", "gpu_class_replay", "engine_layout_capture", "engine_layout_replay",
    "shared_replay_from",           # arm id whose replay output this row reuses; blank if generated here
    "shared_from",                  # same, as arm/tier
    "paired_pr_equal",              # P3 generation arms: rebuilt prompts equal to the pre-erasure replay's
    "paired_or_equal",              # P3 generation arms: final output equal to the pre-erasure replay's
    "capture_task_id", "replay_task_id", "generated_by_task",
    "missing",
]

# Written to scores/<arm>.meta.json.
SCORE_LABELS = {
    "decision_path_completeness": "by construction: the record is derived from the same spans as the ground truth",
    "regen_token_share": "word-count based: whitespace-separated words of messages rebuilt exactly",
}

# scores/order_control_<arm>.csv (A12 D1), one row per request present in both sets
ORDER_CONTROL_COLUMNS = [
    "request_id", "arm",            # the R-conc replay arm (r_conc, r_conc_real)
    "tier",                         # the replay tier compared (t1)
    "reference_arm",                # the one-at-a-time capture arm of the same model (seqref, seqref_real)
    "stratum",
    "prompt_equal",                 # first-call prompt digest of the reference capture equals the replay's
    "output_equal",                 # first-call model output equal after normalisation (as OR-exact)
    "capture_task_id",              # container of the reference capture
    "replay_task_id",               # container of the R-conc replay
]

P0_COLUMNS = ["request_id", "arm", "stratum", "a1_a2", "a1_a3", "a2_a3", "a1_b1", "a1_c1", "b1_c1",
              "task_a", "task_b", "task_c"]

BYTES_COLUMNS = [   # content_* count each distinct blob of a record once
    "request_id", "arm", "tier", "stratum", "tenant",
    "record_bytes",                 # canonical JSON (sorted keys, no spaces, UTF-8) byte length
    "otlp_proto_bytes",             # the record as the Go processor emits it, OTLP-protobuf ExportTraceServiceRequest
                                    # (includes trace and span ids, scope and service.name; A10 D7); blank when the
                                    # Go binary did not run or its record differs from the reference record
    "record_free_text_bytes", "record_ident_num_bytes",
    "content_refs", "content_plain_bytes", "content_blob_bytes",
    "content_free_text_bytes", "content_ident_num_bytes",
]
