"""Codex CLI sub-harness (`codex exec --json`, prompt via stdin)."""
from __future__ import annotations

import json
from typing import Any

from .base import SubAgentEvent, SubAgentSpec, SubHarness


def _toml(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(str(k), ensure_ascii=False)} = {_toml(v)}" for k, v in value.items()) + "}"
    raise TypeError(f"unsupported codex config value: {type(value).__name__}")


class CodexSubHarness(SubHarness):
    kind = "codex"
    default_executable = "codex"
    prompt_stdin = True
    capabilities = frozenset({"mcp", "session_resume", "thinking", "cli_tools"})

    def build_argv(self, spec: SubAgentSpec) -> list[str]:
        opts = self.merged_options(spec)
        argv = [self.executable, "exec"]
        if spec.session_id:
            argv += ["resume", spec.session_id]
        elif opts.get("continue_last"):
            argv += ["resume", "--last"]
        if opts.get("bypass_sandbox", True):
            argv.append("--dangerously-bypass-approvals-and-sandbox")
        argv.append("--skip-git-repo-check")
        if spec.model:
            argv += ["--model", spec.model]
        argv.append("--json")
        if spec.thinking and spec.thinking != "off":
            argv += ["-c", f"model_reasoning_effort={_toml(spec.thinking)}"]
        for name, cfg in (spec.mcp_servers or {}).items():
            prefix = f"mcp_servers.{name}"
            cmd = cfg.get("command")
            args = list(cfg.get("args") or [])
            if isinstance(cmd, list) and cmd:
                argv += ["-c", f"{prefix}.command={_toml(str(cmd[0]))}",
                         "-c", f"{prefix}.args={_toml([str(x) for x in cmd[1:]] + args)}"]
            elif cmd:
                argv += ["-c", f"{prefix}.command={_toml(str(cmd))}",
                         "-c", f"{prefix}.args={_toml(args)}"]
            if cfg.get("url"):
                argv += ["-c", f"{prefix}.url={_toml(str(cfg['url']))}"]
            if cfg.get("env"):
                argv += ["-c", f"{prefix}.env={_toml(dict(cfg['env']))}"]
        for key, value in (opts.get("config") or {}).items():
            argv += ["-c", f"{key}={_toml(value)}"]
        return argv + self.extra_args + ["--", "-"]

    def handle_event(self, obj: dict[str, Any], state: dict[str, Any]) -> list[SubAgentEvent]:
        kind = obj.get("type")
        if kind == "thread.started":
            state["session_id"] = obj.get("thread_id") or state["session_id"]
            return [SubAgentEvent("session", {"session_id": state["session_id"]})]
        if kind == "item.completed":
            item = obj.get("item") or {}
            itype = item.get("type")
            if itype == "agent_message":
                text = str(item.get("text") or "")
                if text:
                    state["final_text"] = text
                    return [SubAgentEvent("message", {"text": text})]
            elif itype in {"command_execution", "mcp_tool_call", "function_call", "local_shell_call"}:
                return [SubAgentEvent("tool_call", {
                    "id": item.get("id"), "name": itype,
                    "args": item.get("command") or item.get("arguments") or item.get("name"),
                })]
            return []
        if kind == "turn.completed":
            usage = obj.get("usage") or {}
            state["input_tokens"] += int(usage.get("input_tokens") or 0)
            state["cache_tokens"] += int(usage.get("cached_input_tokens") or 0)
            state["output_tokens"] += int(usage.get("output_tokens") or 0)
            return [SubAgentEvent("usage", {"input_tokens": state["input_tokens"],
                                            "cache_tokens": state["cache_tokens"],
                                            "output_tokens": state["output_tokens"]})]
        if kind == "turn.failed":
            msg = str(obj.get("error") or obj.get("message") or "codex turn failed")
            state["error"] = msg[:1000]
            return [SubAgentEvent("error", {"error": msg[:1000]})]
        if kind == "error":
            msg = str(obj.get("message") or obj)
            state["last_error"] = msg[:1000]
            return [SubAgentEvent("error", {"error": msg[:1000]})]
        return []
