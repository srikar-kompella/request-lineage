"""Pins, thresholds and fixed names. Every value quotes its source section.

Thresholds are read from here by the analysis and the validator (DESIGN.md
invariant 7). Do not change a value without a dated pre-registration amendment.
"""

# ---------------------------------------------------------------- pins (PREREGISTRATION section 1, 3; A7)
VLLM_VERSION = "0.33.0"
MODELS = {
    # key: (repo, revision, extra request kwargs)
    "qwen2.5-1.5b": ("Qwen/Qwen2.5-1.5B-Instruct", "989aa7980e4cf806f80c7fef2b1adb7bc71aa306", {}),
    "qwen2.5-7b": ("Qwen/Qwen2.5-7B-Instruct", "a09a35458c702b33eeacc393d103063234e8bc28", {}),
    # Floating replacement for M-det, thinking disabled (section 1).
    "qwen3-1.7b": ("Qwen/Qwen3-1.7B", "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e",
                   {"chat_template_kwargs": {"enable_thinking": False}}),
}
MODEL_ALIASES_AT_CAPTURE = {"det": "qwen2.5-1.5b", "real": "qwen2.5-7b"}
MODEL_ALIAS_FLOAT = {"det": "qwen3-1.7b"}  # F-model (section 4, P5)

DATASETS = {
    "oasst1": ("OpenAssistant/oasst1", "fdf72ae0827c1cda404aff25b6603abec9e3399b"),
    "nq": ("BeIR/nq", "b7253e6c379163d024ddb1d6948152a91a2e3b46"),
    # Pinned on 2026-11-14 (amendment A8 (1)).
    "nq_qrels": ("BeIR/nq-qrels", "519acd4e48bb3e5da22b2b888ce36c614f4f2bc9"),
}
EMBEDDER_RETRIEVAL = ("BAAI/bge-small-en-v1.5", "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a")
EMBEDDER_SCORING = ("BAAI/bge-base-en-v1.5", "a5beb1e3e68b9ab74eb54cfd186867f64f240e1a")
GENAI_REGISTRY_COMMIT = "e6658f14"

# ---------------------------------------------------------------- decoding (section 1)
MAX_TOKENS = 256
GREEDY = {"temperature": 0.0, "top_p": 1.0}
R_SEED = {"temperature": 0.7, "top_p": 1.0}  # P5b R-seed
ENGINE_SEED = 0

# ---------------------------------------------------------------- engine layouts (A5, A7)
# a: default mode, one request in flight. c: VLLM_BATCH_INVARIANT=1, 16 in flight.
# d: default mode, 16 in flight (R-conc capture only, A7 decision 3).
LAYOUTS = {
    "a": {"batch_invariant": False, "in_flight": 1},
    "c": {"batch_invariant": True, "in_flight": 16},
    "c1": {"batch_invariant": True, "in_flight": 1},   # R-seed: layout c engine, one in flight
    "d": {"batch_invariant": False, "in_flight": 16},
}
# Driver setting, not a rule: the one-at-a-time arms (r_seed, seqref, seqref_real) read the
# subset "s1000q", the same S1000 request set split into this many shards, so that their shards run
# in parallel containers in the main run.
ONE_AT_A_TIME_SHARDS = 4
MAIN_LAYOUT = "c"
MAIN_GPU_CLASS = "H100"     # A7 decision 1
HARDWARE_FLOAT_GPU = "L4"   # A7 decision 2

# ---------------------------------------------------------------- workload (section 3, A5)
N_MAIN = 4000
STRATA = {"plain": 1600, "retrieval": 1200, "tool_derivable": 400, "tool_live": 400, "guardrail": 400}
SUBSTRATA = {"tool_derivable": ["calculator", "catalog_lookup"], "tool_live": ["stock_lookup", "clock"]}
S1000 = {"plain": 400, "retrieval": 300, "tool_derivable": 100, "tool_live": 100, "guardrail": 100}
P0_N = {"det": 500, "real": 500}   # section 4 P0; A7 decision 4 restores 500 for M-real
USERS_PER_TENANT = 200
TENANTS = ["A", "B"]
CORPUS_SLICE = 100_000
TOP_K = 3
LIVE_MUTATION_FRACTION = 0.30      # section 2
CORPUS_DRIFT = {"e05": 0.05, "e10": 0.10, "e20": 0.20}   # P5 F-corpus
CORPUS_DELETE_FRACTION = 0.02
F_CORPUS_LEVEL = "e10"
TEMPLATE_V2_SENTENCE = "Answer in at most three sentences."
P6_MUTATIONS = 1000
MERKLE_EVERY = 1000

# ---------------------------------------------------------------- thresholds (section 4)
P0_C_DET_MIN = 0.99          # P0: c_det < 0.99 voids every M-det result
P0_C_REAL_MIN = 0.90         # P0: c_real < 0.90 -> M-real on OR-sem only
P1_FACTOR = 0.9              # P1 and P5b: OR-exact >= 0.9 x c_det
P1_DECOMP_TOLERANCE = 0.02   # P1 decomposition check, 2 points
P2_T0_MEAN_MAX_BYTES = 4096  # P2: T0 mean at most 4 KB per request
OR_SEM_COSINE = 0.90         # section 4 OR-sem
T1_C_DIFF_FLAG = 0.02        # A10 (D4): T1 measured OR-exact against c from P0, a difference above 2 points is flagged
# A11 (D2): P1 on a tool stratum is judged on the requests that called a tool at capture; with fewer than
# this many such requests the stratum is "not evaluable" (no claim either way, outside the union).
P1_TOOL_MIN_CALLED = 30
OR_SEM_COSINE_ALSO = (0.80, 0.95)

# ---------------------------------------------------------------- tiers (section 2) and the P1 ladder
# Cumulative rungs add content in assembly order: rendered template variables, then retrieved
# passages, then tool results, then T1 (section 4 P1). Amendment A10 (D3): minimal content is not
# cumulative, so single-element tiers t0u+p (passages) and t0u+t (tool results) sit beside t0u+v,
# and a failing stratum's minimal content is the tested tier with the smallest mean stored bytes
# whose OR-exact reaches 0.9 x c_det.
TIER_ELEMENTS = {
    "t0": [],
    "t0u": ["user_turn"],
    "t0u+v": ["user_turn", "prompt_vars"],
    "t0u+p": ["user_turn", "passages"],
    "t0u+t": ["user_turn", "tool_result"],
    "t0u+vp": ["user_turn", "prompt_vars", "passages"],
    "t0u+vpt": ["user_turn", "prompt_vars", "passages", "tool_result"],
    "t1": "all",
    "t2": "embedded",
}
# The tiers of the minimal-content search (P1 after A10 D3): T0u, every T0u+E tier and T1.
LADDER = ["t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1"]
ALL_TIERS = ["t0", "t0u", "t0u+v", "t0u+p", "t0u+t", "t0u+vp", "t0u+vpt", "t1", "t2"]
CONTENT_ELEMENTS = ["user_turn", "prompt_vars", "passages", "tool_result", "tool_args",
                    "input_messages", "output_messages", "retrieval_query",
                    # system instructions and tool definitions of a chat span, and
                    # content a span's operation does not consume (held under t1, embedded in t2)
                    "system_instructions", "tool_definitions", "span_content"]

# Assembly order used to attribute a failure to its first differing element
# (intermediate_output, the tool call, sits before the tool result: amendment A8 (12)).
ELEMENT_ORDER = ["template", "date", "vars", "passages", "intermediate_output", "tool_result", "user_turn"]
# Elements after the prompt: an OR failure with PR 1 is attributed, in this order, to the
# model (revision differs: F-model, deployer-alone), the GPU class (F-hardware), then the engine
# condition (engine layout differs: R-conc). Column `or_failure_attribution`. A12 (D1): the label was
# `engine_batching`; it says only that capture and replay ran under different engine layouts, not
# that batching caused the difference (that is decided by the P5b attribution rule).
OR_ATTRIBUTION_ORDER = ["model", "hardware", "engine_condition"]
FULL_ELEMENT_ORDER = ELEMENT_ORDER + ["model", "gpu_class"]

# Smoke subsets: at least this many requests per stratum, and the size
# of the stratified cross-container consistency sample (PREREG section 4 P0; A6, A7 (5)).
SMOKE_MIN_PER_STRATUM = 10   # A11 (D8): at least 10 requests per stratum (was 4 under A8 (11))
CONSISTENCY_N = 100
