"""Engine clients. One interface: chat(model, messages, temperature, top_p, seed, max_tokens, **kwargs).

`model` is the model identity "repo@revision". The mock hashes it; the HTTP client
sends the served model name instead (the container serves exactly one model) and
forwards extra request kwargs such as chat_template_kwargs.

Spec strings for make_engine():
  mock                       in-process MockEngine (mode from MOCK_MODE)
  http://127.0.0.1:8000      OpenAI-compatible server (vLLM or mock.engine)
"""
from __future__ import annotations

import json
import urllib.request


class HttpEngine:
    def __init__(self, base_url: str, served_name: str = "m", timeout_s: float = 600.0):
        self.base = base_url.rstrip("/")
        self.served = served_name
        self.timeout = timeout_s

    def describe(self) -> dict:
        return {"engine": "http", "base_url": self.base, "served_name": self.served}

    def chat(self, model: str, messages: list[dict], temperature: float, top_p: float,
             seed: int, max_tokens: int, **kwargs) -> dict:
        body = {"model": self.served, "messages": messages, "temperature": temperature, "top_p": top_p,
                "seed": seed, "max_tokens": max_tokens}
        body.update({k: v for k, v in kwargs.items() if v is not None})
        req = urllib.request.Request(f"{self.base}/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            d = json.loads(r.read())
        ch = d["choices"][0]
        usage = d.get("usage") or {}
        return {"text": ch["message"]["content"] or "", "finish_reason": ch.get("finish_reason") or "error",
                "prompt_tokens": int(usage.get("prompt_tokens", 0)),
                "completion_tokens": int(usage.get("completion_tokens", 0))}


def make_engine(spec: str):
    if spec == "mock":
        from mock.engine import MockEngine
        return MockEngine()
    if spec.startswith("http://") or spec.startswith("https://"):
        return HttpEngine(spec)
    raise ValueError(f"unknown engine spec {spec}")
