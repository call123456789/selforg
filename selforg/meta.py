"""Meta-harness orchestrator: coordinates sub-harness agents via StateBackend + SubHarness ports.

Decoupled from both storage implementation (StateBackend) and inner CLI harness
(SubHarness). SQLite and SQLite-backed Store gates are reached only through the
injected StateBackend.
"""
from __future__ import annotations

from dataclasses import replace

import asyncio
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any, Callable

from .coord import Board, read_organization_skill
from .state_port import StateBackend
from .store import Conflict
from .subharness import SubAgentEvent, SubAgentResult, SubAgentSpec, SubHarness, create_subharness

HARNESS_ROOT = str(Path(__file__).resolve().parent.parent)
SKILLS_DIR = Path(__file__).resolve().parent / "skills"


def _skill_text(name: str) -> str:
    path = SKILLS_DIR / "organization" / name / "SKILL.md"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def workspace_for_agent(root: Path, agent_id: str, shared: bool) -> Path:
    path = root / ("shared" if shared else agent_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


class MetaRunner:
    def __init__(self, run_dir: Path | str, backend: StateBackend, config: dict[str, Any],
                 *, subharness_factory: Callable[[str], SubHarness] | None = None):
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.backend = backend
        self.config = config
        self.subharness_factory = subharness_factory or (
            lambda kind: create_subharness(kind, **(config.get("subharness_options") or {}))
        )
        self.mode = config.get("organization") or "hybrid"
        self.kind = config.get("subharness") or "pi"
        self.shared_workspace = bool(config.get("shared_workspace", True))
        self.workspace_root = Path(config["workspace_root"]) if config.get("workspace_root") else self.run_dir / "work"
        self.shared_workspace_dir = Path(config["workspace_dir"]) if config.get("workspace_dir") else None
        self.max_seconds = float(config.get("max_seconds", 1800))
        self.max_tokens = int(config.get("max_tokens", 0) or 0)
        self.max_decisions = int(config.get("max_decisions", 10000))
        self.max_agents = int(config.get("max_agents", 8))
        self.goal_text = config.get("goal")
        self.acceptance = config.get("acceptance", "")
        self.reason = "not_started"
        self.usage_by_agent: dict[str, dict[str, Any]] = {}
        self.usage_cursor: dict[str, dict[str, float]] = {}
        self.cost_usd: float | None = None
        self.started: set[str] = set()
        self.results: dict[str, Any] = {}
        self.agent_outcomes: dict[str, dict[str, Any]] = {}
        self.tasks: dict[str, asyncio.Task] = {}

    def prepare(self) -> None:
        snap = self.backend.snapshot()
        goal = snap.get("goal") or {}
        if self.goal_text is not None and not goal.get("description"):
            self.backend.initialize(self.goal_text, self.acceptance or self.goal_text,
                                    max_agents=self.max_agents, organization=self.mode)
        max_agents = 1 if self.mode == "single" else self.max_agents
        if not snap.get("agents"):
            workers = 1 if self.mode in {"single", "centralized"} else max(1, int(self.config.get("workers", 1)))
            seeds = [{"id": f"agent-{i + 1}", "backend_profile": "default"} for i in range(workers)]
            self.backend.seed_agents(seeds, max_agents=max_agents,
                                     available_backends=[self.kind], organization=self.mode)
        self.backend.set_status("running")
        snap = self.backend.snapshot()
        if self.mode != "single" and not snap.get("tasks"):
            board = Board(self.backend, "agent-1")
            try:
                board.create_task(
                    "goal-task", "Complete the goal",
                    (self.goal_text or goal.get("description") or "") + "\nAcceptance: " + (self.acceptance or goal.get("acceptance", "")),
                    self.acceptance or goal.get("acceptance", "Goal acceptance criteria met"),
                    kind="execute",
                )
            except Conflict as exc:
                self.backend.log("harness", "meta_task_seed_failed", {"error": str(exc)})

    def build_prompt(self, agent_row: dict[str, Any]) -> str:
        agent_id = agent_row["id"]
        snap = self.backend.snapshot(agent_id)
        goal = snap["goal"]
        lines = [
            f"You are {agent_id} in selforg meta-harness (organization={self.mode}, sub-harness={self.kind}).",
            f"Goal: {goal.get('description', '')}",
            f"Acceptance criteria: {goal.get('acceptance', '')}",
        ]
        if self.mode != "single":
            if agent_row.get("task_id"):
                lines.append(f"Your assigned task_id is {agent_row['task_id']}. Claim it first before editing files.")
            if agent_row.get("brief"):
                lines.append(f"Your work brief: {agent_row['brief']}")
            if agent_row.get("parent_id"):
                lines.append(f"You were spawned by {agent_row['parent_id']}.")
            if self.mode == "hybrid":
                path, org_skill = read_organization_skill(self.mode, invited=bool(agent_row.get("parent_id")))
                self.backend.log(agent_id, "guide_loaded", {"file": Path(path).name, "chars": len(org_skill)})
                lines.append("Workspace: " + ("shared with peers." if self.shared_workspace else "private to you."))
            else:
                org_skill = _skill_text(self.mode)
            if org_skill:
                heading = "Organization guidance:" if self.mode == "hybrid" else "Organization rules and runbook:"
                lines += ["", heading, org_skill]

        harness = self.subharness_factory(self.kind)
        if self.mode != "single":
            if "mcp" in harness.capabilities:
                lines += [
                    "",
                    "Coordination tools: use the native MCP tools from server `board` "
                    "(list_tasks, get_task, claim_task, submit, submit_goal, create_task, spawn_agent, "
                    "send_message, respond_message, list_messages, ack_messages, wait_for_activity, preflight). "
                    "Your agent identity and run directory are already bound to that MCP server.",
                    "Legacy tool names in the runbook map to these board tools (claim_task -> claim_task, "
                    "submit -> submit, submit_goal -> submit_goal, spawn_agent -> spawn_agent, send_message -> send_message).",
                ]
            else:
                cli = f"{sys.executable} -m selforg.coord_cli"
                lines += [
                    "",
                    f"Coordination CLI (run via your bash/shell tool): {cli} <command>",
                    f"Environment variables SELFORG_ROOT={self.run_dir} and SELFORG_AGENT_ID={agent_id} are already set; "
                    "do not override them or pass another agent's identity.",
                    "Commands: preflight, list, get --task ID, claim --task ID, submit --task ID --lease N --summary S --content C, "
                    "create --key K --title T --description D --acceptance A, spawn --key K --reason R --brief B, "
                    "send --to ID --text T, messages, goal-submit --summary S --content C, wait --after-id N --timeout-sec 20.",
                ]
            lines.append("When you finish a claimed task, submit it. When all tasks are closed and acceptance holds, deliver with submit_goal / goal-submit.")
        else:
            single_skill = _skill_text("single-native")
            if single_skill:
                lines += ["", "Organization rules and runbook:", single_skill]
            lines.append("Complete the task directly in your current workspace directory and leave the final files there.")

        if self.config.get("extra_instructions"):
            lines += ["", str(self.config["extra_instructions"])]
        return "\n".join(lines)

    def mcp_servers_for(self, agent_id: str, harness: SubHarness) -> dict[str, Any]:
        if "mcp" not in harness.capabilities:
            return {}
        return {
            "board": {
                "command": sys.executable,
                "args": ["-m", "selforg.mcp_board"],
                "env": {
                    "SELFORG_ROOT": str(self.run_dir),
                    "SELFORG_AGENT_ID": agent_id,
                    "PYTHONPATH": HARNESS_ROOT,
                    "SELFORG_MAX_DECISIONS": str(self.max_decisions),
                    "SELFORG_MAX_TOKENS": str(self.max_tokens),
                },
            }
        }

    def _handle_event(self, agent_id: str, ev: SubAgentEvent) -> None:
        if ev.kind == "usage":
            cursor = self.usage_cursor.setdefault(agent_id, {"input_tokens": 0.0, "output_tokens": 0.0, "cost_usd": 0.0})
            cur_in = float(ev.data.get("input_tokens", 0))
            cur_out = float(ev.data.get("output_tokens", 0))
            new_in = max(0, int(cur_in - cursor["input_tokens"]))
            new_out = max(0, int(cur_out - cursor["output_tokens"]))
            cursor["input_tokens"] = cur_in
            cursor["output_tokens"] = cur_out
            if ev.data.get("cost_usd") is not None:
                cur_c = float(ev.data["cost_usd"])
                self.cost_usd = (self.cost_usd or 0.0) + max(0.0, cur_c - cursor["cost_usd"])
                cursor["cost_usd"] = cur_c
            totals = self.usage_by_agent.get(agent_id, {"input_tokens": 0, "output_tokens": 0})
            self.usage_by_agent[agent_id] = {
                "input_tokens": totals["input_tokens"] + new_in,
                "output_tokens": totals["output_tokens"] + new_out,
            }
            if new_in or new_out:
                self.backend.record_usage(agent_id, {"input_tokens": new_in, "output_tokens": new_out})
        elif ev.kind == "tool_call":
            self.backend.log(agent_id, "sub_tool_call", {"tool": ev.data.get("name")})
        elif ev.kind == "message":
            self.backend.log(agent_id, "sub_message", {"preview": str(ev.data.get("text", ""))[:300]})
        elif ev.kind == "error":
            self.backend.log(agent_id, "sub_error", {"error": str(ev.data.get("error", ""))[:500]})

    def _usage_totals(self) -> dict[str, int]:
        return {
            "input_tokens": sum(u["input_tokens"] for u in self.usage_by_agent.values()),
            "output_tokens": sum(u["output_tokens"] for u in self.usage_by_agent.values()),
        }

    def agent_workspace(self, agent_id: str) -> Path:
        if self.shared_workspace and self.shared_workspace_dir is not None:
            self.shared_workspace_dir.mkdir(parents=True, exist_ok=True)
            return self.shared_workspace_dir
        return workspace_for_agent(self.workspace_root, agent_id, self.shared_workspace)

    def _start_agent(self, row: dict[str, Any], deadline: float) -> None:
        agent_id = row["id"]
        harness = self.subharness_factory(self.kind)
        ws = self.agent_workspace(agent_id)
        remaining = max(1.0, deadline - time.monotonic())
        spec = SubAgentSpec(
            agent_id=agent_id,
            prompt=self.build_prompt(row),
            workspace=ws,
            model=str(row.get("model") or self.config.get("model") or ""),
            thinking=str(self.config.get("thinking") or ""),
            timeout_sec=remaining,
            mcp_servers={} if self.mode == "single" else self.mcp_servers_for(agent_id, harness),
            env={
                "SELFORG_ROOT": str(self.run_dir),
                "SELFORG_AGENT_ID": agent_id,
                "PYTHONPATH": HARNESS_ROOT + ((":" + os.environ["PYTHONPATH"]) if os.environ.get("PYTHONPATH") else ""),
                "SELFORG_MAX_DECISIONS": str(self.max_decisions),
                "SELFORG_MAX_TOKENS": str(self.max_tokens),
            },
            log_path=self.run_dir / f"subharness-{agent_id}.jsonl",
            backend_options=dict(self.config.get("backend_options") or {}),
        )
        if self.mode == "hybrid":
            spec.prompt += f"\nShared time remaining at launch: {round(remaining)} seconds."
            spec.env["SELFORG_TEAM_DEADLINE"] = str(deadline)
            spec.env["SELFORG_PYTHON"] = sys.executable
            if "board" in spec.mcp_servers:
                spec.mcp_servers["board"]["env"]["SELFORG_TEAM_DEADLINE"] = str(deadline)
        self.backend.agent_state(agent_id, "running")
        self.started.add(agent_id)

        max_attempts = 1 + max(0, int(self.config.get("subharness_retries", 1)))
        attempt_no = [0]

        async def runner():
            nonlocal_result = None
            for attempt in range(1, max_attempts + 1):
                self.usage_cursor[agent_id] = {"input_tokens": 0.0, "output_tokens": 0.0, "cost_usd": 0.0}
                attempt_no[0] = attempt
                cur_spec = spec if attempt == 1 else replace(
                    spec, session_id=None, append_log=True,
                    prompt=spec.prompt + (
                        "\n\n[Recovery notice: your previous process exited with an error before finishing. "
                        "Files already written are still in your workspace/board; inspect current state first "
                        "and continue from there instead of restarting from scratch.]"
                    ),
                )
                try:
                    result = await harness.run(cur_spec, on_event=lambda ev: self._handle_event(agent_id, ev))
                    self.results[agent_id] = result
                    self.agent_outcomes[agent_id] = {"status": result.status, "exit_code": result.exit_code,
                                                    "attempts": attempt, "error": (result.error or "")[:300]}
                    self.backend.log(agent_id, "subharness_exit", {
                        "attempt": attempt, "status": result.status, "exit_code": result.exit_code,
                        "error": (result.error or "")[:500],
                        "stderr_head": (result.stderr_tail or "")[:800],
                        "stderr_tail": (result.stderr_tail or "")[-3000:],
                    })
                    if result.status != "error" or attempt == max_attempts or time.monotonic() >= deadline:
                        self.backend.agent_state(agent_id, "done" if result.status == "completed" else "error",
                                                 None if result.status == "completed" else (result.error or result.status))
                        return
                    self.backend.log(agent_id, "subharness_retry", {
                        "attempt": attempt, "error": (result.error or "")[:300], "stderr_tail": (result.stderr_tail or "")[-1000:],
                    })
                    await asyncio.sleep(min(float(self.config.get("subharness_retry_delay", 2.0)), max(0.0, deadline - time.monotonic())))
                except asyncio.CancelledError:
                    self.agent_outcomes[agent_id] = {"status": "cancelled", "attempts": attempt}
                    self.backend.agent_state(agent_id, "cancelled")
                    raise
                except Exception as exc:
                    self.results[agent_id] = exc
                    self.agent_outcomes[agent_id] = {"status": "exception", "attempts": attempt, "error": str(exc)[:300]}
                    self.backend.agent_state(agent_id, "error", str(exc)[:500])
                    self.backend.log(agent_id, "subharness_exception", {"error": str(exc)[:500]})
                    return

        self.tasks[agent_id] = asyncio.create_task(runner(), name=f"subharness-{agent_id}")

    def _snapshot_submitted(self) -> Path | None:
        src = self.shared_workspace_dir if (self.shared_workspace and self.shared_workspace_dir is not None) else (
            self.workspace_root / "shared" if self.shared_workspace else self.workspace_root)
        dst = self.run_dir / "submitted"
        if not src.exists():
            return None
        if dst.exists():
            shutil.rmtree(dst)
        dst.mkdir(parents=True)
        target = dst / "work" / "shared"
        shutil.copytree(src, target, ignore=shutil.ignore_patterns(".selforg-subharness", "pi-session-*", "native-*"))
        (dst / "READY").write_text("submitted workspace snapshot\n", encoding="utf-8")
        return dst

    async def run(self) -> dict[str, Any]:
        self.prepare()
        started_at = time.monotonic()
        deadline = started_at + self.max_seconds
        snap = self.backend.snapshot()
        for row in snap["agents"]:
            self._start_agent(row, deadline)

        while True:
            snap = self.backend.snapshot()
            if snap["goal"]["status"] == "done":
                self.reason = "completed"
                break
            totals = self._usage_totals()
            if self.max_tokens and totals["input_tokens"] + totals["output_tokens"] >= self.max_tokens:
                self.reason = "budget_exhausted"
                break
            if time.monotonic() >= deadline:
                self.reason = "time_budget_exhausted"
                break
            for row in snap["agents"]:
                if row["id"] not in self.started and row["id"] not in self.tasks:
                    self._start_agent(row, deadline)
            pending = [t for t in self.tasks.values() if not t.done()]
            if not pending:
                if self.mode == "single":
                    clean = bool(self.agent_outcomes) and all(
                        o.get("status") == "completed" for o in self.agent_outcomes.values()
                    )
                    self.reason = "completed" if clean else "subharness_error"
                else:
                    self.reason = "native_finished_incomplete"
                break
            await asyncio.wait(pending, timeout=min(0.5, max(0.05, deadline - time.monotonic())),
                               return_when=asyncio.FIRST_COMPLETED)

        grace_sec = float(self.config.get("shutdown_grace_seconds", 8.0))
        if self.reason == "completed" and grace_sec > 0:
            pending_at_end = [t for t in self.tasks.values() if not t.done()]
            if pending_at_end:
                await asyncio.wait(pending_at_end, timeout=grace_sec)
        for task in self.tasks.values():
            if not task.done():
                task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks.values(), return_exceptions=True)

        snap = self.backend.snapshot()
        if snap["goal"]["status"] == "done":
            self.reason = "completed"
            self.backend.set_status("completed")
            if self.mode != "single":
                self._snapshot_submitted()
        elif self.mode == "single" and self.reason == "completed":
            self.backend.set_status("completed")
        else:
            self.backend.set_status("paused")
        self.backend.log("harness", "runner_stopped", {"reason": self.reason, "meta": True})
        try:
            self.backend.export()
        except Exception as exc:
            self.backend.log("harness", "meta_export_failed", {"error": str(exc)[:300]})
        totals = self._usage_totals()
        return {
            "status": self.backend.snapshot()["status"],
            "reason": self.reason,
            "elapsed_seconds": round(time.monotonic() - started_at, 3),
            "usage": totals,
            "cost_usd": round(self.cost_usd, 6) if self.cost_usd is not None else None,
            "agents_started": len(self.started),
            "agent_results": self.agent_outcomes,
            "run_dir": str(self.run_dir),
        }
