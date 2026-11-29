"""The arm table (after amendments A5 and A7).

Capture arms run the shim and gateway against an engine. Replay arms read the
records of one capture arm and rebuild prompts. Every arm names the rule or
reported quantity it serves (DESIGN.md invariant 6).
"""
from __future__ import annotations

from common.constants import ALL_TIERS, GREEDY, HARDWARE_FLOAT_GPU, LAYOUTS, MAIN_GPU_CLASS, MAIN_LAYOUT as L, R_SEED

P4_VARIANTS = ["prov_gkeep", "prov_gdigest", "dep_gkeep", "dep_gdigest", "joint_gkeep", "joint_gdigest"]

CAPTURE_ARMS: dict[str, dict] = {
    "main":        {"model": "det",  "subset": "all",     "layout": L,    "decoding": GREEDY, "gpu": MAIN_GPU_CLASS, "rule": "P1, P2, P3, P6"},
    "main_real":   {"model": "real", "subset": "s1000",   "layout": L,    "decoding": GREEDY, "gpu": MAIN_GPU_CLASS, "rule": "M-real"},
    "r_conc":      {"model": "det",  "subset": "s1000",   "layout": "d",  "decoding": GREEDY, "gpu": MAIN_GPU_CLASS, "rule": "P5b R-conc"},
    "r_conc_real": {"model": "real", "subset": "s1000",   "layout": "d",  "decoding": GREEDY, "gpu": MAIN_GPU_CLASS, "rule": "P5b R-conc (A7 decision 3)"},
    "r_seed":      {"model": "det",  "subset": "s1000q",  "layout": "c1", "decoding": R_SEED, "gpu": MAIN_GPU_CLASS, "rule": "P5b R-seed"},
    "seqref":      {"model": "det",  "subset": "s1000q",  "layout": "a",  "decoding": GREEDY, "gpu": MAIN_GPU_CLASS, "rule": "A5 (2) sequential reference"},
    # A10 (D2): the M-real sequential reference for P5b (layout a capture); its replay shares r_conc_real's
    # replay, which is default mode one request at a time.
    "seqref_real": {"model": "real", "subset": "s1000q",  "layout": "a",  "decoding": GREEDY, "gpu": MAIN_GPU_CLASS, "rule": "P5b sequential reference, M-real (A10 D2)"},
    # A11 (D6): as seqref_real (layout a, M-real, S1000) with the engine's prefix caching disabled; reported
    # next to seqref_real. A12 (D1): no longer without a rule; it is the cache-state control of P5b's
    # attribution for M-real.
    "seqref_real_nopc": {"model": "real", "subset": "s1000q", "layout": "a", "decoding": GREEDY, "gpu": MAIN_GPU_CLASS,
                         "rule": "P5b cache-state control, M-real (A12 D1; the A11 D6 arm, prefix caching off)",
                         "engine_flags": {"prefix_caching": False}},
    "p0_det":      {"model": "det",  "subset": "p0_det",  "layout": L,    "decoding": GREEDY, "gpu": MAIN_GPU_CLASS, "rule": "P0", "p0": True},
    "p0_real":     {"model": "real", "subset": "p0_real", "layout": L,    "decoding": GREEDY, "gpu": MAIN_GPU_CLASS, "rule": "P0", "p0": True},
    # Smoke runs only: the 100-request cross-container consistency check of PREREG
    # section 4 P0 and A7 (5). Not a result of the paper.
    "consistency_det":  {"model": "det",  "subset": "consistency", "layout": L, "decoding": GREEDY, "gpu": MAIN_GPU_CLASS,
                         "rule": "P0 smoke consistency check (not a result)", "p0": True, "smoke_only": True},
    "consistency_real": {"model": "real", "subset": "consistency", "layout": L, "decoding": GREEDY, "gpu": MAIN_GPU_CLASS,
                         "rule": "P0 smoke consistency check (not a result)", "p0": True, "smoke_only": True},
}

# "s1000q" is S1000 split into ONE_AT_A_TIME_SHARDS shards (common/constants.py): the
# one-at-a-time arms r_seed, seqref and seqref_real run their shards in parallel containers.
# float: elements whose alias is resolved at replay time instead of the recorded version.
REPLAY_ARMS: dict[str, dict] = {
    "main":            {"capture": "main",        "subset": "all",   "tiers": ALL_TIERS, "layout": L,    "gpu": MAIN_GPU_CLASS, "float": [], "rule": "P1 (ladder), P2"},
    "main_real":       {"capture": "main_real",   "subset": "s1000", "tiers": ALL_TIERS, "layout": L,    "gpu": MAIN_GPU_CLASS, "float": [], "rule": "M-real"},
    "f_model":         {"capture": "main",        "subset": "s1000", "tiers": ["t0u"],   "layout": L,    "gpu": MAIN_GPU_CLASS, "float": ["model"], "rule": "P5 F-model"},
    "f_corpus":        {"capture": "main",        "subset": "s1000", "tiers": ["t0u"],   "layout": L,    "gpu": MAIN_GPU_CLASS, "float": ["corpus"], "rule": "P5 F-corpus",
                        "pr_only_corpus_levels": ["e05", "e20"]},
    "f_template":      {"capture": "main",        "subset": "s1000", "tiers": ["t0u"],   "layout": L,    "gpu": MAIN_GPU_CLASS, "float": ["template"], "rule": "P5 F-template"},
    "f_all":           {"capture": "main",        "subset": "s1000", "tiers": ["t0u"],   "layout": L,    "gpu": MAIN_GPU_CLASS, "float": ["model", "corpus", "template"], "rule": "P5 F-all"},
    "f_hardware":      {"capture": "main",        "subset": "s1000", "tiers": ["t0u"],   "layout": L,    "gpu": HARDWARE_FLOAT_GPU, "float": [], "rule": "P5 F-hardware (A7 decision 2)"},
    "f_hardware_real": {"capture": "main_real",   "subset": "s1000", "tiers": ["t0u"],   "layout": L,    "gpu": HARDWARE_FLOAT_GPU, "float": [], "rule": "P5 F-hardware (A7 decision 2)"},
    "r_conc":          {"capture": "r_conc",      "subset": "s1000", "tiers": ["t0u", "t1"], "layout": "a",  "gpu": MAIN_GPU_CLASS, "float": [], "rule": "P5b R-conc"},
    "r_conc_real":     {"capture": "r_conc_real", "subset": "s1000", "tiers": ["t0u", "t1"], "layout": "a",  "gpu": MAIN_GPU_CLASS, "float": [], "rule": "P5b R-conc"},
    "r_seed":          {"capture": "r_seed",      "subset": "s1000q", "tiers": ["t0u", "t1"], "layout": "c1", "gpu": MAIN_GPU_CLASS, "float": [], "rule": "P5b R-seed"},
    "seqref":          {"capture": "seqref",      "subset": "s1000q", "tiers": ["t0u", "t1"], "layout": "a",  "gpu": MAIN_GPU_CLASS, "float": [], "rule": "A5 (2) sequential reference"},
    "seqref_real":     {"capture": "seqref_real", "subset": "s1000q", "tiers": ["t0u", "t1"], "layout": "a",  "gpu": MAIN_GPU_CLASS, "float": [], "rule": "P5b sequential reference, M-real (A10 D2)"},
    "seqref_real_nopc": {"capture": "seqref_real_nopc", "subset": "s1000q", "tiers": ["t0u", "t1"], "layout": "a", "gpu": MAIN_GPU_CLASS, "float": [],
                         "rule": "P5b cache-state control, M-real (A12 D1; the A11 D6 arm, prefix caching off)",
                         "engine_flags": {"prefix_caching": False}},
    "p4":              {"capture": "main",        "subset": "s1000", "tiers": P4_VARIANTS, "layout": L, "gpu": MAIN_GPU_CLASS, "float": [], "rule": "P4",
                        "records": "p4"},
    # CPU pass on an erased copy of the run, share-only (P3); run once per erasure condition.
    "p3":              {"capture": "main",        "subset": "all",   "tiers": ["t0", "t0u", "t1"], "layout": L, "gpu": MAIN_GPU_CLASS, "float": [], "rule": "P3",
                        "cpu_only": True},
    # P3 on the generation path: surviving S1000 requests of an erased copy, replayed
    # with real generation at T0u, scored paired against the pre-erasure main T0u replay.
    "p3_user":         {"capture": "main",        "subset": "s1000", "tiers": ["t0u"], "layout": L, "gpu": MAIN_GPU_CLASS, "float": [], "rule": "P3 (generation path)",
                        "survivors_of": "user", "paired_with": ["main", "t0u"]},
    "p3_tenant":       {"capture": "main",        "subset": "s1000", "tiers": ["t0u"], "layout": L, "gpu": MAIN_GPU_CLASS, "float": [], "rule": "P3 (generation path)",
                        "survivors_of": "tenant", "paired_with": ["main", "t0u"]},
}

# Replay order inside stage 2 (A3 priority), and the earlier arms each may share replays with (A4 (1)).
REPLAY_ORDER = ["main", "main_real", "f_model", "f_corpus", "f_template", "f_all", "f_hardware",
                "f_hardware_real", "seqref", "r_conc", "r_conc_real", "seqref_real", "seqref_real_nopc", "r_seed", "p4"]
# Amendment A11 (D3): default-mode arms are isolated. Each default-mode arm (layout a or d) has its own replay,
# one request at a time, in capture order, and never shares with another arm: the shares r_conc <- seqref
# (A8 (9)) and seqref_real <- r_conc_real (A10 (2)) are withdrawn. Batch-invariant arms keep their sharing.
SHARE_FROM = {
    "f_corpus": ["main"],          # unedited passages: same prompt as pins honoured
    "p4": ["main", "f_model"],     # joint G-digest = main t0u; joint/provider G-keep = main t1; deployer G-digest = f_model
    "p3": ["main"],                # survivors reuse their own pre-erasure replay; erased requests cannot be rebuilt
}


def default_mode(layout: str) -> bool:
    """A11 (D3): layouts a and d serve without batch-invariant mode."""
    return not LAYOUTS[layout]["batch_invariant"]


def engine_flags(cfg: dict) -> dict:
    """Engine options of an arm beyond its layout (A11 D6: {"prefix_caching": False})."""
    return dict(cfg.get("engine_flags") or {})


# Arms whose records get a byte table (scores/bytes_<arm>.csv) and arms whose capture outputs get
# the OR-sem random-pair baseline (scores/random_pairs_<arm>.csv). One list for run_local.py and
# the Modal score stage.
BYTE_TABLE_ARMS = ["main", "main_real", "p4"]
RANDOM_PAIR_ARMS = ["main", "main_real"]


# A12 (D1): the order control of P5b. For each R-conc replay arm, the one-at-a-time capture arm of the
# same model whose first-call outputs are compared with the R-conc replay's (scores/order_control_<arm>.csv,
# analysis.score.order_control), and the cache-state control arm where one exists (M-real only).
ORDER_CONTROL = {"r_conc": "seqref", "r_conc_real": "seqref_real"}
CACHE_CONTROL = {"r_conc_real": "seqref_real_nopc"}
ORDER_CONTROL_TIER = "t1"


def replay_model_alias(arm: str) -> str:
    return CAPTURE_ARMS[REPLAY_ARMS[arm]["capture"]]["model"]
