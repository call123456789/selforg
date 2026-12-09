"""Transactional shared state. Models never write SQLite directly.

Tasks are mutable projections; events, artifacts and candidate evidence retain
their provenance. Work claims use a monotonic fencing token and an expiry.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import uuid

from .organization import Organization, setup_error


class Conflict(ValueError):
    """An action no longer applies to the observed state."""


KINDS = {"plan", "coordinate", "supervise", "execute"}
TERMINAL = {"done", "cancelled"}
CONTROL_CHARS = "".join(chr(code) for code in range(32) if chr(code) not in "\n\r\t")
_UNSET = object()


def uid(prefix):
    return prefix + "_" + uuid.uuid4().hex[:12]


def next_agent_id(c):
    """Allocate a readable run-wide identity while holding the roster transaction."""
    numbers = []
    for row in c.execute("SELECT id FROM agents"):
        agent_id = row["id"]
        if agent_id.startswith("agent-") and agent_id[6:].isdigit():
            numbers.append(int(agent_id[6:]))
    number = max(numbers, default=0) + 1
    while c.execute("SELECT 1 FROM agents WHERE id=?", (f"agent-{number}",)).fetchone():
        number += 1
    return f"agent-{number}"


def nonempty(value, field, limit=10000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise Conflict(f"{field} must be nonempty text, at most {limit} characters")
    return value.strip()


class Store:
    def __init__(self, run_dir, *, clock=time.time):
        self.root = Path(run_dir).resolve()
        self.db = self.root / "state.sqlite3"
        self.clock = clock

    @contextmanager
    def tx(self):
        conn = sqlite3.connect(self.db, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self, goal, acceptance, *, max_tasks=100, max_agents=8, organization="hybrid",
                   min_contributors=0):
        goal = nonempty(goal, "goal", 50000)
        acceptance = nonempty(acceptance, "acceptance", 20000)
        if error := setup_error(organization, 1, max_agents):
            raise Conflict(error)
        if type(min_contributors) is not int or not 0 <= min_contributors <= 32:
            raise Conflict("min_contributors must be an integer from 0 to 32")
        if organization == "team" and min_contributors < 3:
            raise Conflict("team organization requires min_contributors >= 3")
        if min_contributors > max_agents:
            raise Conflict("min_contributors cannot exceed max_agents")
        if organization == "single":
            max_agents = 1
        self.root.mkdir(parents=True, exist_ok=True)
        if self.db.exists():
            raise Conflict(f"Run already exists: {self.root}")
        conn = sqlite3.connect(self.db)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE agents(id TEXT PRIMARY KEY, status TEXT NOT NULL,
          active_skill TEXT, last_seen REAL NOT NULL, last_error TEXT);
        CREATE TABLE tasks(id TEXT PRIMARY KEY, task_key TEXT UNIQUE NOT NULL,
          parent_id TEXT REFERENCES tasks(id), kind TEXT NOT NULL, title TEXT NOT NULL,
          description TEXT NOT NULL, acceptance TEXT NOT NULL, status TEXT NOT NULL,
          dependencies TEXT NOT NULL DEFAULT '[]', owner TEXT, lease INTEGER NOT NULL DEFAULT 0,
          lease_until REAL, progress TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL,
          review_candidate_id TEXT, result_id TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE artifacts(id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
          author TEXT NOT NULL, content TEXT NOT NULL, sha256 TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE candidates(id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
          author TEXT NOT NULL, artifact_id TEXT NOT NULL REFERENCES artifacts(id), summary TEXT NOT NULL,
          evidence TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE artifact_reads(agent TEXT NOT NULL, artifact_id TEXT NOT NULL REFERENCES artifacts(id),
          PRIMARY KEY(agent, artifact_id));
        CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT, author TEXT NOT NULL,
          type TEXT NOT NULL, summary TEXT NOT NULL, detail TEXT NOT NULL, task_id TEXT REFERENCES tasks(id),
          created_at REAL NOT NULL);
        CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT NOT NULL,
          recipient TEXT NOT NULL, task_id TEXT REFERENCES tasks(id), text TEXT NOT NULL,
          request INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', response TEXT,
          acknowledged INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
        CREATE TABLE relations(id INTEGER PRIMARY KEY AUTOINCREMENT, requester TEXT NOT NULL,
          collaborator TEXT NOT NULL, task_id TEXT NOT NULL REFERENCES tasks(id),
          message_id INTEGER UNIQUE NOT NULL REFERENCES messages(id), status TEXT NOT NULL,
          created_at REAL NOT NULL);
        CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL,
          kind TEXT NOT NULL, task_id TEXT, data TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE INDEX tasks_state ON tasks(status, kind);
        CREATE INDEX messages_recipient ON messages(recipient, acknowledged);
        CREATE INDEX events_task ON events(task_id, id);
        """)
        conn.close()
        now = self.clock()
        with self.tx() as c:
            for key, value in {"status": "ready", "max_tasks": max_tasks, "max_agents": max_agents,
                               "decisions": 0, "usage": {},
                               "organization": {"mode": organization, "coordinator_id": None,
                                                "min_contributors": min_contributors}}.items():
                self._meta(c, key, value)
            c.execute("""INSERT INTO tasks(id,task_key,kind,title,description,acceptance,status,
                      created_by,created_at,updated_at) VALUES('goal','goal','goal',?,?,?,'ready','operator',?,?)""",
                      (goal[:200], goal, acceptance, now, now))
            self._event(c, "operator", "goal_created", "goal", {})

    @staticmethod
    def _meta(c, key, value):
        c.execute("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value, ensure_ascii=False)))

    @staticmethod
    def _getmeta(c, key):
        row = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _organization_check(c, agent, action, **arguments):
        if error := Organization.load(c).violation(c, agent, action, **arguments):
            raise Conflict(error)

    def _event(self, c, actor, kind, task_id, data):
        c.execute("INSERT INTO events(actor,kind,task_id,data,created_at) VALUES(?,?,?,?,?)",
                  (actor, kind, task_id, json.dumps(data, ensure_ascii=False), self.clock()))

    @staticmethod
    def _task(c, task_id):
        row = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            by_key = c.execute("SELECT id FROM tasks WHERE task_key=?", (task_id,)).fetchone()
            if by_key:
                raise Conflict(f"Unknown task id {task_id!r}; task_key {task_id!r} belongs to "
                               f"{by_key['id']}. Pass that task id instead.")
            raise Conflict(f"Unknown task: {task_id}. Use a harness task id from list_tasks/get_task "
                           "(task_...), not an input dataset task_id, task key, or 'goal'.")
        return dict(row)

    def _owned(self, c, agent, task_id, lease):
        if type(lease) is not int:
            raise Conflict("lease must be the integer fencing token returned by claim_task")
        t = self._task(c, task_id)
        if t["status"] != "claimed":
            if t["status"] == "review" and not t["review_candidate_id"]:
                review = c.execute("""SELECT id FROM tasks WHERE review_candidate_id=? AND status!='cancelled'
                    ORDER BY created_at DESC LIMIT 1""", (t["result_id"],)).fetchone()
                if review:
                    raise Conflict(f"Task {task_id} is the original work task awaiting review; review acts on "
                                    f"the review task {review['id']}, not the work task. Claim "
                                    f"{review['id']}, read the exact artifact, then call review.")
            if t["status"] == "review":
                raise Conflict(f"Task {task_id} is a candidate review task; resolve it with review, not another "
                                "submission.")
            raise Conflict(f"Task {task_id} is {t['status']}, not claimed; claim_task it before changing or "
                           "submitting it (or inspect get_task for its contract).")
        if t["owner"] != agent:
            raise Conflict(f"Task {task_id} is claimed by {t['owner']}, not you; wait for that owner to finish "
                           "or release the work, or coordinate with them.")
        if t["lease"] != lease:
            raise Conflict(f"Lease {lease} is not the current fencing token {t['lease']} for task {task_id}; "
                           "refresh the snapshot or call claim_task again.")
        if t["lease_until"] <= self.clock():
            raise Conflict(f"Lease {lease} for task {task_id} expired; claim_task it again and use the new lease.")
        return t

    def _expire(self, c):
        for row in c.execute("SELECT * FROM tasks WHERE status='claimed' AND lease_until<=?",
                             (self.clock(),)).fetchall():
            c.execute("UPDATE tasks SET status='ready',owner=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                      (self.clock(), row["id"]))
            self._event(c, "harness", "lease_expired", row["id"], {"owner": row["owner"], "lease": row["lease"]})

    def register(self, agent):
        nonempty(agent, "agent", 80)
        with self.tx() as c:
            c.execute("""INSERT INTO agents(id,status,last_seen) VALUES(?,'idle',?)
              ON CONFLICT(id) DO UPDATE SET status='idle',last_seen=excluded.last_seen,last_error=NULL""",
                      (agent, self.clock()))

    @staticmethod
    def _agent_schema(c):
        # Lazy additive migration keeps runs created by the first version usable.
        c.execute("""CREATE TABLE IF NOT EXISTS agent_specs(
          id TEXT PRIMARY KEY REFERENCES agents(id), parent_id TEXT REFERENCES agents(id),
          spawn_key TEXT, backend_profile TEXT NOT NULL, brief TEXT NOT NULL DEFAULT '',
          task_id TEXT REFERENCES tasks(id), reason TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL,
          UNIQUE(parent_id, spawn_key))""")

    @staticmethod
    def _agents(c):
        agents = [dict(r) for r in c.execute("SELECT * FROM agents ORDER BY id")]
        specs = {}
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_specs'").fetchone():
            specs = {r["id"]: dict(r) for r in c.execute("SELECT * FROM agent_specs")}
        for agent in agents:
            agent.update(specs.get(agent["id"], {}))
        def order_key(agent):
            agent_id = agent["id"]
            if agent_id.startswith("agent-") and agent_id[6:].isdigit():
                return (0, int(agent_id[6:]))
            return (1, agent_id.casefold())
        agents.sort(key=order_key)
        return agents

    def seed_agents(self, seeds, *, max_agents=8, available_backends=None, organization=None):
        """Persist initial identities once; retain their descendants on resume."""
        if type(max_agents) is not int or not 1 <= max_agents <= 32:
            raise Conflict("max_agents must be 1–32")
        with self.tx() as c:
            policy = Organization.load(c)
            if organization is not None and organization != policy.mode:
                raise Conflict("Organization mode is fixed for this run; initialize a new run to compare modes")
            if error := setup_error(policy.mode, len(seeds), max_agents):
                raise Conflict(error)
            if policy.mode == "single":
                max_agents = 1
            self._agent_schema(c)
            existing = self._agents(c)
            seed_ids = {s["id"] for s in seeds}
            recorded_roots = {a["id"] for a in existing if a.get("parent_id") is None}
            if existing and recorded_roots != seed_ids:
                raise Conflict("Keep initial agent IDs stable on resume; descendants are restored from the database")
            if len(existing) > max_agents or len(seeds) > max_agents:
                raise Conflict("max_agents is smaller than the persisted or initial roster")
            coordinator = seeds[0]["id"] if policy.mode == "centralized" else None
            self._meta(c, "organization", {"mode": policy.mode, "coordinator_id": coordinator,
                                           "min_contributors": policy.min_contributors})
            for seed in seeds:
                aid = nonempty(seed["id"], "agent id", 64)
                c.execute("INSERT OR IGNORE INTO agents(id,status,last_seen) VALUES(?,'pending',?)", (aid, self.clock()))
                c.execute("""INSERT INTO agent_specs(id,backend_profile,created_at) VALUES(?,?,?)
                  ON CONFLICT(id) DO UPDATE SET backend_profile=excluded.backend_profile""",
                          (aid, seed["backend_profile"], self.clock()))
            self._meta(c, "max_agents", max_agents)
            self._meta(c, "available_backends", available_backends or ["default"])
            return self._agents(c)

    def spawn(self, creator, *, key, reason, backend=None, task_id=None, brief="",
              allowed_backends=None, max_decisions=200, max_tokens=0):
        """Atomic, durable and idempotent creation; the scheduler starts the worker."""
        key = nonempty(key, "key", 120)
        reason = nonempty(reason, "reason", 2000)
        if not isinstance(brief, str) or len(brief) > 4000:
            raise Conflict("brief must be text, at most 4000 characters")
        if backend is not None and (not isinstance(backend, str) or not backend):
            raise Conflict("backend must name an operator-configured profile")
        with self.tx() as c:
            self._agent_schema(c)
            self._organization_check(c, creator, "spawn_agent")
            parent = c.execute("SELECT * FROM agent_specs WHERE id=?", (creator,)).fetchone()
            if not parent:
                raise Conflict("Only a registered worker can create another agent")
            profile = backend if backend is not None else parent["backend_profile"]
            previous = c.execute("SELECT * FROM agent_specs WHERE parent_id=? AND spawn_key=?", (creator, key)).fetchone()
            if previous:
                if (previous["backend_profile"], previous["task_id"], previous["brief"], previous["reason"]) != (profile, task_id, brief, reason):
                    raise Conflict("Spawn key already exists with different parameters; inspect the existing child")
                return dict(previous)
            if backend is not None and backend not in (allowed_backends or []):
                raise Conflict("Unknown backend profile; select a name from capacity.available_backends")
            if self._task(c, "goal")["status"] == "done":
                raise Conflict("The goal has already completed")
            if task_id:
                task = self._task(c, task_id)
                if task["status"] in TERMINAL:
                    raise Conflict("The scoped task is already closed")
            limit = self._getmeta(c, "max_agents")
            if limit is None:
                raise Conflict("The runner has not configured spawning")
            if c.execute("SELECT count(*) FROM agents").fetchone()[0] >= limit:
                raise Conflict("Agent capacity reached; cooperate with an existing peer")
            usage = self._getmeta(c, "usage") or {}
            used = sum(u.get("input_tokens", 0) + u.get("output_tokens", 0) for u in usage.values())
            if self._getmeta(c, "decisions") >= max_decisions or (max_tokens and used >= max_tokens):
                raise Conflict("Team budget exhausted; no new worker can be created")
            aid = next_agent_id(c)
            c.execute("INSERT INTO agents(id,status,last_seen) VALUES(?,'pending',?)", (aid, self.clock()))
            c.execute("INSERT INTO agent_specs VALUES(?,?,?,?,?,?,?,?)",
                      (aid, creator, key, profile, brief, task_id, reason, self.clock()))
            self._event(c, creator, "agent_spawned", task_id,
                        {"agent_id": aid, "parent_id": creator, "backend_profile": profile, "reason": reason})
            return dict(c.execute("SELECT * FROM agent_specs WHERE id=?", (aid,)).fetchone())

    def agent_state(self, agent, status, error=None):
        with self.tx() as c:
            c.execute("UPDATE agents SET status=?,last_seen=?,last_error=? WHERE id=?",
                      (status, self.clock(), error, agent))

    def activate_skill(self, agent, name):
        if name not in KINDS:
            raise Conflict("Choose plan, coordinate, supervise or execute")
        with self.tx() as c:
            c.execute("UPDATE agents SET active_skill=? WHERE id=?", (name, agent))
            self._event(c, agent, "skill_loaded", None, {"skill": name})

    def create_task(self, agent, *, key, title, description, acceptance, kind="execute",
                    dependencies=None, parent_id="goal"):
        key = nonempty(key, "key", 120)
        title = nonempty(title, "title", 200)
        description = nonempty(description, "description")
        acceptance = nonempty(acceptance, "acceptance")
        if kind not in KINDS:
            raise Conflict(f"Invalid task kind: {kind}. Use plan, coordinate, supervise or execute "
                           "(the work type, not a dataset or subject name).")
        dependencies = dependencies or []
        if not isinstance(dependencies, list) or not all(isinstance(d, str) for d in dependencies):
            raise Conflict("dependencies must be an array of task IDs")
        with self.tx() as c:
            self._organization_check(c, agent, "create_task", kind=kind)
            old = c.execute("SELECT * FROM tasks WHERE task_key=?", (key,)).fetchone()
            if old:
                # A stable task key makes replayed proposals harmless.
                if (old["title"], old["description"], old["acceptance"], old["kind"],
                    old["parent_id"], json.loads(old["dependencies"])) != (
                        title, description, acceptance, kind, parent_id, dependencies):
                    raise Conflict("Task key already exists with different content; inspect it before choosing a new key")
                return dict(old)
            if self._task(c, "goal")["status"] != "ready":
                raise Conflict("Goal is under review or completed; no new work can be added")
            if c.execute("SELECT count(*) FROM tasks WHERE kind!='goal'").fetchone()[0] >= self._getmeta(c, "max_tasks"):
                raise Conflict("Task budget reached; finish or consolidate existing work")
            parent = self._task(c, parent_id)
            if parent["status"] in TERMINAL or parent["review_candidate_id"]:
                raise Conflict("Cannot attach work to a closed task or a review task")
            for dep in dependencies:
                d = self._task(c, dep)
                if dep == "goal" or d["status"] == "cancelled":
                    raise Conflict("A dependency must be an existing, non-cancelled work task")
            task_id = uid("task")
            now = self.clock()
            c.execute("""INSERT INTO tasks(id,task_key,parent_id,kind,title,description,acceptance,status,
              dependencies,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'ready',?,?,?,?)""",
                      (task_id, key, parent_id, kind, title, description, acceptance,
                       json.dumps(dependencies), agent, now, now))
            self._event(c, agent, "task_created", task_id, {"kind": kind, "parent_id": parent_id})
            return self._task(c, task_id)

    def claim(self, agent, task_id, *, lease_seconds=120):
        with self.tx() as c:
            self._expire(c)
            t = self._task(c, task_id)
            self._organization_check(c, agent, "claim_task", task=t)
            if t["kind"] == "goal":
                raise Conflict("The goal is not a claimable task; deliver it with submit_goal(content=..., "
                               "summary=..., evidence=[...]) once existing work is closed.")
            if t["status"] == "review":
                review = c.execute("""SELECT id FROM tasks WHERE review_candidate_id=? AND status!='cancelled'
                    ORDER BY created_at DESC LIMIT 1""", (t["result_id"],)).fetchone()
                if review:
                    raise Conflict(f"Work task {task_id} is awaiting review in review task {review['id']}; "
                                    f"claim {review['id']} to review the exact candidate, not the work task.")
            if t["status"] != "ready":
                raise Conflict(f"Task {task_id} is {t['status']}, not ready to claim"
                               + (f" (owner {t['owner']})" if t["owner"] else "")
                               + "; inspect get_task for its contract and current state.")
            a = c.execute("SELECT * FROM agents WHERE id=?", (agent,)).fetchone()
            if not a or a["active_skill"] != t["kind"]:
                raise Conflict(f"Read the {t['kind']} skill before claiming this task; claim_task loads it "
                               "automatically.")
            if c.execute("SELECT 1 FROM tasks WHERE owner=? AND status='claimed'", (agent,)).fetchone():
                held = c.execute("SELECT id FROM tasks WHERE owner=? AND status='claimed'", (agent,)).fetchone()
                raise Conflict(f"Finish or release your current task ({held['id']}) before claiming another.")
            missing = [dep for dep in json.loads(t["dependencies"]) if self._task(c, dep)["status"] != "done"]
            if missing:
                raise Conflict(f"Task dependencies have not completed: {', '.join(missing)}. Wait for them or "
                               "coordinate on the blocking prerequisite.")
            if t["review_candidate_id"]:
                candidate = c.execute("SELECT * FROM candidates WHERE id=?", (t["review_candidate_id"],)).fetchone()
                if candidate["author"] == agent:
                    raise Conflict("An author cannot review their own candidate; ask a different eligible peer.")
            c.execute("UPDATE tasks SET status='claimed',owner=?,lease=lease+1,lease_until=?,updated_at=? WHERE id=?",
                      (agent, self.clock() + lease_seconds, self.clock(), task_id))
            t = self._task(c, task_id)
            self._event(c, agent, "task_claimed", task_id, {"kind": t["kind"], "lease": t["lease"]})
            return t

    def renew(self, agent, task_id, lease, *, lease_seconds=120):
        with self.tx() as c:
            self._owned(c, agent, task_id, lease)
            c.execute("UPDATE tasks SET lease_until=? WHERE id=?", (self.clock() + lease_seconds, task_id))

    def progress(self, agent, task_id, lease, text):
        text = nonempty(text, "text", 3000)
        with self.tx() as c:
            self._owned(c, agent, task_id, lease)
            c.execute("UPDATE tasks SET progress=?,updated_at=? WHERE id=?", (text, self.clock(), task_id))
            self._event(c, agent, "progress", task_id, {"text": text})
        return {"status": "recorded"}

    def last_activity(self, agent):
        """Epoch of the agent's most recent logged event, or None."""
        with self.tx() as c:
            row = c.execute("SELECT MAX(created_at) FROM events WHERE actor=?", (agent,)).fetchone()
        return row[0] if row and row[0] is not None else None

    def release(self, agent, task_id, lease, reason, *, blocked=False):
        reason = nonempty(reason, "reason", 3000)
        with self.tx() as c:
            self._owned(c, agent, task_id, lease)
            c.execute("UPDATE tasks SET status=?,owner=NULL,lease_until=NULL,progress=?,updated_at=? WHERE id=?",
                      ("blocked" if blocked else "ready", reason, self.clock(), task_id))
            self._event(c, agent, "task_blocked" if blocked else "task_released", task_id, {"reason": reason})
        return {"status": "blocked" if blocked else "ready"}

    def unblock(self, agent, task_id, reason):
        reason = nonempty(reason, "reason", 3000)
        with self.tx() as c:
            self._organization_check(c, agent, "unblock_task")
            if self._task(c, task_id)["status"] != "blocked":
                raise Conflict("Task is not blocked")
            c.execute("UPDATE tasks SET status='ready',progress=?,updated_at=? WHERE id=?",
                      (reason, self.clock(), task_id))
            self._event(c, agent, "task_unblocked", task_id, {"reason": reason})
        return {"status": "ready"}

    def cancel(self, agent, task_id, reason):
        reason = nonempty(reason, "reason", 3000)
        with self.tx() as c:
            self._organization_check(c, agent, "cancel_task")
            t = self._task(c, task_id)
            if t["kind"] == "goal" or t["review_candidate_id"] or t["status"] not in {"ready", "blocked"}:
                raise Conflict("Only unclaimed ready/blocked work tasks can be cancelled")
            for row in c.execute("SELECT dependencies,status FROM tasks"):
                if row["status"] not in TERMINAL and task_id in json.loads(row["dependencies"]):
                    raise Conflict("An unfinished task depends on this work; resolve or cancel dependents first")
            c.execute("UPDATE tasks SET status='cancelled',progress=?,updated_at=? WHERE id=?",
                      (reason, self.clock(), task_id))
            c.execute("UPDATE relations SET status='cancelled' WHERE task_id=?", (task_id,))
            self._event(c, agent, "task_cancelled", task_id, {"reason": reason})
        return {"status": "cancelled"}

    def note(self, agent, type, summary, detail="", task_id=None):
        if type not in {"observation", "fact", "failure", "decision"}:
            raise Conflict("Invalid note type")
        summary = nonempty(summary, "summary", 500)
        if not isinstance(detail, str) or len(detail) > 30000:
            raise Conflict("detail must be text, at most 30000 characters")
        with self.tx() as c:
            if task_id:
                self._task(c, task_id)
            cur = c.execute("INSERT INTO notes(author,type,summary,detail,task_id,created_at) VALUES(?,?,?,?,?,?)",
                            (agent, type, summary, detail, task_id, self.clock()))
            self._event(c, agent, "note_written", task_id, {"note_id": cur.lastrowid, "type": type})
            return {"note_id": cur.lastrowid}

    def send(self, agent, to, text, task_id=None, request=False):
        text = nonempty(text, "text", 5000)
        if not isinstance(request, bool):
            raise Conflict("request must be boolean")
        with self.tx() as c:
            if to != "*" and not c.execute("SELECT 1 FROM agents WHERE id=?", (to,)).fetchone():
                raise Conflict("Unknown recipient; inspect agents in the snapshot")
            if to == agent:
                raise Conflict("You cannot message yourself. Spawn or delegate bounded work to a peer, "
                               "or act on your own next step.")
            if request and (not task_id or to in {"*", agent}):
                raise Conflict("A collaboration request must name a task and a different, specific peer")
            if task_id:
                target_task = self._task(c, task_id)
                if request and task_id == "goal":
                    raise Conflict("A collaboration request must name a specific work or review task, not the "
                                   "goal; include the review_task_id or task_id the peer should claim.")
                if request and target_task["status"] in TERMINAL:
                    raise Conflict(f"Cannot request collaboration on closed task {task_id} (status "
                                   f"{target_task['status']}); inspect current tasks and create bounded work if "
                                   "it is still needed.")
            targets = [r[0] for r in c.execute("SELECT id FROM agents WHERE id!=?", (agent,))] if to == "*" else [to]
            ids = []
            for target in targets:
                cur = c.execute("""INSERT INTO messages(sender,recipient,task_id,text,request,created_at)
                  VALUES(?,?,?,?,?,?)""", (agent, target, task_id, text, int(request), self.clock()))
                ids.append(cur.lastrowid)
            self._event(c, agent, "message_sent", task_id, {"to": to, "message_ids": ids, "request": request})
            return {"message_ids": ids}

    def respond(self, agent, message_id, accept, text):
        text = nonempty(text, "text", 3000)
        if not isinstance(accept, bool):
            raise Conflict("accept must be boolean")
        with self.tx() as c:
            row = c.execute("SELECT * FROM messages WHERE id=? AND recipient=?", (message_id, agent)).fetchone()
            if not row or not row["request"] or row["status"] != "pending":
                raise Conflict("No pending collaboration request addressed to you")
            status = "accepted" if accept else "declined"
            c.execute("UPDATE messages SET status=?,response=?,acknowledged=1 WHERE id=?", (status, text, message_id))
            if accept:
                if self._task(c, row["task_id"])["status"] in TERMINAL:
                    raise Conflict("The requested work is already closed")
                c.execute("""INSERT INTO relations(requester,collaborator,task_id,message_id,status,created_at)
                  VALUES(?,?,?,?,?,?)""", (row["sender"], agent, row["task_id"], message_id, "active", self.clock()))
            c.execute("INSERT INTO messages(sender,recipient,task_id,text,request,created_at) VALUES(?,?,?,?,0,?)",
                      (agent, row["sender"], row["task_id"], f"Request {message_id} {status}: {text}", self.clock()))
            self._event(c, agent, "request_" + status, row["task_id"], {"message_id": message_id})
            return {"status": status}

    def ack(self, agent, ids):
        if not isinstance(ids, list) or len(ids) > 100 or not all(type(i) is int for i in ids):
            raise Conflict("ids must be an array of up to 100 message IDs")
        with self.tx() as c:
            for mid in ids:
                c.execute("UPDATE messages SET acknowledged=1 WHERE id=? AND recipient=? AND request=0", (mid, agent))
        return {"status": "acknowledged"}

    def _candidate(self, c, agent, task_id, content, summary, evidence, request_review):
        if type(request_review) is not bool:
            raise Conflict("request_review must be boolean")
        if request_review:
            self._organization_check(c, agent, "request_review")
        if not isinstance(content, str):
            raise Conflict("content must be the deliverable text. For a JSON deliverable, serialize it with "
                           "json.dumps(...) and pass that string, or save it under work/ and use content_path.")
        bad = next((char for char in content if char in CONTROL_CHARS), None)
        if bad is not None:
            raise Conflict(f"content contains an unsupported control character (U+{ord(bad):04X}). This "
                           "usually means a JSON escape consumed a LaTeX backslash. Double the backslash "
                           "(for example \\\\boxed{2}) or submit plain text. Newline, carriage return and tab "
                           "are allowed.")
        content = nonempty(content, "content", 100000)
        summary = nonempty(summary, "summary", 1000)
        if evidence is None:
            # A delivered file is itself a concrete reference; requiring prose evidence on
            # every submission only taught agents to bounce off the validator.
            evidence = [f"delivered {content[:80]!r}" if content else "delivered artifact"]
        if not isinstance(evidence, list) or not all(isinstance(e, str) and e.strip() for e in evidence):
            raise Conflict("evidence must be an array of concrete references or checks when supplied")
        if sum(len(e) for e in evidence) > 10000:
            raise Conflict("Evidence too large; reference an artifact instead")
        if request_review and c.execute("SELECT count(*) FROM tasks WHERE kind!='goal'").fetchone()[0] >= self._getmeta(c, "max_tasks"):
            raise Conflict("Task budget reached; no room for a requested review")
        aid, cid = uid("artifact"), uid("candidate")
        now = self.clock()
        status = "pending" if request_review else "unreviewed"
        c.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?)",
                  (aid, task_id, agent, content, hashlib.sha256(content.encode()).hexdigest(), now))
        c.execute("INSERT INTO candidates VALUES(?,?,?,?,?,?,?,?)",
                  (cid, task_id, agent, aid, summary, json.dumps(evidence, ensure_ascii=False), status, now))
        c.execute("""UPDATE tasks SET status=?,owner=?,lease_until=NULL,result_id=?,progress=?,updated_at=?
          WHERE id=?""", ("review" if request_review else "done", agent if request_review else None,
                          cid, summary, now, task_id))
        result = {"candidate_id": cid, "artifact_id": aid, "status": status}
        if request_review:
            task = self._task(c, task_id)
            rid = uid("review")
            c.execute("""INSERT INTO tasks(id,task_key,parent_id,kind,title,description,acceptance,status,
              created_by,review_candidate_id,created_at,updated_at)
              VALUES(?,?,?,'supervise',?,?,?,'ready',?,?,?,?)""",
                      (rid, rid, task_id, "Review: " + task["title"],
                       f"Independently check candidate {cid}, artifact {aid}. Read the exact artifact before deciding.",
                       task["acceptance"], agent, cid, now, now))
            self._event(c, agent, "task_created", rid,
                        {"kind": "supervise", "parent_id": task_id, "review_candidate_id": cid})
            result["review_task_id"] = rid
        else:
            c.execute("UPDATE relations SET status='completed' WHERE task_id=?", (task_id,))
            if task_id == "goal":
                self._meta(c, "status", "completed")
        self._event(c, agent, "candidate_submitted", task_id, {**result, "request_review": request_review})
        return result

    def submit(self, agent, task_id, lease, content, summary, evidence=None, *, request_review=False):
        with self.tx() as c:
            t = self._owned(c, agent, task_id, lease)
            if t["review_candidate_id"]:
                raise Conflict("Use review to resolve a candidate review task")
            # parent_id groups work; only explicit dependencies gate execution.
            # A plan may finish while the execution tasks it discovered continue.
            return self._candidate(c, agent, task_id, content, summary, evidence, request_review)

    def submit_goal(self, agent, content, summary, evidence=None, *, request_review=False):
        with self.tx() as c:
            goal = self._task(c, "goal")
            if goal["status"] == "review":
                review = c.execute("""SELECT id FROM tasks WHERE review_candidate_id=? AND status!='cancelled'
                    ORDER BY created_at DESC LIMIT 1""", (goal["result_id"],)).fetchone()
                raise Conflict("Goal is already submitted and awaiting independent review"
                               + (f" in review task {review['id']}" if review else "")
                               + ". Do not resubmit; a different eligible agent must claim that review task, "
                                 "read the exact artifact, and call review. If you are the reviewer, claim it and "
                                 "call review; otherwise wait for resolution or address a rejection.")
            if goal["status"] == "done":
                raise Conflict("Goal is already completed; inspect result.md or create a new run for new work.")
            unfinished = c.execute("""SELECT id, kind, status, owner, result_id FROM tasks
                WHERE id!='goal' AND status NOT IN ('done','cancelled') ORDER BY created_at""").fetchall()
            if unfinished:
                details = []
                for row in unfinished[:8]:
                    text = f"{row['id']} ({row['kind']}, {row['status']}"
                    if row["owner"]:
                        text += f", owner {row['owner']}"
                    if row["status"] == "review":
                        review = c.execute("""SELECT id FROM tasks WHERE review_candidate_id=? AND status!='cancelled'
                            ORDER BY created_at DESC LIMIT 1""", (row["result_id"],)).fetchone()
                        if review:
                            text += f"; resolve review task {review['id']}"
                    details.append(text + ")")
                remaining = len(unfinished) - len(details)
                suffix = f" and {remaining} more" if remaining > 0 else ""
                raise Conflict("Unfinished work remains: " + "; ".join(details) + suffix + ". Complete, release, "
                               "cancel, or review each task first; if a task is yours, submit it or release_task "
                               "it before delivering the goal. submit_goal does not take a task lease. "
                               "Use list_tasks/get_task for full contracts.")
            self._organization_check(c, agent, "submit_goal")
            c.execute("UPDATE tasks SET owner=? WHERE id='goal'", (agent,))
            return self._candidate(c, agent, "goal", content, summary, evidence, request_review)

    def read_artifact(self, agent, artifact_id, offset=0, limit=16000):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 30000:
            raise Conflict("Use offset>=0 and limit between 1 and 30000")
        with self.tx() as c:
            row = c.execute("SELECT * FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
            if not row:
                raise Conflict("Unknown artifact")
            c.execute("INSERT OR IGNORE INTO artifact_reads VALUES(?,?)", (agent, artifact_id))
            result = dict(row)
            text = result.pop("content")
            result.update(content=text[offset:offset+limit], offset=offset, total_chars=len(text),
                          truncated=offset+limit < len(text))
            return result

    def review(self, agent, task_id, lease, approve, feedback, evidence):
        feedback = nonempty(feedback, "feedback", 10000)
        if not isinstance(approve, bool):
            raise Conflict("approve must be boolean")
        if not isinstance(evidence, list) or not evidence or not all(isinstance(e, str) and e.strip() for e in evidence):
            raise Conflict("Review needs concrete checks or evidence references, such as the exact artifact ID")
        with self.tx() as c:
            t = self._owned(c, agent, task_id, lease)
            if not t["review_candidate_id"]:
                raise Conflict(f"Task {task_id} is an ordinary {t['kind']} task, not a review task. Resolve it "
                                f"with submit(task_id='{task_id}', content=..., summary=..., evidence=[...]); "
                                "review is only for a task whose review_candidate_id was set by "
                                "submit(request_review=true).")
            cand = c.execute("SELECT * FROM candidates WHERE id=?", (t["review_candidate_id"],)).fetchone()
            if not cand:
                raise Conflict(f"Review task {task_id} refers to a missing candidate; refresh state and inspect "
                                "the task.")
            if cand["status"] != "pending":
                raise Conflict(f"Candidate {cand['id']} is already {cand['status']}; no review action remains. "
                                "Inspect the original task and artifact.")
            if cand["author"] == agent:
                raise Conflict("You authored this candidate; an independent eligible peer must review it.")
            if not c.execute("SELECT 1 FROM artifact_reads WHERE agent=? AND artifact_id=?", (agent, cand["artifact_id"])).fetchone():
                raise Conflict(f"Read the exact candidate artifact {cand['artifact_id']} with read_artifact "
                                f"before reviewing task {task_id}.")
            original = self._task(c, cand["task_id"])
            if original["status"] != "review" or original["result_id"] != cand["id"]:
                raise Conflict(f"Review task {task_id} refers to a stale candidate; the work was resubmitted or "
                                "reopened. Inspect the current review task and artifact before deciding.")
            if approve and original["id"] == "goal" and c.execute(
                "SELECT 1 FROM tasks WHERE id NOT IN ('goal',?) AND status NOT IN ('done','cancelled')", (task_id,)).fetchone():
                raise Conflict("Goal cannot complete while unfinished work remains; resolve those tasks first.")
            c.execute("UPDATE candidates SET status=? WHERE id=?", ("accepted" if approve else "rejected", cand["id"]))
            c.execute("UPDATE tasks SET status='done',lease_until=NULL,progress=?,updated_at=? WHERE id=?", (feedback, self.clock(), task_id))
            c.execute("UPDATE tasks SET status=?,owner=NULL,lease_until=NULL,progress=?,updated_at=? WHERE id=?",
                      ("done" if approve else "ready", feedback, self.clock(), original["id"]))
            if approve:
                c.execute("UPDATE relations SET status='completed' WHERE task_id=?", (original["id"],))
            if approve and original["id"] == "goal":
                self._meta(c, "status", "completed")
            self._event(c, agent, "review_approved" if approve else "review_rejected", original["id"],
                        {"review_task_id": task_id, "candidate_id": cand["id"], "feedback": feedback, "evidence": evidence})
            return {"status": "accepted" if approve else "rejected", "task_id": original["id"]}

    def search_notes(self, query="", task_id=None, limit=30):
        if not isinstance(query, str) or len(query) > 1000 or type(limit) is not int or not 1 <= limit <= 100:
            raise Conflict("Invalid note query or limit")
        with self.tx() as c:
            return [dict(r) for r in c.execute("""SELECT * FROM notes WHERE
              (?='' OR instr(lower(summary || ' ' || detail),lower(?))>0)
              AND (? IS NULL OR task_id=?) ORDER BY id DESC LIMIT ?""", (query, query, task_id, task_id, limit))]

    def snapshot(self, agent=None):
        with self.tx() as c:
            self._expire(c)
            organization = Organization.load(c)
            tasks = [dict(r) for r in c.execute("SELECT * FROM tasks ORDER BY created_at,id")]
            for t in tasks:
                t["dependencies"] = json.loads(t["dependencies"])
            done = {t["id"] for t in tasks if t["status"] == "done"}
            for t in tasks:
                t["claimable"] = (t["kind"] != "goal" and t["status"] == "ready" and all(d in done for d in t["dependencies"]))
                if t["review_candidate_id"] and agent:
                    cand = c.execute("SELECT author FROM candidates WHERE id=?", (t["review_candidate_id"],)).fetchone()
                    t["claimable"] &= cand["author"] != agent
                if t["claimable"] and agent and organization.violation(c, agent, "claim_task", task=t):
                    t["claimable"] = False
            candidates = [dict(r) for r in c.execute("SELECT * FROM candidates ORDER BY created_at")]
            for cand in candidates:
                cand["evidence"] = json.loads(cand["evidence"])
            notes = [dict(r) for r in c.execute("SELECT id,author,type,summary,task_id,created_at FROM notes ORDER BY id DESC LIMIT 30")]
            messages = [dict(r) for r in c.execute("SELECT * FROM messages WHERE recipient=? AND acknowledged=0 ORDER BY id LIMIT 50", (agent,))] if agent else []
            return {"status": self._getmeta(c, "status"), "organization": organization.state(c),
                    "goal": next(t for t in tasks if t["id"] == "goal"),
                    "tasks": [t for t in tasks if t["id"] != "goal"],
                    "mine": [t for t in tasks if t["status"] == "claimed" and t["owner"] == agent],
                    "candidates": candidates, "notes": notes, "messages": messages,
                    "agents": self._agents(c),
                    "capacity": {"max_agents": self._getmeta(c, "max_agents") or 8,
                                 "created": c.execute("SELECT count(*) FROM agents").fetchone()[0],
                                 "remaining": max(0, (self._getmeta(c, "max_agents") or 8) - c.execute("SELECT count(*) FROM agents").fetchone()[0]),
                                 "available_backends": self._getmeta(c, "available_backends") or ["default"]},
                    "relations": [dict(r) for r in c.execute("SELECT * FROM relations ORDER BY id")],
                    "recovery": self._getmeta(c, "recovery"),
                    "decisions": self._getmeta(c, "decisions"), "usage": self._getmeta(c, "usage")}

    def set_status(self, status):
        with self.tx() as c:
            if self._getmeta(c, "status") != "completed":
                self._meta(c, "status", status)

    def reserve_decision(self, max_decisions, max_tokens=0):
        with self.tx() as c:
            count = self._getmeta(c, "decisions")
            usage = self._getmeta(c, "usage") or {}
            used = sum(v.get("input_tokens", 0) + v.get("output_tokens", 0) for v in usage.values())
            if count >= max_decisions or (max_tokens and used >= max_tokens):
                return False
            self._meta(c, "decisions", count + 1)
            return True

    def refund_decision(self):
        """Undo a reserved decision when the backend reply was not a valid action."""
        with self.tx() as c:
            count = self._getmeta(c, "decisions") or 0
            if count > 0:
                self._meta(c, "decisions", count - 1)

    def count_events(self, kind):
        with self.tx() as c:
            return c.execute("SELECT count(*) FROM events WHERE kind=?", (kind,)).fetchone()[0]

    def record_usage(self, agent, usage):
        with self.tx() as c:
            totals = self._getmeta(c, "usage") or {}
            own = totals.setdefault(agent, {"input_tokens": 0, "output_tokens": 0})
            for key in own:
                val = usage.get(key, 0)
                if isinstance(val, (int, float)) and val >= 0:
                    own[key] += int(val)
            self._meta(c, "usage", totals)

    def log(self, actor, kind, data, task_id=None):
        with self.tx() as c:
            self._event(c, actor, kind, task_id, data)

    def context(self, agent, value=None):
        with self.tx() as c:
            key = "context:" + agent
            if value is not None:
                self._meta(c, key, value)
            return self._getmeta(c, key)

    def recovery(self, value=_UNSET):
        """Persist the current bounded stall-recovery reminder for every agent."""
        with self.tx() as c:
            if value is _UNSET:
                return self._getmeta(c, "recovery")
            self._meta(c, "recovery", value)
            return value

    def memory(self, agent, value=None):
        with self.tx() as c:
            key = "memory:" + agent
            if value is not None:
                self._meta(c, key, value)
            return self._getmeta(c, key) or []

    def export(self):
        """Operator-readable projections; SQLite remains the source of truth."""
        with self.tx() as c:
            events = [dict(r) for r in c.execute("SELECT * FROM events ORDER BY id")]
            artifacts = [dict(r) for r in c.execute("SELECT * FROM artifacts")]
        target = self.root / "artifacts"
        target.mkdir(exist_ok=True)
        for artifact in artifacts:
            path = target / (artifact["id"] + ".md")
            # Recreate projections from immutable canonical content, never read them back.
            path.write_text(artifact["content"], encoding="utf-8")
        for event in events:
            event["data"] = json.loads(event["data"])
        (self.root / "events.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events), encoding="utf-8")
        snap = self.snapshot()
        (self.root / "status.json").write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        if snap["goal"]["status"] == "done":
            cand = next(x for x in snap["candidates"] if x["id"] == snap["goal"]["result_id"])
            artifact = next(x for x in artifacts if x["id"] == cand["artifact_id"])
            (self.root / "result.md").write_text(artifact["content"], encoding="utf-8")
        return snap
