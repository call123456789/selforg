"""Kimi Code CLI sub-harness (`kimi --prompt ... --output-format stream-json`, package @moonshot-ai/kimi-code).

Kimi stream-json stdout carries tool calls and text but no token usage; usage is read from the session
`wire.jsonl` journal in `finalize` (same source Harbor's kimi-code adapter uses).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .base import SubAgentEvent, SubAgentSpec, SubHarness, text_of


class KimiCodeSubHarness(SubHarness):
    kind = "kimi"
    default_executable = "kimi"
    prompt_stdin = False
    capabilities = frozenset({"mcp", "session_resume", "skills", "cli_tools"})

    def _home(self, spec: SubAgentSpec, state_dir: Path) -> Path:
        opts = self.merged_options(spec)
        return Path(opts["kimi_home"]) if opts.get("kimi_home") else state_dir / "kimi-home"

    def build_argv(self, spec: SubAgentSpec) -> list[str]:
        opts = self.merged_options(spec)
        argv = [self.executable]
        if spec.session_id or opts.get("continue_last"):
            argv.append("--continue")
        if opts.get("skills_dir"):
            argv += ["--skills-dir", str(opts["skills_dir"])]
        argv += ["--prompt", spec.prompt, "--output-format", "stream-json"]
        return argv + self.extra_args

    def prepare(self, spec: SubAgentSpec, state_dir: Path) -> dict[str, str]:
        home = self._home(spec, state_dir)
        home.mkdir(parents=True, exist_ok=True)
        env = {
            "KIMI_CODE_HOME": str(home),
            "KIMI_DISABLE_TELEMETRY": "true",
            "KIMI_CODE_NO_AUTO_UPDATE": "true",
        }
        if spec.model:
            env["KIMI_MODEL_NAME"] = spec.model
        if spec.mcp_servers:
            servers: dict[str, dict[str, Any]] = {}
            for name, cfg in spec.mcp_servers.items():
                if cfg.get("command"):
                    cmd = cfg["command"]
                    args = list(cfg.get("args") or [])
                    if isinstance(cmd, list) and cmd:
                        cmd, args = str(cmd[0]), [str(x) for x in cmd[1:]] + args
                    entry: dict[str, Any] = {"command": str(cmd), "args": args}
                    if cfg.get("env"):
                        entry["env"] = dict(cfg["env"])
                else:
                    entry = {"url": cfg.get("url")}
                servers[name] = entry
            (home / "mcp.json").write_text(
                json.dumps({"mcpServers": servers}, ensure_ascii=False), encoding="utf-8"
            )
        return env

    def handle_event(self, obj: dict[str, Any], state: dict[str, Any]) -> list[SubAgentEvent]:
        role = obj.get("role")
        if role == "meta":
            if obj.get("type") == "session.resume_hint" and obj.get("session_id"):
                state["session_id"] = obj["session_id"]
                return [SubAgentEvent("session", {"session_id": state["session_id"]})]
            return []
        if role != "assistant":
            return []
        events: list[SubAgentEvent] = []
        text = text_of(obj.get("content"))
        if text:
            state["final_text"] = text
            events.append(SubAgentEvent("message", {"text": text}))
        for tc in obj.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                args = raw_args
            events.append(SubAgentEvent("tool_call", {
                "id": tc.get("id"), "name": fn.get("name"), "args": args,
            }))
        return events

    def finalize(self, spec: SubAgentSpec, state_dir: Path, state: dict[str, Any]) -> None:
        home = self._home(spec, state_dir)
        candidates = sorted(
            home.glob("sessions/*/session_*/agents/main/wire.jsonl"),
            key=lambda p: p.stat().st_mtime if p.exists() else 0,
            reverse=True,
        )
        sid = state.get("session_id")
        chosen = next((p for p in candidates if p.parents[2].name == sid), None) if sid else None
        wire = chosen or (candidates[0] if candidates else None)
        if wire is None:
            return
        state["session_id"] = state["session_id"] or wire.parents[2].name
        seen_step = False
        try:
            with wire.open(encoding="utf-8") as fh:
                for line in fh:
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    kind = obj.get("type")
                    if kind == "context.append_loop_event" and (obj.get("event") or {}).get("type") in {"step.begin", "step.end"}:
                        seen_step = False
                    elif kind in {"turn.prompt", "turn.ended"}:
                        seen_step = False
                    elif kind == "usage.record" and not seen_step:
                        seen_step = True
                        u = obj.get("usage") or {}
                        cr = int(u.get("inputCacheRead") or 0)
                        cc = int(u.get("inputCacheCreation") or 0)
                        state["input_tokens"] += int(u.get("inputOther") or 0) + cr + cc
                        state["cache_tokens"] += cr + cc
                        state["output_tokens"] += int(u.get("output") or 0)
        except OSError:
            return
