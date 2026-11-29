"""Operator-enabled scientific MCP tools exposed as harness actions.

The native model backends are deliberately prompt-only: they emit one harness
action per decision and cannot call their own tools.  Some benchmarks need
external scientific services (for example the sciMAS pharma MCP servers), so
this module lets the operator attach a small, explicit catalog of Model
Context Protocol servers.  Agents discover the tools with ``list_mcp_tools``
and execute one with ``call_mcp_tool``; every call is recorded next to the run
so a benchmark grader can inspect the trajectory.

The client speaks the stdio MCP transport directly (newline-delimited JSON-RPC)
and keeps one server process per workspace alive for reuse.  It is intentionally
small: initialize, tools/list, tools/call, and process cleanup.
"""
from __future__ import annotations

import asyncio
import atexit
import json
import os
import select
import subprocess
import threading
import time
from pathlib import Path


class McpError(RuntimeError):
    """A configuration, transport, or tool failure worth showing to an agent."""


def _truthy_env(value: str) -> str:
    return os.path.expandvars(value)


def _iter_strings(value):
    """Yield every string nested in a JSON-like tool-argument value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_strings(item)


class _Server:
    def __init__(self, name: str, argv: list[str], env: dict[str, str], cwd: Path,
                 log_path: Path, timeout: float):
        self.name = name
        self.argv = argv
        self.env = env
        self.cwd = cwd
        self.log_path = log_path
        self.timeout = timeout
        self.proc: subprocess.Popen | None = None
        self.tools: list[dict] = []
        self._request_id = 0
        self._log = None

    def start(self) -> None:
        self.stop()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open("a", encoding="utf-8")
        try:
            self.proc = subprocess.Popen(
                self.argv, cwd=str(self.cwd), env=self.env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=self._log, text=True, bufsize=1,
                start_new_session=True,
            )
        except OSError as exc:
            raise McpError(f"MCP server {self.name!r} could not start: {exc}") from exc
        try:
            self.request("initialize", {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "selforg-harness", "version": "1"},
            }, timeout=min(self.timeout, 120))
            self.notify("notifications/initialized", {})
            result = self.request("tools/list", {}, timeout=min(self.timeout, 120))
        except Exception:
            self.stop()
            raise
        self.tools = list(result.get("tools") or [])

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
        process = self.proc
        self.proc = None
        if process is not None and process.poll() is None:
            try:
                os.killpg(process.pid, 15)
            except OSError:
                try:
                    process.terminate()
                except OSError:
                    pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, 9)
                except OSError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        if self._log is not None:
            try:
                self._log.close()
            except OSError:
                pass
            self._log = None

    def _write(self, message: dict) -> None:
        if not self.alive() or self.proc.stdin is None:
            raise McpError(f"MCP server {self.name!r} is not running")
        try:
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise McpError(f"MCP server {self.name!r} closed its input: {exc}") from exc

    def notify(self, method: str, params: dict) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method: str, params: dict, timeout: float | None = None) -> dict:
        if not self.alive() or self.proc.stdout is None:
            raise McpError(f"MCP server {self.name!r} is not running")
        self._request_id += 1
        request_id = self._request_id
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + (timeout if timeout is not None else self.timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise McpError(f"MCP server {self.name!r} timed out on {method} "
                               f"after {timeout if timeout is not None else self.timeout:.0f}s")
            if not self.alive():
                raise McpError(f"MCP server {self.name!r} exited during {method}")
            ready, _, _ = select.select([self.proc.stdout], [], [], min(remaining, 1.0))
            if not ready:
                continue
            line = self.proc.stdout.readline()
            if not line:
                raise McpError(f"MCP server {self.name!r} closed its output during {method}")
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                # Server logs on stdout are not protocol traffic.
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                error = message["error"]
                detail = error.get("message") if isinstance(error, dict) else str(error)
                raise McpError(f"MCP server {self.name!r} rejected {method}: {detail}")
            return message.get("result") or {}


class _Pool:
    def __init__(self, config: dict, run_dir: Path, workspace: Path):
        self.config = config
        self.run_dir = Path(run_dir)
        self.workspace = Path(workspace)
        self.root = Path(config.get("root") or ".")
        self.python = config.get("python") or "python3"
        self.timeout = float(config.get("timeout_seconds", 600))
        self.max_output_chars = int(config.get("max_output_chars", 12000))
        catalog_path = Path(config.get("catalog") or "")
        try:
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise McpError(f"Cannot read MCP catalog {str(catalog_path)!r}: {exc}") from exc
        self.catalog = catalog.get("mcpServers") or {}
        self.names = list(config.get("servers") or [])
        if not self.names:
            raise McpError("mcp.servers is empty; nothing to expose")
        unknown = [name for name in self.names if name not in self.catalog]
        if unknown:
            raise McpError("Unknown MCP server(s): " + ", ".join(unknown))
        self.servers: dict[str, _Server] = {}
        self.lock = threading.RLock()
        self.cache_enabled = bool(config.get("cache_calls", True))
        self.cache_generation = bool(config.get("cache_generation", False))
        self._cache: dict[tuple, str] = {}
        self.blocked_tools = {str(item) for item in (config.get("blocked_tools") or [])}
        self.path_allow_prefixes = [str(item) for item in (config.get("path_allow_prefixes") or [])]
        self.path_deny_markers = [str(item).casefold() for item in (config.get("path_deny_markers") or [])]
        self.path_guard = bool(self.path_allow_prefixes or self.path_deny_markers)

    def _spec(self, name: str) -> tuple[list[str], dict[str, str]]:
        entry = self.catalog[name]
        command = str(entry.get("command") or "")
        if Path(command).name in {"python", "python3"}:
            command = str(self.python)
        argv = [command]
        for arg in entry.get("args") or []:
            text = str(arg)
            candidate = self.root / text
            if not Path(text).is_absolute() and candidate.exists():
                text = str(candidate)
            argv.append(text)
        env = os.environ.copy()
        for key, value in (entry.get("env") or {}).items():
            env[str(key)] = _truthy_env(str(value))
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(self.root) + ((os.pathsep + existing) if existing else "")
        env.setdefault("NO_PROXY", "*")
        env.setdefault("no_proxy", "*")
        return argv, env

    def _server(self, name: str) -> _Server:
        with self.lock:
            server = self.servers.get(name)
            if server is not None and server.alive():
                return server
            argv, env = self._spec(name)
            server = _Server(name, argv, env, self.workspace,
                             self.run_dir / "mcp-logs" / f"{name}.log", self.timeout)
            server.start()
            self.servers[name] = server
            return server

    def _path_violation(self, arguments: dict):
        """Reject obvious attempts to read or write outside the run's data roots."""
        if not self.path_guard:
            return None
        roots = [os.path.realpath(self.workspace), os.path.realpath(self.run_dir / "input")]
        roots += [os.path.realpath(prefix) for prefix in self.path_allow_prefixes]
        for value in _iter_strings(arguments):
            text = value.strip()
            if not text:
                continue
            lowered = text.casefold()
            for marker in self.path_deny_markers:
                if marker and marker in lowered:
                    return text, "matches a protected path marker"
            parts = Path(text).parts
            if ".." in parts:
                return text, "contains parent traversal"
            if text.startswith(("/", "~")):
                target = os.path.realpath(os.path.expanduser(text))
                if not any(target == root or target.startswith(root + os.sep) for root in roots):
                    return text, "is outside the allowed roots"
        return None

    def list_tools(self, query: str | None = None, server: str | None = None,
                   offset: int = 0, limit: int = 40) -> dict:
        if type(offset) is not int or offset < 0:
            raise McpError("offset must be a non-negative integer")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise McpError("limit must be an integer between 1 and 200")
        rows: list[dict] = []
        errors: list[dict] = []
        needle = (query or "").strip().lower()
        for name in self.names:
            if server and name != server:
                continue
            try:
                tools = self._server(name).tools
            except McpError as exc:
                errors.append({"server": name, "error": str(exc)})
                continue
            for tool in tools:
                tool_name = str(tool.get("name") or "")
                if tool_name in self.blocked_tools:
                    continue
                description = str(tool.get("description") or "")
                if needle and needle not in (name + " " + tool_name + " " + description).lower():
                    continue
                schema = tool.get("inputSchema") or {}
                properties = schema.get("properties") or {}
                rows.append({
                    "server": name,
                    "tool": tool_name,
                    "description": description[:500],
                    "parameters": {
                        key: {"type": (value or {}).get("type"),
                              "description": str((value or {}).get("description") or "")[:180]}
                        for key, value in properties.items()
                    },
                    "required": list(schema.get("required") or []),
                })
        rows.sort(key=lambda row: (row["server"], row["tool"]))
        servers = {}
        for row in rows:
            servers[row["server"]] = servers.get(row["server"], 0) + 1
        page = rows[offset:offset + limit]
        return {"tools": page, "total": len(rows), "offset": offset,
                "truncated": offset + limit < len(rows), "servers": servers,
                "hint": ("Result is paginated. Use server or query to narrow it; use offset/limit to page."
                         if offset + limit < len(rows) else ""),
                "errors": errors}

    def call_tool(self, agent: str, server: str, tool: str, arguments: dict) -> dict:
        if not isinstance(arguments, dict):
            raise McpError("arguments must be a JSON object")
        if server not in self.names:
            raise McpError(f"Server {server!r} is not enabled; enabled servers: {', '.join(self.names)}")
        if tool in self.blocked_tools:
            message = f"Tool {tool!r} is blocked by the operator"
            self._record(agent, server, tool, arguments, False, 0, message, 0, None)
            raise McpError(message)
        violation = self._path_violation(arguments)
        if violation is not None:
            path, reason = violation
            message = f"Tool call rejected: path {path!r} {reason}"
            self._record(agent, server, tool, arguments, False, 0, message, 0, None)
            raise McpError(message)
        cacheable = self.cache_enabled and (self.cache_generation or "generate" not in tool.lower())
        cache_key = (server, tool, json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str))
        if cacheable:
            with self.lock:
                cached = self._cache.get(cache_key)
            if cached is not None:
                text = cached + "\n\n[cached: an identical call already ran in this run]"
                self._record(agent, server, tool, arguments, True, 0, "", len(text), None)
                return {"server": server, "tool": tool, "ok": True, "is_error": False,
                        "duration_ms": 0, "characters": len(text), "full_output": None,
                        "cached": True, "content": text}
        started = time.monotonic()
        error_text = ""
        text = ""
        is_error = False
        try:
            result = self._server(server).request(
                "tools/call", {"name": tool, "arguments": arguments}, timeout=self.timeout)
            is_error = bool(result.get("isError"))
            pieces = [item.get("text", "") for item in (result.get("content") or [])
                      if isinstance(item, dict) and item.get("type") == "text"]
            if not pieces and result.get("structuredContent") is not None:
                pieces = [json.dumps(result["structuredContent"], ensure_ascii=False)]
            text = "\n".join(str(piece) for piece in pieces)
        except McpError as exc:
            is_error = True
            error_text = str(exc)
            text = error_text
        duration_ms = int((time.monotonic() - started) * 1000)
        if cacheable and not is_error:
            with self.lock:
                if len(self._cache) < 500:
                    self._cache[cache_key] = text
        full_output = None
        if len(text) > self.max_output_chars:
            stamp = f"{int(time.time() * 1000)}-{server}-{tool}".replace(os.sep, "_")
            relative = f".mcp-results/{stamp}.txt"
            target = self.workspace / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            full_output = "work/" + relative
            text = text[:self.max_output_chars] + (
                f"\n\n[truncated {len(text) - self.max_output_chars} characters; "
                f"full result is at {full_output}]")
        self._record(agent, server, tool, arguments, not is_error, duration_ms,
                     error_text, len(text), full_output)
        return {"server": server, "tool": tool, "ok": not is_error, "is_error": is_error,
                "duration_ms": duration_ms, "characters": len(text),
                "full_output": full_output, "content": text}

    def _record(self, agent, server, tool, arguments, ok, duration_ms, error, characters,
                full_output) -> None:
        row = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "agent": agent,
            "server": server,
            "tool": tool,
            "arguments": arguments if len(json.dumps(arguments, ensure_ascii=False)) <= 4000
            else {"_truncated": json.dumps(arguments, ensure_ascii=False)[:4000]},
            "ok": ok,
            "duration_ms": duration_ms,
            "error": error[:1000],
            "characters": characters,
            "full_output": full_output,
        }
        with self.lock:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            with (self.run_dir / "mcp_calls.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    def close(self) -> None:
        with self.lock:
            for server in self.servers.values():
                server.stop()
            self.servers.clear()


_POOLS: dict[str, _Pool] = {}
_POOLS_LOCK = threading.Lock()


def _close_all() -> None:
    with _POOLS_LOCK:
        pools = list(_POOLS.values())
        _POOLS.clear()
    for pool in pools:
        try:
            pool.close()
        except Exception:
            pass


atexit.register(_close_all)


class McpTools:
    """Async facade used by a Toolset; pools are shared per workspace."""

    def __init__(self, config: dict, run_dir: Path, workspace: Path):
        self.config = config
        self.run_dir = Path(run_dir)
        self.workspace = Path(workspace)
        self._pool: _Pool | None = None

    def _get_pool(self) -> _Pool:
        if self._pool is not None:
            return self._pool
        key = str(self.workspace)
        with _POOLS_LOCK:
            pool = _POOLS.get(key)
            if pool is None:
                pool = _Pool(self.config, self.run_dir, self.workspace)
                _POOLS[key] = pool
        self._pool = pool
        return pool

    async def list_tools(self, query: str | None = None, server: str | None = None,
                         offset: int = 0, limit: int = 40) -> dict:
        try:
            return await asyncio.to_thread(self._get_pool().list_tools, query, server, offset, limit)
        except McpError as exc:
            raise McpError(str(exc)) from exc

    async def call_tool(self, agent: str, server: str, tool: str, arguments: dict) -> dict:
        return await asyncio.to_thread(self._get_pool().call_tool, agent, server, tool, arguments)
