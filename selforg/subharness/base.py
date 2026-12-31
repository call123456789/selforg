"""Sub-agent harness abstraction: selforg meta-harness is decoupled from the inner CLI harness."""
from __future__ import annotations

import asyncio
import inspect
import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from .process import run_streaming


@dataclass
class SubAgentSpec:
    agent_id: str
    prompt: str
    workspace: Path | str
    model: str = ""
    thinking: str = ""
    system_prompt: str | None = None
    timeout_sec: float = 1800.0
    mcp_servers: dict[str, dict[str, Any]] = field(default_factory=dict)
    session_id: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    log_path: Path | str | None = None
    backend_options: dict[str, Any] = field(default_factory=dict)
    inherit_env: bool = True
    append_log: bool = False


@dataclass
class SubAgentEvent:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class SubAgentResult:
    status: str
    exit_code: int | None
    final_text: str = ""
    session_id: str | None = None
    input_tokens: int = 0
    cache_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    trajectory_path: str | None = None
    stderr_tail: str = ""
    error: str | None = None


EventCallback = Callable[[SubAgentEvent], Any | Awaitable[Any]]


class SubHarness(ABC):
    kind: str = "base"
    capabilities: frozenset[str] = frozenset()

    def __init__(self, executable: str | None = None, extra_args: list[str] | None = None,
                 **options: Any):
        self.executable = executable or self.default_executable
        self.extra_args = list(extra_args or [])
        self.options = options

    default_executable: str = ""

    @abstractmethod
    def build_argv(self, spec: SubAgentSpec) -> list[str]:
        """Pure command-line construction; prompt transport handled by prompt_stdin."""

    prompt_stdin = False

    def skip_raw_line(self, line: str) -> bool:
        return ('"type":"message_update"' in line or '"type": "message_update"' in line
                or '"type":"tool_execution_update"' in line or '"type": "tool_execution_update"' in line)

    def stdin_text(self, spec: SubAgentSpec) -> str | None:
        return spec.prompt if self.prompt_stdin else None

    def prepare(self, spec: SubAgentSpec, state_dir: Path) -> dict[str, str]:
        return {}

    @abstractmethod
    def handle_event(self, obj: dict[str, Any], state: dict[str, Any]) -> list[SubAgentEvent]:
        """Parse one stdout JSON object, update run state, and emit normalized events."""

    def finalize(self, spec: SubAgentSpec, state_dir: Path, state: dict[str, Any]) -> None:
        return

    def merged_options(self, spec: SubAgentSpec) -> dict[str, Any]:
        return {**self.options, **(spec.backend_options or {})}

    def state_dir_for(self, spec: SubAgentSpec) -> Path:
        if spec.log_path is not None:
            path = Path(spec.log_path).resolve().parent / f"{Path(spec.log_path).stem}.state"
        else:
            path = Path(spec.workspace) / ".selforg-subharness" / spec.agent_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    async def run(self, spec: SubAgentSpec, on_event: EventCallback | None = None) -> SubAgentResult:
        state_dir = self.state_dir_for(spec)
        extra_env = self.prepare(spec, state_dir)
        env = dict(os.environ) if spec.inherit_env else {}
        env.update(extra_env)
        env.update(spec.env or {})
        log_path = Path(spec.log_path) if spec.log_path else state_dir / "trajectory.jsonl"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        state: dict[str, Any] = {
            "session_id": spec.session_id, "final_text": "", "input_tokens": 0,
            "cache_tokens": 0, "output_tokens": 0, "cost_usd": None,
            "is_error": False, "error": None,
        }

        async def emit(ev: SubAgentEvent) -> None:
            if on_event is None:
                return
            out = on_event(ev)
            if inspect.isawaitable(out):
                await out

        async def on_line(line: str) -> None:
            if self.skip_raw_line(line):
                return
            stripped = line.strip()
            if not stripped:
                return
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                await emit(SubAgentEvent("output", {"text": stripped[:4000]}))
                return
            if isinstance(obj, dict):
                for ev in self.handle_event(obj, state):
                    await emit(ev)

        returncode = None
        stderr_tail = ""
        timed_out = False
        try:
            outcome = await run_streaming(
                self.build_argv(spec), cwd=Path(spec.workspace), env=env,
                timeout_sec=float(spec.timeout_sec), on_line=on_line,
                stdin_text=self.stdin_text(spec), log_path=log_path,
                append_log=spec.append_log,
                keep_raw_line=lambda line: not self.skip_raw_line(line),
            )
            returncode, stderr_tail, timed_out = outcome.returncode, outcome.stderr_tail, outcome.timed_out
        except asyncio.CancelledError:
            raise
        self.finalize(spec, state_dir, state)
        if timed_out:
            status = "timeout"
        elif returncode != 0 or state["is_error"] or state["error"]:
            status = "error"
        else:
            status = "completed"
        return SubAgentResult(
            status=status,
            exit_code=returncode,
            final_text=str(state["final_text"] or ""),
            session_id=state["session_id"],
            input_tokens=int(state["input_tokens"] or 0),
            cache_tokens=int(state["cache_tokens"] or 0),
            output_tokens=int(state["output_tokens"] or 0),
            cost_usd=state["cost_usd"],
            trajectory_path=str(log_path),
            stderr_tail=stderr_tail,
            error=state["error"] or (None if status != "error" else f"exit_code={returncode}"),
        )


def opt(harness: SubHarness, spec: SubAgentSpec, key: str, default: Any = None) -> Any:
    opts = harness.merged_options(spec)
    return opts.get(key, default)


def text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""
