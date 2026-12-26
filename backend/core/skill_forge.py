"""Skill forge — Astryx writes itself a new tool when it lacks one.

  <SKILL>create|emi_calculator|Monthly loan payment from amount, yearly rate % and years. Input: amount|rate|years</SKILL>
  <SKILL>run|emi_calculator|500000|9|5</SKILL>    list    show|name    delete|name

create: the strong model writes a small Python function with test cases → the user reads the full code and approves
it → it runs against its tests in a separate process → only if they pass is it saved. A failed test sends the
errors back for a rewrite, and the new code is shown for approval again. Nothing generated runs before it was seen.

A skill always runs in its own process with a time limit and without Astryx's keys. One that can reach files, the
network or other programs asks each time it runs; one that only computes doesn't.
Storage: data/skills/<name>.py and .json
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

DIR = Path(__file__).resolve().parent.parent / "data" / "skills"
TIMEOUT_S = 45
ATTEMPTS = 3
# Modules that only compute. Anything else, or open()/eval()/dunder tricks, makes a skill "powerful".
_PURE = {"math", "cmath", "re", "json", "datetime", "time", "calendar", "statistics", "random", "string", "itertools",
         "functools", "collections", "decimal", "fractions", "textwrap", "unicodedata", "typing", "dataclasses", "enum",
         "heapq", "bisect", "operator", "hashlib", "base64", "colorsys", "difflib", "zoneinfo", "secrets", "uuid", "numbers"}
_POWER_CALLS = {"open", "eval", "exec", "compile", "__import__", "input", "breakpoint", "getattr", "setattr", "globals", "vars", "locals"}

_PROMPT = """Write one Python module that gives a desktop assistant a new tool.

Tool: {name}
What it must do: {what}

Rules:
- Define `def run(data: str) -> str`. `data` is the user's input, fields separated by "|". Return a short, clear answer as text.
- Bad input returns a helpful message starting with "Error:"; never raise.
- Python standard library only{extra}. No global side effects, no prints, no classes unless needed. Under 80 lines.
- Also define TESTS = [(input, text_that_must_appear_in_the_output), ...] with 2 to 4 cases you worked out by hand:
  a normal one first, and one bad input. Tests must not depend on the network, today's date or existing files.
Reply with only the Python code in one ```python block."""

# Runs in the child process. The skill's own prints can't be mistaken for its result.
# It runs the source itself: an import could pick up stale or planted bytecode from __pycache__.
_RUNNER = """import io, json, sys, types, contextlib
job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
mod = sys.modules["skill"] = types.ModuleType("skill")
with open(job["path"], "rb") as f:
    code = compile(f.read(), job["path"], "exec")
out = []
with contextlib.redirect_stdout(io.StringIO()):
    exec(code, mod.__dict__)
    if job["test"]:
        for given, want in mod.TESTS:
            got = str(mod.run(given))
            if str(want).lower() not in got.lower():
                out.append(f"run({given!r}) returned {got[:200]!r}; expected it to contain {want!r}")
        result = {"failures": out, "count": len(mod.TESTS), "example": str(mod.TESTS[0][0])[:200] if mod.TESTS else ""}
    else:
        result = {"result": str(mod.run(job["data"]))[:8000]}
sys.stdout.buffer.write(("\\n@@RESULT@@" + json.dumps(result)).encode("utf-8"))
"""


def valid_name(name: str) -> str:
    return re.sub(r"\W+", "_", name.strip().lower(), flags=re.ASCII).strip("_")[:40]


def inspect_code(code: str) -> tuple[str, list[str]]:
    """(problem or '', what the skill can reach beyond pure computing)."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return f"syntax error: {e}", []
    names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assigned = {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    assigned |= {n.target.id for n in tree.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}   # TESTS: list = …
    if "run" not in names:
        return "it must define run(data)", []
    if "TESTS" not in assigned:
        return "it must define TESTS", []
    powers = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            powers |= {a.name.split(".")[0] for a in n.names} - _PURE
        elif isinstance(n, ast.ImportFrom):
            powers |= {(n.module or ".").split(".")[0]} - _PURE - {"__future__"}
        elif isinstance(n, ast.Name) and n.id in _POWER_CALLS:
            powers.add(n.id)
        elif isinstance(n, ast.Attribute) and n.attr.startswith("__"):
            powers.add(n.attr)
        elif isinstance(n, ast.Name) and n.id.startswith("__") and n.id != "__name__":
            powers.add(n.id)
    return "", sorted(powers)


def _child(path: Path, data: str = "", test: bool = False) -> dict:
    env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD|JARVIS_", k, re.IGNORECASE)}
    with tempfile.TemporaryDirectory(prefix="astryx_skill_") as work:
        try:
            p = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", _RUNNER], cwd=work, env=env, timeout=TIMEOUT_S,
                               input=json.dumps({"path": str(path), "data": data, "test": test}).encode("utf-8"),
                               capture_output=True, creationflags=0x08000000 if sys.platform == "win32" else 0)
        except subprocess.TimeoutExpired:
            return {"error": f"it took longer than {TIMEOUT_S} seconds"}
    out = p.stdout.decode("utf-8", "replace")
    if "@@RESULT@@" not in out:
        return {"error": p.stderr.decode("utf-8", "replace").strip()[-600:] or f"exit code {p.returncode}"}
    return json.loads(out.rsplit("@@RESULT@@", 1)[1])


class SkillForge:
    def __init__(self, folder: Path = DIR) -> None:
        self.dir = folder
        self._busy = asyncio.Lock()

    def _meta(self, name: str) -> dict | None:
        try:
            meta = json.loads((self.dir / f"{name}.json").read_text(encoding="utf-8"))
            code = (self.dir / f"{name}.py").read_bytes()
        except (OSError, ValueError):
            return None
        # Only code the user approved runs: a file edited afterwards no longer matches
        return meta if hashlib.sha256(code).hexdigest() == meta["sha256"] else None

    def listing(self) -> list[dict]:
        if not self.dir.exists():
            return []
        return [m for f in sorted(self.dir.glob("*.json")) if (m := self._meta(f.stem))]

    def prompt_block(self) -> str:
        """Tells the model which skills exist."""
        own = self.listing()
        return "\nSKILLS you built — call <SKILL>run|name|input</SKILL>:\n" + "\n".join(
            f"- {m['name']}: {m['what'][:160]} Example input: {m.get('example', '')}" for m in own[:30]) + "\n" if own else ""

    async def create(self, name: str, what: str) -> str:
        from config import settings
        from core.approvals import approvals
        from core.local_llm_client import lm_client
        name = valid_name(name)
        if not name or len(what) < 8:
            return "Error: a skill needs a name and a description of what it does and its input."
        if self._meta(name):
            return (f"Error: the skill {name} already exists. Use it: <SKILL>run|{name}|{self._meta(name).get('example', 'input')}</SKILL>. "
                    "Only if the user wants it changed, delete it first.")
        needs_reach = re.search(r"https?:|web|internet|online|api|download|file|folder|disk", what, re.IGNORECASE)
        messages = [{"role": "user", "content": _PROMPT.format(
            name=name, what=what, extra=" (urllib for the web, pathlib for files)" if needs_reach else "")}]
        problem = ""
        for _ in range(ATTEMPTS):
            reply = await lm_client.chat(messages, model=settings.GROQ_MODEL_CODING, temperature=0.2, max_tokens=3000,
                                         reasoning_effort="medium")
            block = re.search(r"```(?:python)?\s*\n(.*?)```", reply, re.DOTALL)
            code = (block.group(1) if block else reply).strip() + "\n"
            problem, powers = inspect_code(code)
            if not problem:
                reach = f"it can use: {', '.join(powers)}" if powers else "it only calculates; no files, internet or programs"
                if not await approvals.request("SKILL", code, f"Add a new tool, {name} ({reach}). Read the code first"):
                    return "The user declined the new skill. Do not retry it."
                self.dir.mkdir(parents=True, exist_ok=True)
                trial = self.dir / f"_{name}_trial.py"
                trial.write_bytes(code.encode("utf-8"))
                try:
                    outcome = await asyncio.to_thread(_child, trial, "", True)
                    problem = outcome.get("error") or "\n".join(outcome.get("failures", []))
                    if not problem:
                        os.replace(trial, self.dir / f"{name}.py")
                        (self.dir / f"{name}.json").write_text(json.dumps({
                            "name": name, "what": what, "powers": powers, "example": outcome["example"],
                            "sha256": hashlib.sha256(code.encode("utf-8")).hexdigest()}, ensure_ascii=False, indent=1), encoding="utf-8")
                        logger.info("skill_created", name=name, powers=powers)
                        return (f"New skill {name} is ready ({outcome['count']} tests passed). "
                                f"Call it exactly in this form: <SKILL>run|{name}|{outcome['example']}</SKILL>")
                finally:
                    trial.unlink(missing_ok=True)
            messages += [{"role": "assistant", "content": f"```python\n{code}```"},
                         {"role": "user", "content": f"That didn't work:\n{problem[:1200]}\nFix it. If a test's expected value was "
                                                      "wrong, recompute it carefully. Reply with the full corrected module."}]
        return f"Error: I couldn't get {name} working after {ATTEMPTS} tries. Last problem: {problem[:300]}"

    async def run(self, name: str, data: str) -> str:
        from core.approvals import approvals
        name = valid_name(name)
        meta = self._meta(name)
        if not meta:
            return f"Error: no skill called {name}. Available: {', '.join(m['name'] for m in self.listing()) or 'none yet'}."
        if meta["powers"] and not await approvals.request(
                "SKILL", data or "(no input)", f"Run the skill {name}, which can use: {', '.join(meta['powers'])}"):
            return "The user declined running that skill."
        out = await asyncio.to_thread(_child, self.dir / f"{name}.py", data)
        return out.get("result") or f"Error: the skill {name} failed: {out.get('error', 'no output')}"

    def delete(self, name: str) -> str:
        name = valid_name(name)
        found = [f for f in (self.dir / f"{name}.py", self.dir / f"{name}.json") if f.exists()]
        for f in found:
            f.unlink()
        return f"Deleted the skill {name}." if found else f"Error: no skill called {name}."

    async def handle_command(self, data: str) -> str:
        parts = (data or "list").split("|", 2)
        action = parts[0].strip().lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        rest = parts[2].strip() if len(parts) > 2 else ""
        if action in ("create", "build", "make"):
            async with self._busy:
                return await self.create(arg, rest)
        if action in ("run", "use"):
            return await self.run(arg, rest)
        if action == "show" and self._meta(valid_name(arg)):
            return (self.dir / f"{valid_name(arg)}.py").read_text(encoding="utf-8")
        if action == "delete":
            return self.delete(arg)
        if action == "list":
            return "\n".join(f"- {m['name']}: {m['what']}" for m in self.listing()) or "No skills built yet."
        return await self.run(parts[0], "|".join(parts[1:])) if self._meta(valid_name(parts[0])) else \
            "SKILL actions: create|name|what it does and its input, run|name|input, list, show|name, delete|name."


skill_forge = SkillForge()
