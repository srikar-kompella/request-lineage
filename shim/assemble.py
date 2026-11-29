"""Prompt assembly, shared by capture and replay (the deployer's versioned code).

Message layout of a request:
  call 0: [system: rendered template + passages block, user: user turn]
  call 1 (tool requests whose call 0 emitted a CALL line):
          call 0 messages + [assistant: delivered call-0 output, user: "TOOL RESULT <tool>: <result>"]
Elements, for attributing a failure (common.constants.ELEMENT_ORDER):
  template, date, vars, passages, intermediate_output, tool_result, user_turn
"""
from __future__ import annotations

import json
import re

from common.util import canonical_json, sha256_hex, word_tokens
from shim.tools import TOOL_ARGUMENTS

DATE_SLOT = "{{date}}"
# The tool protocol is a text protocol (amendment A8 (3)). One regex, line-anchored, first
# matching line wins. Amendment A11 (D1): the argument may be a JSON object, nothing at all (empty
# parentheses, meaning {}), or a single JSON string (meaning the tool's one argument).
CALL_RE = re.compile(r'^CALL ([a-z_]+)\((\{.*\}|"(?:[^"\\]|\\.)*"|)\)\s*$', re.M)
TOOL_RESULT_PREFIX = "TOOL RESULT "


def render_template(text: str, variables: dict[str, str]) -> str:
    out = text.replace(DATE_SLOT, variables["date"])
    for k in sorted(variables):
        if k != "date":
            out = out.replace("{{" + k + "}}", variables[k])
    return out


def passages_block(texts: list[str | None]) -> str:
    if not texts:
        return ""
    lines = [f"[{i + 1}] {t if t is not None else '(passage unavailable)'}" for i, t in enumerate(texts)]
    return "Passages:\n" + "\n".join(lines)


def system_message(template_text: str, variables: dict[str, str], block: str) -> str:
    s = render_template(template_text, variables)
    return s + ("\n\n" + block if block else "")


def call0_messages(system: str, user_turn: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user_turn}]


def tool_message(tool: str, result: str) -> str:
    return f"{TOOL_RESULT_PREFIX}{tool}: {result}"


def call1_messages(call0: list[dict], intermediate: str, tool: str, result: str) -> list[dict]:
    return call0 + [{"role": "assistant", "content": intermediate},
                    {"role": "user", "content": tool_message(tool, result)}]


def offers_tools(template_text: str) -> bool:
    """The deployer parses a CALL line only when its template offers the tool protocol."""
    return "CALL <tool>(" in template_text


def parse_call(text: str) -> tuple[str, dict] | None:
    """(tool name, arguments object) of the first CALL line, or None. Forms accepted (A11 D1):
    CALL tool({...json object...}); CALL tool() meaning {}; CALL tool("text") meaning the tool's
    one argument (TOOL_ARGUMENTS), refused for a tool without exactly one argument."""
    m = CALL_RE.search(text or "")
    if not m:
        return None
    name, raw = m.group(1), m.group(2)
    if raw == "":
        return name, {}
    try:
        args = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if isinstance(args, dict):
        return name, args
    if isinstance(args, str):
        names = TOOL_ARGUMENTS.get(name)
        if names is not None and len(names) == 1:
            return name, {names[0]: args}
    return None


def element_values(template_text: str | None, variables: dict | None, block: str | None,
                   user_turn: str | None, intermediate: str | None = None,
                   tool_msg: str | None = None) -> dict[str, str | None]:
    """Element values of one call; None marks an element that could not be rebuilt."""
    other = None if variables is None else canonical_json({k: v for k, v in variables.items() if k != "date"})
    ev = {"template": template_text,
          "date": None if variables is None else variables.get("date"),
          "vars": other, "passages": block, "user_turn": user_turn}
    if intermediate is not None or tool_msg is not None:
        ev["intermediate_output"] = intermediate
        ev["tool_result"] = tool_msg
    return ev


def element_digests(ev: dict[str, str | None]) -> dict[str, str | None]:
    return {k: (None if v is None else sha256_hex(v)) for k, v in ev.items()}


def message_digests(messages: list[dict | None]) -> tuple[list[str | None], list[int]]:
    """Per-message digest and word count; None marks a message that could not be rebuilt.
    Used for the share of assembled-prompt tokens a T0 record can regenerate (P1)."""
    dig = [None if m is None else sha256_hex(m["role"] + "\n" + m["content"]) for m in messages]
    tok = [0 if m is None else word_tokens(m["content"]) for m in messages]
    return dig, tok


# ------------------------------------------------------------------ GenAI message format
def to_genai_messages(messages: list[dict]) -> list[dict]:
    """Chat messages to the conventions' input-message shape (role + text parts)."""
    return [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages]


def from_genai_messages(gm: list[dict]) -> list[dict]:
    return [{"role": m["role"], "content": "".join(p["content"] for p in m["parts"] if p["type"] == "text")}
            for m in gm]
