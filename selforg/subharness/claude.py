"""Claude Code CLI sub-harness (`claude -p --output-format stream-json`)."""
from __future__ import annotations

import json
from typing import Any

from .base import SubAgentEvent, SubAgentSpec, SubHarness


class ClaudeCodeSubHarness(SubHarness):
    kind = "claude"
    default_executable = "claude"
    prompt_stdin = True
    capabilities = frozenset({"system_prompt", "mcp", "session_resume", "skills", "cli_tools"})

    def build_argv(self, spec: SubAgentSpec) -> list[str]:
        opts = self.merged_options(spec)
        argv = [self.executable, "--verbose", "--output-format", "stream-json", "--print"]
        if spec.system_prompt:
            argv += ["--append-system-prompt", spec.system_prompt]
        if spec.model:
            argv += ["--model", spec.model]
        if opts.get("skip_permissions", True):
            argv.append("--dangerously-skip-permissions")
        if opts.get("bare"):
            argv.append("--bare")
        if spec.mcp_servers:
            payload = json.dumps({"mcpServers": spec.mcp_servers}, ensure_ascii=False, separators=(",", ":"))
            argv += ["--mcp-config", payload]
            if opts.get("strict_mcp", True):
                argv.append("--strict-mcp-config")
        disallowed = opts.get("disallowed_tools") or []
        if disallowed:
            argv += ["--disallowedTools", ",".join(disallowed)]
        if spec.session_id:
            argv += ["--resume", spec.session_id]
        return argv + self.extra_args

    def skip_raw_line(self, line: str) -> bool:
        return super().skip_raw_line(line) or (
            '"subtype":"thinking_tokens"' in line or '"subtype": "thinking_tokens"' in line
        )

    def handle_event(self, obj: dict[str, Any], state: dict[str, Any]) -> list[SubAgentEvent]:
        kind = obj.get("type")
        if kind == "system":
            sid = obj.get("session_id")
            if sid:
                state["session_id"] = sid
            if obj.get("subtype") not in (None, "init"):
                return []
            return [SubAgentEvent("session", {"session_id": state["session_id"]})]
        if kind == "assistant":
            msg = obj.get("message") or {}
            content = msg.get("content") or []
            events: list[SubAgentEvent] = []
            texts = []
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text"):
                    texts.append(block["text"])
                elif block.get("type") == "tool_use":
                    events.append(SubAgentEvent("tool_call", {
                        "id": block.get("id"), "name": block.get("name"), "args": block.get("input"),
                    }))
            text = "".join(texts)
            if text:
                state["final_text"] = text
                events.append(SubAgentEvent("message", {"text": text}))
            return events
        if kind == "result":
            usage = obj.get("usage") or {}
            inp = int(usage.get("input_tokens") or 0)
            cr = int(usage.get("cache_read_input_tokens") or 0)
            cc = int(usage.get("cache_creation_input_tokens") or 0)
            state["input_tokens"] = inp + cr + cc
            state["cache_tokens"] = cr + cc
            state["output_tokens"] = int(usage.get("output_tokens") or 0)
            if obj.get("total_cost_usd") is not None:
                state["cost_usd"] = float(obj["total_cost_usd"])
            if obj.get("result") is not None:
                state["final_text"] = obj["result"]
            if obj.get("session_id"):
                state["session_id"] = obj["session_id"]
            state["is_error"] = bool(obj.get("is_error"))
            if state["is_error"]:
                state["error"] = str(obj.get("result") or "claude error result")[:1000]
            return [
                SubAgentEvent("usage", {"input_tokens": state["input_tokens"],
                                        "cache_tokens": state["cache_tokens"],
                                        "output_tokens": state["output_tokens"],
                                        "cost_usd": state["cost_usd"]}),
                SubAgentEvent("finished", {"is_error": state["is_error"]}),
            ]
        return []
