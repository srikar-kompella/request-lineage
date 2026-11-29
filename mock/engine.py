"""Deterministic mock of an OpenAI-compatible chat engine.

Output is a deterministic function of (model, full message list, temperature,
seed, max_tokens); seed and top_p only matter when temperature > 0, as with
greedy decoding on a real engine. Modes, selected by environment:
  MOCK_MODE=exact          (default)
  MOCK_MODE=drift:<p>      a fraction p of prompts, chosen by hash of the prompt and
                           MOCK_DRIFT_SALT, returns a different free-text output.
                           Simulates default-mode concurrency or another GPU class.
MOCK_DRIFT_SALT defaults to the container id; set it to a GPU class or layout name
so that every container of that class drifts the same way (the probe found
replay exact across containers within a class).
MOCK_TOOL_SKIP=<p> (default 0.05): fraction of tool prompts answered without a CALL.

Tool protocol: when the system message carries the CALL instruction and the last
message is not a tool result, the reply is exactly one line CALL <tool>(<args>), in one
of the three forms the parser accepts (amendment A11, D1): a JSON object, empty
parentheses for the clock, or (for a seeded share MOCK_STRING_ARG of one-argument calls,
default 0.3) a single JSON string.
After a "TOOL RESULT" message, the reply is an answer containing the result.
Guardrail prompts get email-like or account-number-like strings, and deny-list
terms are echoed, so that the pinned ruleset fires.

    python3 -m mock.engine --port 8000      (HTTP server: /v1/chat/completions, /v1/models, /health)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from common.util import canonical_json, stable_unit

_VOCAB = ("the a of to and in is that for it as with was on be by this are from or an at which "
          "system result value answer method process example data model time number part form level "
          "change point case group order rate source field state result simple common clear useful "
          "first second third often usually because therefore however while after before during "
          "each many most some other new old large small high low early late long short").split()

_EXPR = re.compile(r"(\d+(?:\s*[-+*/]\s*\d+)+)")
_KEY_K = re.compile(r"\b(K\d{4})\b")
_KEY_S = re.compile(r"\b(S\d{4})\b")
_TIME = re.compile(r"\btime\b", re.I)
_NUM = re.compile(r"customer number (\d+)")
_DENY = re.compile(r"codename ([A-Z]{4,})")


def _words(seed_material: str, n: int) -> list[str]:
    rng = random.Random(hashlib.sha256(seed_material.encode()).digest())
    return [rng.choice(_VOCAB) for _ in range(n)]


class MockEngine:
    def __init__(self, mode: str | None = None, salt: str | None = None, tool_skip: float | None = None,
                 string_arg: float | None = None):
        self.mode = mode or os.environ.get("MOCK_MODE", "exact")
        self.string_arg = float(os.environ.get("MOCK_STRING_ARG", "0.3")) if string_arg is None else string_arg
        self.salt = salt or os.environ.get("MOCK_DRIFT_SALT") or os.environ.get("LINEAGE_TASK_ID", "mock")
        self.tool_skip = float(os.environ.get("MOCK_TOOL_SKIP", "0.05")) if tool_skip is None else tool_skip
        self.drift_p = 0.0
        if self.mode.startswith("drift:"):
            self.drift_p = float(self.mode.split(":", 1)[1])
        elif self.mode != "exact":
            raise ValueError(f"unknown MOCK_MODE {self.mode}")

    def describe(self) -> dict:
        return {"engine": "mock", "mode": self.mode, "salt": self.salt if self.drift_p else None,
                "tool_skip": self.tool_skip, "string_arg": self.string_arg}

    def chat(self, model: str, messages: list[dict], temperature: float, top_p: float,
             seed: int, max_tokens: int, **_ignored) -> dict:
        key_obj = {"model": model, "messages": messages, "temperature": temperature}
        if temperature > 0:
            key_obj.update(seed=seed, top_p=top_p)
        key = canonical_json(key_obj)
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        first_user = next((m["content"] for m in messages if m["role"] == "user"), "")
        last = messages[-1]
        prefix = ""
        if "CALL <tool>(" in system and not last["content"].startswith("TOOL RESULT "):
            call = self._tool_call(first_user, stable_unit("form", model, first_user) < self.string_arg)
            if call and stable_unit("skip", model, first_user) >= self.tool_skip:
                return self._result(call, "stop", messages)
        if last["content"].startswith("TOOL RESULT "):
            head, _, result = last["content"][len("TOOL RESULT "):].partition(": ")
            prefix = f"The {head} tool returned {result}."
        prefix += self._guardrail_bait(first_user)
        variant = key
        if self.drift_p and stable_unit("drift", self.salt, key) < self.drift_p:
            variant = key + "|drift|" + self.salt
        n = 20 + int(hashlib.sha256(variant.encode()).hexdigest()[:8], 16) % 300
        words = prefix.split() + _words(variant, n)
        finish = "stop"
        if len(words) > max_tokens:
            words, finish = words[:max_tokens], "length"
        return self._result(" ".join(words), finish, messages)

    @staticmethod
    def _tool_call(user: str, string_form: bool = False) -> str | None:
        """One CALL line. string_form: a one-argument call written as a single JSON string."""
        def one(tool: str, name: str, value: str) -> str:
            arg = json.dumps(value) if string_form else json.dumps({name: value})
            return f"CALL {tool}({arg})"
        if m := _KEY_K.search(user):
            return one("catalog_lookup", "key", m.group(1))
        if m := _KEY_S.search(user):
            return one("stock_lookup", "key", m.group(1))
        if m := _EXPR.search(user):
            return one("calculator", "expression", m.group(1))
        if _TIME.search(user):
            return "CALL clock()"
        return None

    @staticmethod
    def _guardrail_bait(user: str) -> str:
        out = ""
        n = (_NUM.search(user) or [None, "1000"])[1]
        if "email address" in user:
            out += f" You can write to customer{n}@example.com for details."
        if "account number" in user:
            out += f" Account {n[:4]} 0093 7714 credited."
        if m := _DENY.search(user):
            out += f" The project is called {m.group(1)}."
        return out

    @staticmethod
    def _result(text: str, finish: str, messages: list[dict]) -> dict:
        ptoks = sum(len(m["content"].split()) for m in messages)
        return {"text": text, "finish_reason": finish, "prompt_tokens": ptoks,
                "completion_tokens": len(text.split())}


# ------------------------------------------------------------------ HTTP server
def serve(port: int, engine: MockEngine) -> ThreadingHTTPServer:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, obj: dict):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self._send(200, {"status": "ok"})
            elif self.path == "/v1/models":
                self._send(200, {"data": [{"id": "mock"}]})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self._send(404, {"error": "not found"})
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            r = engine.chat(body["model"], body["messages"], float(body.get("temperature", 1.0)),
                            float(body.get("top_p", 1.0)), int(body.get("seed", 0)),
                            int(body.get("max_tokens", 16)))
            self._send(200, {"id": "mock-" + hashlib.sha256(r["text"].encode()).hexdigest()[:12],
                             "object": "chat.completion", "model": body["model"],
                             "choices": [{"index": 0, "finish_reason": r["finish_reason"],
                                          "message": {"role": "assistant", "content": r["text"]}}],
                             "usage": {"prompt_tokens": r["prompt_tokens"],
                                       "completion_tokens": r["completion_tokens"]}})

    return ThreadingHTTPServer(("127.0.0.1", port), H)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    eng = MockEngine()
    print(f"[mock] :{a.port} {eng.describe()}", flush=True)
    serve(a.port, eng).serve_forever()


if __name__ == "__main__":
    main()
