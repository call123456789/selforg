"""Coordination task-board operations shared by the CLI and the MCP stdio server.

The Store remains the authority for leases, fencing, and organization gates.
Identity is supplied by the runner (environment variables or MCP server env),
never inferred from free-form model arguments alone.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from .organization import MODES
from .state_port import SQLiteStateBackend, StateBackend
from .store import Conflict


def read_organization_skill(mode: str, *, invited: bool = False) -> tuple[str, str]:
    if mode not in MODES:
        raise Conflict(f"Unknown organization mode {mode!r}; expected one of {sorted(MODES)}")
    base = (Path(__file__).resolve().parent / "skills" / "organization").resolve()
    filename = "peer.md" if mode == "hybrid" and invited else "SKILL.md"
    skill_file = (base / mode / filename).resolve()
    if not skill_file.is_relative_to(base) or not skill_file.is_file():
        raise Conflict(f"Skill file for organization mode {mode!r} is missing")
    return str(skill_file), skill_file.read_text(encoding="utf-8")


class Board:
    def __init__(self, backend: StateBackend | Path | str, agent_id: str, *,
                 max_decisions: int | None = None, max_tokens: int | None = None):
        self.backend: StateBackend = (
            SQLiteStateBackend(Path(backend)) if isinstance(backend, (str, os.PathLike)) else backend
        )
        self.agent = agent_id
        self.max_decisions = max_decisions if max_decisions is not None else int(os.environ.get("SELFORG_MAX_DECISIONS", "200"))
        self.max_tokens = max_tokens if max_tokens is not None else int(os.environ.get("SELFORG_MAX_TOKENS", "0"))

    @staticmethod
    def _content(content=None, content_file=None) -> str:
        if content is not None and content_file:
            raise Conflict("provide exactly one of content or content_file, not both")
        if content_file:
            try:
                return Path(content_file).read_text(encoding="utf-8")
            except OSError as exc:
                raise Conflict(f"Cannot read content_file {content_file!r}: {exc}") from exc
        if content is not None:
            return content
        raise Conflict("provide content or content_file")

    def preflight(self, mode=None, lease_seconds=7200):
        snap = self.backend.snapshot(self.agent)
        mode = mode or snap.get("organization", {}).get("mode") or "hybrid"
        me = next((a for a in snap["agents"] if a["id"] == self.agent), {})
        invited = bool(me.get("parent_id") and snap.get("organization", {}).get("mode") == "hybrid")
        skill_path, skill_text = read_organization_skill(mode, invited=invited)
        self.backend.log(self.agent, "skill_read", {"mode": mode, "path": skill_path, "chars": len(skill_text)})
        # An invitation is scoped. A direct brief is sufficient without taking
        # the goal or another peer's work. Explicit claims are still available.
        task = next((t for t in snap["tasks"] if t.get("claimable")
                     and (not invited or t["id"] == me.get("task_id"))), None)
        claimed = None
        if task and not snap["mine"]:
            self.backend.activate_skill(self.agent, task["kind"])
            claimed = self.backend.claim(self.agent, task["id"], lease_seconds=lease_seconds)
        return {"skill_path": skill_path, "mode": mode, "skill": skill_text[:16000],
                "task": claimed, "claimable_before": task["id"] if task else None}

    def status(self):
        snap = self.backend.snapshot(self.agent)
        return {"status": snap["status"], "goal": snap["goal"], "tasks": snap["tasks"],
                "mine": snap["mine"], "messages": snap["messages"]}

    def list_tasks(self, all_tasks=False, *, brief=False):
        snap = self.backend.snapshot(self.agent)
        tasks = snap["tasks"] if all_tasks else [t for t in snap["tasks"] if t["status"] not in {"done", "cancelled"}]
        if brief:
            def fields(row, keys):
                return {k: row.get(k) for k in keys}
            result = {
                "goal": fields(snap["goal"], ("id", "status")),
                "tasks": [fields(t, ("id", "status", "owner", "lease", "claimable"))
                          | {"title": t.get("title", "")[:100]} for t in tasks],
                "agents": [fields(a, ("id", "status", "parent_id", "task_id"))
                           | {"brief": (a.get("brief") or "")[:150]} for a in snap["agents"]],
                "mine": [t["id"] for t in snap["mine"]],
                "capacity": snap["capacity"], "unread": len(snap["messages"]),
            }
            deadline = os.environ.get("SELFORG_TEAM_DEADLINE")
            if deadline:
                result["seconds_remaining"] = max(0, round(float(deadline) - time.monotonic()))
            return result
        return {"goal": snap["goal"], "tasks": tasks, "mine": snap["mine"],
                "agents": snap["agents"], "capacity": snap["capacity"]}

    def get_task(self, task_id):
        snap = self.backend.snapshot(self.agent)
        task = next((t for t in snap["tasks"] if t["id"] == task_id), None)
        if task is None:
            raise Conflict(f"task not found: {task_id!r}; use list to inspect current task IDs")
        return task

    def activate_skill(self, skill):
        self.backend.activate_skill(self.agent, skill)
        return {"ok": True, "skill": skill}

    def read_skill(self, skill):
        if skill not in {"plan", "coordinate", "supervise", "execute"}:
            raise Conflict(f"Unknown task skill {skill!r}; expected plan, coordinate, supervise, or execute")
        path = Path(__file__).resolve().parent / "skills" / skill / "SKILL.md"
        if not path.is_file():
            raise Conflict(f"Task skill file missing for {skill!r}")
        text = path.read_text(encoding="utf-8")
        self.backend.activate_skill(self.agent, skill)
        return {"skill": skill, "text": text}

    def create_task(self, key, title, description, acceptance, kind="execute"):
        self.backend.activate_skill(self.agent, kind)
        return self.backend.create_task(self.agent, key=key, title=title,
                                      description=description, acceptance=acceptance, kind=kind)

    def spawn(self, key, reason, brief, task_id=None, backend=None):
        available = self.backend.snapshot(self.agent).get("capacity", {}).get("available_backends", ["default"])
        return self.backend.spawn(self.agent, key=key, reason=reason, brief=brief, task_id=task_id,
                                backend=backend, allowed_backends=available,
                                max_decisions=self.max_decisions, max_tokens=self.max_tokens)

    def claim(self, task_id, lease_seconds=7200):
        task = self.get_task(task_id)
        self.backend.activate_skill(self.agent, task["kind"])
        return self.backend.claim(self.agent, task_id, lease_seconds=lease_seconds)

    def release(self, task_id, lease, reason="released"):
        return self.backend.release(self.agent, task_id, lease, reason)

    def submit(self, task_id, lease, content=None, content_file=None, summary="", evidence=None):
        text = self._content(content, content_file)
        return self.backend.submit(self.agent, task_id, lease, text, summary, evidence or None)

    def goal_submit(self, content=None, content_file=None, summary="", evidence=None):
        text = self._content(content, content_file)
        return self.backend.submit_goal(self.agent, text, summary, evidence or None)

    def send(self, to, text, task_id=None, request=False):
        return self.backend.send(self.agent, to, text, task_id=task_id, request=request)

    def respond(self, message_id, accept, text):
        return self.backend.respond(self.agent, message_id, accept, text)

    def wait(self, after_event_id=None, timeout=20.0):
        timeout = max(0.0, min(float(timeout), 60.0))
        if after_event_id is None:
            after_event_id = self.backend.latest_event_id()
        latest = self.backend.wait_for_activity(int(after_event_id), timeout)
        return {"after_event_id": int(after_event_id), "latest_event_id": latest,
                "changed": latest > int(after_event_id)}

    def messages(self):
        return {"messages": self.backend.snapshot(self.agent)["messages"]}

    def ack(self, ids):
        self.backend.ack(self.agent, ids)
        return {"ok": True}
