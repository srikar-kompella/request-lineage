"""The four mock tools (PREREGISTRATION section 2).

calculator      pure function                      handle: tool id + version
catalog_lookup  versioned lookup                   handle: tool id + table version + key
stock_lookup    live lookup (table has no version) handle: tool id + key
clock           current time                       handle: tool id
"""
from __future__ import annotations

import ast
import operator
from dataclasses import dataclass
from typing import Callable

from common.util import utc_iso_seconds

TOOL_VERSION = "1.0.0"
TOOLS = ("calculator", "catalog_lookup", "stock_lookup", "clock")
# Argument names of each tool, in order. Amendment A11 (D1): a CALL whose argument is a single JSON
# string means the tool's one argument, so this table decides which name it binds to; a tool with
# no arguments (clock) or an unknown tool has no "one argument".
TOOL_ARGUMENTS = {"calculator": ("expression",), "catalog_lookup": ("key",), "stock_lookup": ("key",),
                  "clock": ()}
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.USub: operator.neg}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("unsupported expression")


def calculator(expression: str) -> str:
    try:
        v = _eval(ast.parse(str(expression), mode="eval"))
    except Exception:
        return "error: invalid expression"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(round(v, 6) if isinstance(v, float) else v)


@dataclass
class ToolEnv:
    """State a tool sees. catalog_version: the version to read (capture: current alias;
    replay: the recorded version). stock: the live table as it is now. now_ms: clock."""
    catalog: Callable[[str], dict]
    catalog_version: str
    stock: Callable[[], dict]
    now_ms: Callable[[], int]


def execute(name: str, args: dict, env: ToolEnv) -> tuple[str, dict]:
    """Run one tool. Returns (result text, lineage metadata for the tool span)."""
    meta: dict = {"lineage.tool.version": TOOL_VERSION}
    if name == "calculator":
        return calculator(args.get("expression", "")), meta
    if name == "catalog_lookup":
        key = str(args.get("key", ""))
        meta.update({"lineage.tool.table_version": env.catalog_version, "lineage.tool.key": key})
        row = env.catalog(env.catalog_version).get(key)
        return (f"price {row}" if row is not None else "error: unknown key"), meta
    if name == "stock_lookup":
        key = str(args.get("key", ""))
        meta["lineage.tool.key"] = key
        qty = env.stock().get(key)
        return (f"{qty} units in stock" if qty is not None else "error: unknown key"), meta
    if name == "clock":
        return utc_iso_seconds(env.now_ms()), meta
    return f"error: unknown tool {name}", meta
