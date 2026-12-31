"""Pi coding agent sub-harness (`pi -p --mode json`).

Pi has no native MCP flag; coordination tools are provided via Bash CLI or a Pi extension (`--extension`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .base import SubAgentEvent, SubAgentSpec, SubHarness, text_of


class PiSubHarness(SubHarness):
    kind = "pi"
    default_executable = "pi"
    prompt_stdin = False
    capabilities = frozenset({"system_prompt", "thinking", "session_resume", "skills", "cli_tools"})

    def build_argv(self, spec: SubAgentSpec) -> list[str]:
        opts = self.merged_options(spec)
        argv = [self.executable, "--print", "--mode", "json"]
        if spec.model:
            argv += ["--model", spec.model]
        if spec.thinking:
            argv += ["--thinking", spec.thinking]
        if spec.system_prompt:
            argv += ["--append-system-prompt", spec.system_prompt]
        if opts.get("session_dir"):
            argv += ["--session-dir", str(opts["session_dir"])]
        if spec.session_id:
            argv += ["--session", spec.session_id]
        elif opts.get("ephemeral", True):
            argv.append("--no-session")
        if opts.get("no_context_files"):
            argv.append("--no-context-files")
        if opts.get("no_extensions"):
            argv.append("--no-extensions")
        for skill in opts.get("skills") or []:
            argv += ["--skill", str(skill)]
        for ext in opts.get("extensions") or []:
            argv += ["--extension", str(ext)]
        if spec.env.get("SELFORG_TEAM_DEADLINE") and opts.get("hybrid_status", not opts.get("no_extensions")):
            argv += ["--extension", str(Path(__file__).with_name("team_status.ts"))]
        return argv + self.extra_args + [spec.prompt]

    def handle_event(self, obj: dict[str, Any], state: dict[str, Any]) -> list[SubAgentEvent]:
        kind = obj.get("type")
        if kind == "session":
            state["session_id"] = obj.get("id") or state["session_id"]
            return [SubAgentEvent("session", {"session_id": state["session_id"]})]
        if kind == "tool_execution_start":
            return [SubAgentEvent("tool_call", {
                "id": obj.get("toolCallId"), "name": obj.get("toolName"), "args": obj.get("args"),
            })]
        if kind == "message_end":
            msg = obj.get("message") or {}
            if msg.get("role") != "assistant":
                return []
            events: list[SubAgentEvent] = []
            text = text_of(msg.get("content"))
            if text:
                state["final_text"] = text
                events.append(SubAgentEvent("message", {"text": text}))
            u = msg.get("usage") or {}
            inp = int(u.get("input") or 0)
            out = int(u.get("output") or 0)
            cr = int(u.get("cacheRead") or 0)
            cw = int(u.get("cacheWrite") or 0)
            state["input_tokens"] += inp + cr + cw
            state["cache_tokens"] += cr + cw
            state["output_tokens"] += out
            cost = (u.get("cost") or {}).get("total")
            if cost is not None:
                state["cost_usd"] = (state["cost_usd"] or 0.0) + float(cost)
            events.append(SubAgentEvent("usage", {"input_tokens": state["input_tokens"],
                                                  "cache_tokens": state["cache_tokens"],
                                                  "output_tokens": state["output_tokens"],
                                                  "cost_usd": state["cost_usd"]}))
            if msg.get("stopReason") == "error":
                state["error"] = str(msg.get("errorMessage") or "pi assistant error")[:1000]
                events.append(SubAgentEvent("error", {"error": state["error"]}))
            return events
        if kind == "agent_end":
            return [SubAgentEvent("finished", {})]
        return []
