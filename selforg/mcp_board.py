"""Stdio MCP server exposing the selforg task board (newline-delimited JSON-RPC).

Pure stdlib implementation so sub-harness agents with native MCP support (Claude
Code, Codex, Kimi Code) get typed tools with schema validation, while the Store
and organization gates remain enforced by Board/StateBackend.

Identity comes from SELFORG_ROOT / SELFORG_AGENT_ID in the server process env.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Callable

from .coord import Board
from .coord_cli import resolve_context
from .store import Conflict

PROTOCOL_VERSION = "2025-06-18"


def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required or []}


_STR = {"type": "string"}
_INT = {"type": "integer"}
_NUM = {"type": "number"}
_BOOL = {"type": "boolean"}

_TOOL_SPECS: list[tuple[str, str, dict[str, Any], Callable[[Board, dict[str, Any]], Any]]] = [
    ("status", "Current run status, goal, tasks, my claimed tasks, and pending messages.", _obj({}),
     lambda b, a: b.status()),
    ("preflight", "Read the guide and claim ready work. Hybrid invitees only auto-claim their assigned task.",
     _obj({"mode": _STR, "lease_seconds": _INT}),
     lambda b, a: b.preflight(a.get("mode"), a.get("lease_seconds", 7200))),
    ("list_tasks", "List tasks on the board (open tasks by default, or all with all=true).",
     _obj({"all": _BOOL, "brief": _BOOL}),
     lambda b, a: b.list_tasks(bool(a.get("all", False)), brief=bool(a.get("brief", False)))),
    ("get_task", "Inspect one task by its task ID.", _obj({"task_id": _STR}, ["task_id"]),
     lambda b, a: b.get_task(a["task_id"])),
    ("read_skill", "Read and activate a task skill: plan, coordinate, supervise, or execute.",
     _obj({"skill": _STR}, ["skill"]), lambda b, a: b.read_skill(a["skill"])),
    ("create_task", "Create a bounded task on the shared board.",
     _obj({"key": _STR, "title": _STR, "description": _STR, "acceptance": _STR, "kind": _STR},
          ["key", "title", "description", "acceptance"]),
     lambda b, a: b.create_task(a["key"], a["title"], a["description"], a["acceptance"], kind=a.get("kind", "execute"))),
    ("claim_task", "Claim a task (activates its task skill first) and get its lease token.",
     _obj({"task_id": _STR, "lease_seconds": _INT}, ["task_id"]),
     lambda b, a: b.claim(a["task_id"], a.get("lease_seconds", 7200))),
    ("release_task", "Release a claimed task back to the board.",
     _obj({"task_id": _STR, "lease": _INT, "reason": _STR}, ["task_id", "lease"]),
     lambda b, a: b.release(a["task_id"], a["lease"], a.get("reason", "released"))),
    ("submit", "Submit deliverable content for a claimed task. Provide content or content_file.",
     _obj({"task_id": _STR, "lease": _INT, "content": _STR, "content_file": _STR,
           "summary": _STR, "evidence": {"type": "array", "items": _STR}},
          ["task_id", "lease", "summary"]),
     lambda b, a: b.submit(a["task_id"], a["lease"], a.get("content"), a.get("content_file"),
                           a["summary"], a.get("evidence"))),
    ("submit_goal", "Deliver the overall goal once all tasks are closed. Provide content or content_file.",
     _obj({"content": _STR, "content_file": _STR, "summary": _STR,
           "evidence": {"type": "array", "items": _STR}}, ["summary"]),
     lambda b, a: b.goal_submit(a.get("content"), a.get("content_file"), a["summary"], a.get("evidence"))),
    ("spawn_agent", "Spawn a peer agent (idempotent by key).",
     _obj({"key": _STR, "reason": _STR, "brief": _STR, "task_id": _STR, "backend": _STR},
          ["key", "reason", "brief"]),
     lambda b, a: b.spawn(a["key"], a["reason"], a["brief"], task_id=a.get("task_id"), backend=a.get("backend"))),
    ("send_message", "Send a message to a peer (to='*' broadcasts), or a task-scoped request with request=true.",
     _obj({"to": _STR, "text": _STR, "task_id": _STR, "request": _BOOL}, ["to", "text"]),
     lambda b, a: b.send(a["to"], a["text"], task_id=a.get("task_id"), request=bool(a.get("request", False)))),
    ("respond_message", "Accept or decline a collaboration request message addressed to you.",
     _obj({"message_id": _INT, "accept": _BOOL, "text": _STR}, ["message_id", "accept", "text"]),
     lambda b, a: b.respond(a["message_id"], bool(a["accept"]), a["text"])),
    ("list_messages", "List unacknowledged messages addressed to you.", _obj({}),
     lambda b, a: b.messages()),
    ("ack_messages", "Acknowledge message IDs so they are no longer delivered as unread.",
     _obj({"ids": {"type": "array", "items": _INT}}, ["ids"]),
     lambda b, a: b.ack(list(a["ids"]))),
    ("wait_for_activity", "Wait (up to 60s) for new board events instead of polling list_tasks.",
     _obj({"after_event_id": _INT, "timeout_sec": _NUM}),
     lambda b, a: b.wait(a.get("after_event_id"), a.get("timeout_sec", 20.0))),
]

TOOLS = [
    {"name": name, "description": desc, "inputSchema": schema}
    for name, desc, schema, _ in _TOOL_SPECS
]
_HANDLERS = {name: (schema, fn) for name, _, schema, fn in _TOOL_SPECS}


def call_tool(board: Board, name: str, arguments: dict[str, Any]) -> tuple[Any, bool]:
    if name not in _HANDLERS:
        raise ValueError(f"Unknown tool {name!r}")
    schema, fn = _HANDLERS[name]
    args = arguments or {}
    if not isinstance(args, dict):
        raise Conflict("tool arguments must be an object")
    missing = [k for k in schema.get("required", []) if k not in args]
    unknown = [k for k in args if k not in schema["properties"]]
    if missing:
        raise Conflict(f"{name} is missing required arguments: {', '.join(missing)}. "
                       f"Accepted arguments: {', '.join(sorted(schema['properties']))}.")
    if unknown:
        raise Conflict(f"{name} got unknown arguments: {', '.join(sorted(unknown))}. "
                       f"Accepted arguments: {', '.join(sorted(schema['properties']))}.")
    try:
        return fn(board, args), True
    except Conflict:
        raise
    except Exception as exc:
        raise Conflict(f"{type(exc).__name__}: {exc}") from exc


class BoardMcpServer:
    def __init__(self, board: Board, stdin=None, stdout=None):
        self.board = board
        self.stdin = stdin if stdin is not None else sys.stdin.buffer
        self.stdout = stdout if stdout is not None else sys.stdout.buffer

    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32600, "message": "invalid JSON-RPC request"}}
        method = message.get("method")
        req_id = message.get("id")
        params = message.get("params") or {}

        def result(value):
            if "id" not in message:
                return None
            return {"jsonrpc": "2.0", "id": req_id, "result": value}

        def error(code, text):
            if "id" not in message:
                return None
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": text}}

        if method == "initialize":
            requested = params.get("protocolVersion")
            return result({"protocolVersion": requested or PROTOCOL_VERSION,
                           "capabilities": {"tools": {"listChanged": False}},
                           "serverInfo": {"name": "selforg-task-board", "version": "1"}})
        if method is None or str(method).startswith("notifications/"):
            return None
        if method == "ping":
            return result({})
        if method == "tools/list":
            return result({"tools": TOOLS})
        if method == "tools/call":
            name = params.get("name")
            if name not in _HANDLERS:
                return error(-32602, f"Unknown tool: {name}")
            try:
                value, ok = call_tool(self.board, name, params.get("arguments") or {})
                payload = json.dumps(value, ensure_ascii=False, default=str)
                return result({"content": [{"type": "text", "text": payload}],
                               "structuredContent": value if isinstance(value, dict) else {"result": value},
                               "isError": not ok})
            except Conflict as exc:
                payload = json.dumps({"error": str(exc)}, ensure_ascii=False)
                return result({"content": [{"type": "text", "text": payload}], "isError": True})
            except Exception as exc:
                payload = json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
                return result({"content": [{"type": "text", "text": payload}], "isError": True})
        return error(-32601, f"Method not found: {method}")

    def serve(self) -> None:
        while True:
            raw = self.stdin.readline()
            if not raw:
                break
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            text = raw.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
                self._write(resp)
                continue
            resp = self.handle(message)
            if resp is not None:
                self._write(resp)

    def _write(self, obj: dict[str, Any]) -> None:
        line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        self.stdout.write(line)
        self.stdout.flush()


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=None)
    parser.add_argument("--agent", default=None)
    args = parser.parse_args()
    try:
        root, agent = resolve_context(args)
    except Conflict as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
    board = Board(root, agent)
    BoardMcpServer(board).serve()


if __name__ == "__main__":
    main()
