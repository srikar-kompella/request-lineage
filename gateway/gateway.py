"""Provider-side gateway: model call, output guardrail, GenAI-convention span.

A production gateway would forward requests to the engine and meter tenants; here
budgets are off (PREREGISTRATION section 1), and the gateway runs in-process with
the shim. The shim passes lineage identifiers as request metadata (a dict). The
gateway sees the assembled body, routing, decoding and timing, applies the pinned
guardrail to every model output, and emits one span per model call.

Every gen_ai.* name used here is in genai_registry_e6658f14.yaml. lineage.* names
are listed with tier and personal-data class in processor/PROFILE.md.
"""
from __future__ import annotations

from common.constants import LAYOUTS, MAX_TOKENS
from common.util import prompt_sha256, sha256_hex, wall_time
from gateway import guardrail
from shim.assemble import to_genai_messages


class Gateway:
    def __init__(self, engine, model: dict, decoding: dict, layout: str, gpu_class: str, driver: str,
                 ruleset: dict, task_id: str, max_tokens: int = MAX_TOKENS):
        self.engine = engine
        self.model = model                 # {"repo", "revision", "kwargs", "key"}
        self.decoding = dict(decoding)     # {"temperature", "top_p"}
        self.layout = layout
        self.gpu_class = gpu_class
        self.driver = driver
        self.ruleset = ruleset
        self.task_id = task_id
        self.max_tokens = max_tokens

    @property
    def model_id(self) -> str:
        return f"{self.model['repo']}@{self.model['revision']}"

    def generate(self, messages: list[dict], seed: int) -> dict:
        """Engine call plus guardrail, no span. Used by capture and by P0."""
        t0 = wall_time()
        r = self.engine.chat(self.model_id, messages, self.decoding["temperature"], self.decoding["top_p"],
                             seed, self.max_tokens, **self.model.get("kwargs", {}))
        t1 = wall_time()
        decision, delivered, fired = guardrail.apply(self.ruleset, r["text"])
        return dict(r, delivered_text=delivered, guardrail_decision=decision, guardrail_fired=fired,
                    prompt_sha256=prompt_sha256(messages), output_sha256=sha256_hex(r["text"]),
                    t_start=t0, t_end=t1)

    def call(self, messages: list[dict], meta: dict, origins: list[str], seed: int, ts_ms: int) -> tuple[dict, dict]:
        r = self.generate(messages, seed)
        attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": self.model["repo"],
            "gen_ai.response.model": self.model["repo"],
            "gen_ai.request.temperature": float(self.decoding["temperature"]),
            "gen_ai.request.top_p": float(self.decoding["top_p"]),
            "gen_ai.request.seed": int(seed),
            "gen_ai.request.max_tokens": int(self.max_tokens),
            "gen_ai.response.finish_reasons": [r["finish_reason"]],
            "gen_ai.usage.input_tokens": int(r["prompt_tokens"]),
            "gen_ai.usage.output_tokens": int(r["completion_tokens"]),
            "gen_ai.input.messages": to_genai_messages(messages),
            "gen_ai.output.messages": [{"role": "assistant", "finish_reason": r["finish_reason"],
                                        "parts": [{"type": "text", "content": r["text"]}]}],
            "lineage.model.revision": self.model["revision"],
            "lineage.hardware.gpu_class": self.gpu_class,
            "lineage.hardware.driver": self.driver,
            "lineage.engine.layout": self.layout,
            "lineage.engine.batch_invariant": bool(LAYOUTS[self.layout]["batch_invariant"]),
            "lineage.prompt.sha256": r["prompt_sha256"],
            "lineage.output.sha256": r["output_sha256"],
            "lineage.guardrail.decision": r["guardrail_decision"],
            "lineage.guardrail.ruleset_version": self.ruleset["version"],
            "lineage.evidence.origin": list(origins),
            "lineage.capture.task_id": self.task_id,
        }
        attrs.update(meta)
        span = {"name": f"chat {self.model['repo']}", "attributes": attrs, "ts_ms": ts_ms}
        return r, span
