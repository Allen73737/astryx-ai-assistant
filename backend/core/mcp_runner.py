"""Model Context Protocol (MCP) host — plug any stdio MCP server into Astryx's agent loop.

Register a server once (Personal → MCP panel, or <MCP>register|name|command args…</MCP>) and its tools are
discovered with `tools/list` and offered to the model automatically:

  <MCP>call|server|tool|{"arg": "value"}</MCP>    <MCP>tools</MCP>    <MCP>list</MCP>    <MCP>remove|server</MCP>

Implements the MCP stdio handshake (initialize → notifications/initialized), matches responses to requests by
id (servers may interleave notifications and log lines), and keeps the registry in data/mcp_servers.json so
servers come back after a restart. Examples:
  npx -y @modelcontextprotocol/server-filesystem C:\\Users\\me\\Documents
  uvx mcp-server-sqlite --db-path data\\notes.db
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

import structlog

logger = structlog.get_logger(__name__)

STORE = Path(__file__).resolve().parent.parent / "data" / "mcp_servers.json"
PROTOCOL_VERSION = "2025-06-18"
RPC_TIMEOUT_S = 60


class MCPServerSession:
    def __init__(self, name: str, command: str, args: List[str], env: Optional[dict] = None):
        self.name = name
        self.command = command
        self.args = args
        self.env = env or {}
        self.process: Optional[asyncio.subprocess.Process] = None
        self.tools: List[dict] = []
        self.error = ""
        self._request_id = 0
        self._pending: Dict[int, asyncio.Future] = {}
        self._reader: Optional[asyncio.Task] = None

    async def start(self) -> bool:
        """Launch the process, perform the MCP handshake and discover tools."""
        try:
            # npx/uvx are .cmd shims on Windows: resolve them so they can be executed directly
            exe = shutil.which(self.command) or self.command
            self.process = await asyncio.create_subprocess_exec(
                exe, *self.args,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                env={**os.environ, **self.env}, limit=16 * 2**20)
            self._reader = asyncio.create_task(self._read_loop())
            init = await self.send_rpc("initialize", {
                "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                "clientInfo": {"name": "astryx", "version": "1.0"}})
            if "error" in init:
                raise RuntimeError(init["error"])
            await self._notify("notifications/initialized")
            listed = await self.send_rpc("tools/list", {})
            self.tools = listed.get("result", {}).get("tools", [])
            self.error = ""
            logger.info("mcp_server_ready", name=self.name, tools=len(self.tools))
            return True
        except Exception as err:
            self.error = str(err)[:300]
            logger.error("mcp_server_start_failed", name=self.name, error=self.error)
            await self.stop()
            return False

    async def _read_loop(self) -> None:
        assert self.process and self.process.stdout
        while True:
            line = await self.process.stdout.readline()
            if not line:
                break
            try:
                msg = json.loads(line.decode("utf-8"))
            except ValueError:
                continue   # log lines on stdout from misbehaving servers
            fut = self._pending.pop(msg.get("id"), None) if isinstance(msg, dict) else None
            if fut and not fut.done():
                fut.set_result(msg)
        for fut in self._pending.values():
            if not fut.done():
                fut.set_result({"error": "MCP server exited"})
        self._pending.clear()

    async def _write(self, obj: dict) -> None:
        assert self.process and self.process.stdin
        self.process.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
        await self.process.stdin.drain()

    async def _notify(self, method: str, params: Optional[dict] = None) -> None:
        await self._write({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})})

    async def send_rpc(self, method: str, params: Optional[dict] = None) -> dict:
        if not self.process or self.process.returncode is not None:
            return {"error": "Server not running"}
        self._request_id += 1
        rid = self._request_id
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
            return await asyncio.wait_for(fut, timeout=RPC_TIMEOUT_S)
        except asyncio.TimeoutError:
            return {"error": f"MCP server '{self.name}' did not answer {method} within {RPC_TIMEOUT_S} s"}
        except Exception as err:
            return {"error": str(err)}
        finally:
            self._pending.pop(rid, None)

    async def stop(self) -> None:
        if self._reader:
            self._reader.cancel()
            self._reader = None
        if self.process:
            try:
                self.process.terminate()
                await asyncio.wait_for(self.process.wait(), timeout=5)
            except Exception:
                pass
            self.process = None

    @property
    def running(self) -> bool:
        return bool(self.process and self.process.returncode is None)


class MCPRunnerManager:
    def __init__(self) -> None:
        self.servers: Dict[str, MCPServerSession] = {}
        for name, cfg in self._load().items():
            self.servers[name] = MCPServerSession(name, cfg["command"], cfg.get("args", []), cfg.get("env"))

    def _load(self) -> dict:
        try:
            return json.loads(STORE.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save(self) -> None:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        STORE.write_text(json.dumps({n: {"command": s.command, "args": s.args, "env": s.env}
                                     for n, s in self.servers.items()}, indent=2), encoding="utf-8")

    def register_server(self, name: str, command: str, args: Optional[List[str]] = None, env: Optional[dict] = None) -> dict:
        """Register (or replace) a stdio server. `command` may include its arguments."""
        if args is None:
            parts = shlex.split(command, posix=False)
            command, args = parts[0], parts[1:]
        old = self.servers.get(name)
        if old and old.running:
            asyncio.create_task(old.stop())
        self.servers[name] = MCPServerSession(name, command, args, env)
        self._save()
        return {"status": "registered", "name": name, "command": command, "args": args}

    async def remove_server(self, name: str) -> str:
        s = self.servers.pop(name, None)
        if not s:
            return f"No MCP server named {name}."
        await s.stop()
        self._save()
        return f"Removed MCP server {name}."

    async def ensure(self, name: str) -> MCPServerSession | None:
        s = self.servers.get(name)
        if s and not s.running:
            await s.start()
        return s if s and s.running else None

    async def start_all(self) -> None:
        await asyncio.gather(*(self.ensure(n) for n in list(self.servers)), return_exceptions=True)

    async def call_tool(self, server_name: str, tool_name: str, arguments: dict) -> dict:
        if server_name not in self.servers:
            return {"error": f"MCP server '{server_name}' not registered"}
        s = await self.ensure(server_name)
        if not s:
            return {"error": f"Failed to launch MCP server '{server_name}': {self.servers[server_name].error}"}
        return await s.send_rpc("tools/call", {"name": tool_name, "arguments": arguments})

    def list_servers(self) -> List[dict]:
        return [{"name": n, "command": s.command, "args": s.args, "running": s.running, "error": s.error,
                 "tools": [{"name": t.get("name"), "description": (t.get("description") or "")[:160]} for t in s.tools]}
                for n, s in self.servers.items()]

    def prompt_block(self) -> str:
        """Compact list of available MCP tools for the system prompt ('' when none are running)."""
        lines = []
        for n, s in self.servers.items():
            for t in s.tools[:25]:
                props = list((t.get("inputSchema") or {}).get("properties", {}))[:6]
                lines.append(f"- {n}|{t.get('name')}({', '.join(props)}): {(t.get('description') or '')[:110]}")
        if not lines:
            return ""
        return ("\n\nMCP TOOLS — call with <MCP>call|server|tool|{json arguments}</MCP>:\n" + "\n".join(lines[:60]))


def format_result(res: dict) -> str:
    """MCP tool results are content blocks; flatten the text parts for the model."""
    if "error" in res:
        err = res["error"]
        return f"MCP error: {err.get('message', err) if isinstance(err, dict) else err}"
    result: Any = res.get("result", {})
    blocks = result.get("content", []) if isinstance(result, dict) else []
    text = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    prefix = "MCP tool reported an error: " if isinstance(result, dict) and result.get("isError") else ""
    return prefix + (text or json.dumps(result, default=str))[:8000]


mcp_runner = MCPRunnerManager()
