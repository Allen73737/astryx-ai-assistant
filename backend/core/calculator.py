"""Calculator — exact arithmetic for the model, which is bad at it: <CALC>500000*0.0075/(1-(1+0.0075)**-60)</CALC>

Only numbers, operators and the listed maths functions are understood; it can't run code, so it needs no approval.
"""

from __future__ import annotations

import ast
import math
import operator
import re

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "log": math.log, "log10": math.log10,
          "exp": math.exp, "abs": abs, "round": round, "min": min, "max": max, "floor": math.floor, "ceil": math.ceil,
          "radians": math.radians, "degrees": math.degrees, "sum": lambda *a: math.fsum(a), "avg": lambda *a: math.fsum(a) / len(a)}
_NAMES = {"pi": math.pi, "e": math.e}
_CALC_WORDS = re.compile(r"%|\b(?:calculat\w*|comput\w*|work(?:s|ed)? out|loan|emi|interest|percent\w*|average|sum of|total|multipl\w*|"
                         r"divided?|times|plus|minus|square root|convert|how much is|what'?s \d|what is \d)\b", re.IGNORECASE)
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _value(n: ast.AST):
    if isinstance(n, ast.Constant) and type(n.value) in (int, float):
        return n.value
    if isinstance(n, ast.Name) and n.id in _NAMES:
        return _NAMES[n.id]
    if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
        return _OPS[type(n.op)](_value(n.operand))
    if isinstance(n, ast.BinOp):
        a, b = _value(n.left), _value(n.right)
        if isinstance(n.op, ast.Pow):
            if abs(b) > 10_000 or (isinstance(a, int) and abs(a) > 1 and abs(b) * math.log10(abs(a)) > 300):
                raise ValueError("that power is too large")
            return a ** b
        if type(n.op) in _OPS:
            return _OPS[type(n.op)](a, b)
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and not n.keywords:
        return _FUNCS[n.func.id](*map(_value, n.args))
    raise ValueError("only numbers, + - * / // % ** and " + ", ".join(_FUNCS) + " are allowed")


async def calculate(data: str) -> str:
    text = re.sub(r"(?<=\d),(?=\d{2,3}(?:\D|$))", "", data.strip()) if "(" not in data else data.strip()
    text = text.replace("×", "*").replace("÷", "/").replace("^", "**").replace("−", "-")
    text = re.sub(r"(\d[\d.]*)\s*%\s*(?:of\s+|(?=[-+*/)]|$))", lambda m: f"({m[1]}/100)" + ("*" if "of" in m[0] else ""), text)
    if len(text) > 500:
        return "Error: that expression is too long."
    try:
        v = _value(ast.parse(text, mode="eval").body)
        if isinstance(v, complex):
            return "Error: no real-number result."
        return f"{data.strip()} = {v:,}" if isinstance(v, int) else f"{data.strip()} = {v:,.10g}" if abs(v) < 1e9 else f"{data.strip()} = {v:,.2f}"
    except (SyntaxError, ValueError, TypeError, ArithmeticError, RecursionError) as e:
        return f"Error: {e}"


def answered_from_head(question: str, reply: str) -> bool:
    """A calculation was asked for, and the reply has a new figure although no tool ran."""
    asked = {n.replace(",", "") for n in _NUMBER.findall(question)}
    if len(asked) < 2 or not _CALC_WORDS.search(question) or reply.strip().endswith("?"):
        return False
    return any(len(n.replace(",", "")) > 1 and n.replace(",", "") not in asked for n in _NUMBER.findall(reply))
