"""Coordination task-board operations shared by the CLI and the MCP stdio server.

The Store remains the authority for leases, fencing, and organization gates.
Identity is supplied by the runner (environment variables or MCP server env),
never inferred from free-form model arguments alone.
"""
from __future__ import annotations

import os
from pathlib import Path

from .organization import MODES
from .store import Conflict, Store


def read_organization_skill(mode: str) -> tuple[str, str]:
    if mode not in MODES:
        raise Conflict(f"Unknown organization mode {mode!r}; expected one of {sorted(MODES)}")
    base = (Path(__file__).resolve().parent / "skills" / "organization").resolve()
    skill_file = (base / mode / "SKILL.md").resolve()
    if not skill_file.is_relative_to(base) or not skill_file.is_file():
        raise Conflict(f"Skill file for organization mode {mode!r} is missing")
    return str(skill_file), skill_file.read_text(encoding="utf-8")


class Board:
    def __init__(self, root: Path | str, agent_id: str, *,
                 max_decisions: int | None = None, max_tokens: int | None = None):
        self.store = Store(Path(root))
        self.agent = agent_id
        self.max_decisions = max_decisions if max_decisions is not None else int(os.environ.get("SELFORG_MAX_DECISIONS", "200"))
        self.max_tokens = max_tokens if max_tokens is not None else int(os.environ.get("SELFORG_MAX_TOKENS", "0"))

    @staticmethod
    def _content(content=None, content_file=None) -> str:
        if content_file:
            try:
                return Path(content_file).read_text(encoding="utf-8")
            except OSError as exc:
                raise Conflict(f"Cannot read content_file {content_file!r}: {exc}") from exc
        if content is not None:
            return content
        raise Conflict("provide content or content_file")

    def preflight(self, mode=None, lease_seconds=7200):
        snap = self.store.snapshot(self.agent)
        mode = mode or snap.get("organization", {}).get("mode") or "hybrid"
        skill_path, skill_text = read_organization_skill(mode)
        self.store.log(self.agent, "skill_read", {"mode": mode, "path": skill_path, "chars": len(skill_text)})
        task = next((t for t in snap["tasks"] if t.get("claimable")), None)
        claimed = None
        if task:
            self.store.activate_skill(self.agent, task["kind"])
            claimed = self.store.claim(self.agent, task["id"], lease_seconds=lease_seconds)
        return {"skill_path": skill_path, "mode": mode, "skill": skill_text[:16000],
                "task": claimed, "claimable_before": task["id"] if task else None}

    def status(self):
        snap = self.store.snapshot(self.agent)
        return {"status": snap["status"], "goal": snap["goal"], "tasks": snap["tasks"],
                "mine": snap["mine"], "messages": snap["messages"]}

    def list_tasks(self, all_tasks=False):
        snap = self.store.snapshot(self.agent)
        tasks = snap["tasks"] if all_tasks else [t for t in snap["tasks"] if t["status"] not in {"done", "cancelled"}]
        return {"goal": snap["goal"], "tasks": tasks, "mine": snap["mine"],
                "agents": snap["agents"], "capacity": snap["capacity"]}

    def get_task(self, task_id):
        snap = self.store.snapshot(self.agent)
        task = next((t for t in snap["tasks"] if t["id"] == task_id), None)
        if task is None:
            raise Conflict(f"task not found: {task_id!r}; use list to inspect current task IDs")
        return task

    def activate_skill(self, skill):
        self.store.activate_skill(self.agent, skill)
        return {"ok": True, "skill": skill}

    def create_task(self, key, title, description, acceptance, kind="execute"):
        self.store.activate_skill(self.agent, kind)
        return self.store.create_task(self.agent, key=key, title=title,
                                      description=description, acceptance=acceptance, kind=kind)

    def spawn(self, key, reason, brief, task_id=None, backend=None):
        available = self.store.snapshot(self.agent).get("capacity", {}).get("available_backends", ["default"])
        return self.store.spawn(self.agent, key=key, reason=reason, brief=brief, task_id=task_id,
                                backend=backend, allowed_backends=available,
                                max_decisions=self.max_decisions, max_tokens=self.max_tokens)

    def claim(self, task_id, lease_seconds=7200):
        task = self.get_task(task_id)
        self.store.activate_skill(self.agent, task["kind"])
        return self.store.claim(self.agent, task_id, lease_seconds=lease_seconds)

    def release(self, task_id, lease, reason="released"):
        return self.store.release(self.agent, task_id, lease, reason)

    def submit(self, task_id, lease, content=None, content_file=None, summary="", evidence=None):
        text = self._content(content, content_file)
        return self.store.submit(self.agent, task_id, lease, text, summary, evidence or None)

    def goal_submit(self, content=None, content_file=None, summary="", evidence=None):
        text = self._content(content, content_file)
        return self.store.submit_goal(self.agent, text, summary, evidence or None)

    def send(self, to, text):
        return self.store.send(self.agent, to, text)

    def messages(self):
        return {"messages": self.store.snapshot(self.agent)["messages"]}

    def ack(self, ids):
        self.store.ack(self.agent, ids)
        return {"ok": True}
