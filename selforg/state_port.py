"""Storage/messaging port for coordination.

Meta-harness and Board depend only on the StateBackend protocol, never on SQLite
internals. SQLiteStoreBackend adapts the existing Store; InMemoryStateBackend is a
pure in-memory implementation used for fast tests and storage-decoupled runs.

`wait_for_activity` follows the inbox-wake idea from Kimi Code Tower: callers can
wait for new events rather than busy-polling `list`.
"""
from __future__ import annotations

import itertools
import threading
import time
from pathlib import Path
from typing import Protocol, runtime_checkable

from .store import Conflict, Store

TERMINAL_TASK = {"done", "cancelled"}


@runtime_checkable
class StateBackend(Protocol):
    def initialize(self, goal, acceptance, *, max_tasks=100, max_agents=8, organization="hybrid"): ...
    def seed_agents(self, seeds, *, max_agents=8, available_backends=None, organization=None): ...
    def snapshot(self, agent=None): ...
    def set_status(self, status): ...
    def agent_state(self, agent, status, error=None): ...
    def activate_skill(self, agent, name): ...
    def create_task(self, agent, *, key, title, description, acceptance, kind="execute"): ...
    def claim(self, agent, task_id, *, lease_seconds=120): ...
    def release(self, agent, task_id, lease, reason): ...
    def submit(self, agent, task_id, lease, content, summary, evidence=None): ...
    def submit_goal(self, agent, content, summary, evidence=None): ...
    def spawn(self, creator, *, key, reason, brief="", task_id=None, backend=None,
              allowed_backends=None, max_decisions=200, max_tokens=0): ...
    def send(self, agent, to, text, task_id=None, request=False): ...
    def respond(self, agent, message_id, accept, text): ...
    def ack(self, agent, ids): ...
    def log(self, actor, kind, data, task_id=None): ...
    def record_usage(self, agent, usage): ...
    def export(self): ...
    def latest_event_id(self) -> int: ...
    def wait_for_activity(self, after_event_id: int, timeout: float = 20.0) -> int: ...


class SQLiteStateBackend:
    def __init__(self, store_or_root):
        self.store = store_or_root if isinstance(store_or_root, Store) else Store(Path(store_or_root))
        self._cond = threading.Condition()

    def initialize(self, goal, acceptance, *, max_tasks=100, max_agents=8, organization="hybrid"):
        return self.store.initialize(goal, acceptance, max_tasks=max_tasks, max_agents=max_agents,
                                     organization=organization)

    def seed_agents(self, seeds, *, max_agents=8, available_backends=None, organization=None):
        result = self.store.seed_agents(seeds, max_agents=max_agents,
                                       available_backends=available_backends, organization=organization)
        self._notify()
        return result

    def snapshot(self, agent=None):
        return self.store.snapshot(agent)

    def set_status(self, status):
        return self.store.set_status(status)

    def agent_state(self, agent, status, error=None):
        return self.store.agent_state(agent, status, error)

    def activate_skill(self, agent, name):
        return self.store.activate_skill(agent, name)

    def create_task(self, agent, *, key, title, description, acceptance, kind="execute"):
        return self._call(self.store.create_task, agent, key=key, title=title, description=description,
                          acceptance=acceptance, kind=kind)

    def claim(self, agent, task_id, *, lease_seconds=120):
        return self._call(self.store.claim, agent, task_id, lease_seconds=lease_seconds)

    def release(self, agent, task_id, lease, reason):
        return self._call(self.store.release, agent, task_id, lease, reason)

    def submit(self, agent, task_id, lease, content, summary, evidence=None):
        return self._call(self.store.submit, agent, task_id, lease, content, summary, evidence)

    def submit_goal(self, agent, content, summary, evidence=None):
        return self._call(self.store.submit_goal, agent, content, summary, evidence)

    def spawn(self, creator, *, key, reason, brief="", task_id=None, backend=None,
              allowed_backends=None, max_decisions=200, max_tokens=0):
        return self._call(self.store.spawn, creator, key=key, reason=reason, brief=brief, task_id=task_id,
                          backend=backend, allowed_backends=allowed_backends,
                          max_decisions=max_decisions, max_tokens=max_tokens)

    def send(self, agent, to, text, task_id=None, request=False):
        return self._call(self.store.send, agent, to, text, task_id=task_id, request=request)

    def respond(self, agent, message_id, accept, text):
        return self._call(self.store.respond, agent, message_id, accept, text)

    def ack(self, agent, ids):
        return self._call(self.store.ack, agent, ids)

    def log(self, actor, kind, data, task_id=None):
        return self._call(self.store.log, actor, kind, data, task_id)

    def record_usage(self, agent, usage):
        return self._call(self.store.record_usage, agent, usage)

    def export(self):
        return self.store.export()

    def _call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        finally:
            self._notify()

    def _notify(self):
        with self._cond:
            self._cond.notify_all()

    def latest_event_id(self) -> int:
        with self.store.tx() as c:
            return int(c.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0])

    def wait_for_activity(self, after_event_id: int, timeout: float = 20.0) -> int:
        deadline = time.monotonic() + max(0.0, float(timeout))
        current = self.latest_event_id()
        while current <= after_event_id:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            with self._cond:
                self._cond.wait(min(0.5, max(0.01, remaining)))
            current = self.latest_event_id()
        return current


class InMemoryStateBackend:
    """Reference in-memory backend implementing the same coordination contract."""

    def __init__(self):
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._event_ids = itertools.count(1)
        self._task_ids = itertools.count(1)
        self._msg_ids = itertools.count(1)
        self._goal_counter = 0
        self.status_value = "ready"
        self.goal = {}
        self.tasks: dict[str, dict] = {}
        self.agents: dict[str, dict] = {}
        self.agent_skills: dict[str, str] = {}
        self.messages_list: list[dict] = []
        self.candidates: list[dict] = []
        self.usage: dict[str, dict] = {}
        self.max_agents = 8
        self.max_tasks = 100
        self.available_backends = ["default"]
        self.organization = "hybrid"
        self.max_event_id = 0

    def initialize(self, goal, acceptance, *, max_tasks=100, max_agents=8, organization="hybrid"):
        with self._lock:
            self.goal = {"id": "goal", "title": goal, "description": goal, "acceptance": acceptance,
                         "status": "ready", "kind": "goal", "owner": None, "lease": 0}
            self.max_agents = max_agents
            self.max_tasks = max_tasks
            self.organization = organization
            self._event("harness", "initialized", None, {"organization": organization})

    def seed_agents(self, seeds, *, max_agents=8, available_backends=None, organization=None):
        with self._lock:
            self.max_agents = max_agents
            if available_backends is not None:
                self.available_backends = list(available_backends)
            if organization is not None and organization != self.organization:
                raise Conflict("Organization mode is fixed for this run")
            for seed in seeds:
                aid = seed["id"]
                self.agents.setdefault(aid, {"id": aid, "status": "pending", "parent_id": None,
                                             "backend_profile": seed.get("backend_profile", "default"),
                                             "brief": "", "task_id": None})
            self._event("harness", "roster_seeded", None, {"count": len(seeds)})
            return [self.agents[s["id"]] for s in seeds]

    def set_status(self, status):
        with self._lock:
            if self.status_value != "completed":
                self.status_value = status
            self._event("harness", "status_changed", None, {"status": status})

    def agent_state(self, agent, status, error=None):
        with self._lock:
            if agent in self.agents:
                self.agents[agent]["status"] = status
            self._event(agent, "agent_state", None, {"status": status})

    def snapshot(self, agent=None):
        with self._lock:
            tasks = [{**dict(t), "claimable": t["status"] == "ready" and not t.get("owner")}
                     for t in self.tasks.values()]
            mine = [dict(t) for t in self.tasks.values() if t["status"] == "claimed" and t.get("owner") == agent]
            messages = [dict(m) for m in self.messages_list if m["recipient"] == agent and not m["acknowledged"]]
            return {
                "status": self.status_value, "organization": {"mode": self.organization},
                "goal": dict(self.goal), "tasks": tasks, "mine": mine,
                "candidates": list(self.candidates), "messages": messages,
                "agents": [dict(a) for a in self.agents.values()],
                "capacity": {"max_agents": self.max_agents, "created": len(self.agents),
                             "remaining": max(0, self.max_agents - len(self.agents)),
                             "available_backends": list(self.available_backends)},
                "usage": {k: dict(v) for k, v in self.usage.items()}, "decisions": 0,
            }

    def activate_skill(self, agent, name):
        with self._lock:
            if name not in {"plan", "coordinate", "supervise", "execute"}:
                raise Conflict(f"Unknown skill {name!r}")
            self.agent_skills[agent] = name

    def create_task(self, agent, *, key, title, description, acceptance, kind="execute"):
        with self._lock:
            for t in self.tasks.values():
                if t["creator"] == agent and t["task_key"] == key:
                    return dict(t)
            if len(self.tasks) >= self.max_tasks:
                raise Conflict("Task limit reached")
            tid = f"task_{next(self._task_ids)}"
            row = {"id": tid, "task_key": key, "creator": agent, "title": title, "description": description,
                   "acceptance": acceptance, "kind": kind, "status": "ready", "owner": None, "lease": 0}
            self.tasks[tid] = row
            self._event(agent, "task_created", tid, {"key": key})
            return dict(row)

    def claim(self, agent, task_id, *, lease_seconds=120):
        with self._lock:
            t = self._task(task_id)
            held = [x for x in self.tasks.values() if x["status"] == "claimed" and x.get("owner") == agent]
            if held and held[0]["id"] != task_id:
                raise Conflict(f"Finish or release your current task ({held[0]['id']}) before claiming another.")
            if t["status"] == "claimed" and t.get("owner") != agent:
                raise Conflict(f"Task {task_id} is already claimed by {t['owner']}")
            if t["status"] in TERMINAL_TASK:
                raise Conflict(f"Task {task_id} is already closed")
            self.agent_skills[agent] = t["kind"]
            t["status"] = "claimed"
            t["owner"] = agent
            t["lease"] = int(t.get("lease", 0)) + 1
            t["claimable"] = False
            self._event(agent, "task_claimed", task_id, {"lease": t["lease"]})
            return dict(t)

    def release(self, agent, task_id, lease, reason):
        with self._lock:
            t = self._task(task_id)
            self._check_owner(t, agent, lease)
            t["status"] = "ready"
            t["owner"] = None
            self._event(agent, "task_released", task_id, {"reason": reason})
            return dict(t)

    def submit(self, agent, task_id, lease, content, summary, evidence=None):
        with self._lock:
            t = self._task(task_id)
            self._check_owner(t, agent, lease)
            t["status"] = "done"
            t["owner"] = None
            cand = {"id": f"cand_{len(self.candidates) + 1}", "task_id": task_id, "author": agent,
                    "content": content, "summary": summary, "evidence": list(evidence or [])}
            self.candidates.append(cand)
            self._event(agent, "task_submitted", task_id, {"candidate_id": cand["id"]})
            return cand

    def submit_goal(self, agent, content, summary, evidence=None):
        with self._lock:
            unfinished = [t["id"] for t in self.tasks.values() if t["status"] not in TERMINAL_TASK]
            if unfinished:
                raise Conflict(f"Unfinished work remains: {', '.join(unfinished)}")
            self.goal["status"] = "done"
            self.goal["result_content"] = content
            self.goal["summary"] = summary
            self.status_value = "completed"
            self._event(agent, "goal_submitted", "goal", {"summary": summary})
            return {"goal": dict(self.goal)}

    def spawn(self, creator, *, key, reason, brief="", task_id=None, backend=None,
              allowed_backends=None, max_decisions=200, max_tokens=0):
        with self._lock:
            if backend is not None and backend not in (allowed_backends or self.available_backends):
                raise Conflict("Unknown backend profile; select a name from capacity.available_backends")
            for a in self.agents.values():
                if a.get("parent_id") == creator and a.get("spawn_key") == key:
                    return dict(a)
            if len(self.agents) >= self.max_agents:
                raise Conflict("Agent capacity reached; cooperate with an existing peer")
            used = sum(u.get("input_tokens", 0) + u.get("output_tokens", 0) for u in self.usage.values())
            if max_tokens and used >= max_tokens:
                raise Conflict("Team budget exhausted; no new worker can be created")
            aid = f"agent-{len(self.agents) + 1}"
            row = {"id": aid, "status": "pending", "parent_id": creator, "spawn_key": key,
                   "backend_profile": backend or self.agents.get(creator, {}).get("backend_profile", "default"),
                   "brief": brief, "task_id": task_id, "reason": reason}
            self.agents[aid] = row
            self._event(creator, "agent_spawned", task_id, {"agent_id": aid})
            return dict(row)

    def send(self, agent, to, text, task_id=None, request=False):
        with self._lock:
            if to != "*" and to not in self.agents:
                raise Conflict("Unknown recipient; inspect agents in the snapshot")
            if to == agent:
                raise Conflict("You cannot message yourself.")
            if request and (not task_id or to in {"*", agent}):
                raise Conflict("A collaboration request must name a task and a different, specific peer")
            targets = [aid for aid in self.agents if aid != agent] if to == "*" else [to]
            ids = []
            for target in targets:
                mid = next(self._msg_ids)
                ids.append(mid)
                self.messages_list.append({"id": mid, "sender": agent, "recipient": target, "text": text,
                                           "task_id": task_id, "request": bool(request),
                                           "acknowledged": False, "status": "pending"})
            self._event(agent, "message_sent", task_id, {"to": to, "message_ids": ids})
            return {"message_ids": ids}

    def respond(self, agent, message_id, accept, text):
        with self._lock:
            msg = next((m for m in self.messages_list if m["id"] == message_id and m["recipient"] == agent), None)
            if not msg or not msg["request"] or msg["status"] != "pending":
                raise Conflict("No pending collaboration request addressed to you")
            msg["status"] = "accepted" if accept else "declined"
            msg["response"] = text
            msg["acknowledged"] = True
            self._event(agent, "request_responded", msg.get("task_id"), {"message_id": message_id, "accept": accept})
            return {"ok": True, "status": msg["status"]}

    def ack(self, agent, ids):
        with self._lock:
            for m in self.messages_list:
                if m["recipient"] == agent and m["id"] in ids:
                    m["acknowledged"] = True
            self._event(agent, "messages_acked", None, {"ids": list(ids)})

    def log(self, actor, kind, data, task_id=None):
        with self._lock:
            self._event(actor, kind, task_id, data)

    def record_usage(self, agent, usage):
        with self._lock:
            row = self.usage.setdefault(agent, {"input_tokens": 0, "output_tokens": 0})
            for key in row:
                val = usage.get(key, 0)
                if isinstance(val, (int, float)) and val >= 0:
                    row[key] += int(val)

    def export(self):
        return self.snapshot()

    def latest_event_id(self) -> int:
        with self._lock:
            return self.max_event_id

    def wait_for_activity(self, after_event_id: int, timeout: float = 20.0) -> int:
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while self.max_event_id <= after_event_id:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return self.max_event_id
                self._cond.wait(min(0.5, remaining))
            return self.max_event_id

    def _task(self, task_id):
        t = self.tasks.get(task_id)
        if t is None:
            raise Conflict(f"task not found: {task_id!r}")
        return t

    @staticmethod
    def _check_owner(t, agent, lease):
        if t.get("owner") != agent or int(t.get("lease", 0)) != int(lease):
            raise Conflict("not owned or lease mismatch; inspect current task and re-claim")
        if t["status"] != "claimed":
            raise Conflict("task is not claimed")

    def _event(self, actor, kind, task_id, data):
        self.max_event_id = next(self._event_ids)
        with self._cond:
            self._cond.notify_all()
