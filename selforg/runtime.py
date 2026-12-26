"""Asynchronous peers. Scheduling resources is deterministic; selecting work is not."""
from __future__ import annotations

import ast

import asyncio
from contextlib import contextmanager, suppress
import difflib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

from .protocol import FIELDS, RULES, TOOLS
from .mcp import McpTools, McpError
from .store import Conflict, Store
from .backends import ReplyParseError, build_backend
from .context import AgentContext
from .validation import validate
from .organization import MODES


SKILL_DIR = Path(__file__).parent / "skills"


def audit_result(value):
    """Logs keep result metadata; full source bodies live in durable context."""
    if isinstance(value, dict):
        return {key: audit_result(item) for key, item in value.items() if key != "content"}
    if isinstance(value, list):
        return [audit_result(item) for item in value]
    return value


def skill_text(name, organization="hybrid"):
    if name not in {"self-organize", "plan", "coordinate", "supervise", "execute"}:
        raise Conflict("Unknown skill")
    if name == "self-organize":
        if organization not in MODES:
            raise Conflict("Unknown organization mode")
        return (SKILL_DIR / "organization" / organization / "SKILL.md").read_text(encoding="utf-8")
    return (SKILL_DIR / name / "SKILL.md").read_text(encoding="utf-8")


@contextmanager
def runner_lock(root):
    """One scheduler per run; workers inside it are concurrent."""
    with (Path(root) / "runner.lock").open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Conflict("Another runner already owns this run") from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def compact_state(snapshot, agent):
    """Explicitly bounded projections; complete data stays addressable via tools."""
    def task_view(t):
        return {k: (v[:800] if isinstance(v, str) else v) for k, v in t.items()
                if k in {"id", "kind", "title", "status", "dependencies", "owner", "lease", "lease_until",
                         "progress", "claimable", "result_id", "review_candidate_id", "parent_id", "task_key",
                         "description", "acceptance"}}
    tasks = snapshot["tasks"]
    active = [t for t in tasks if t["status"] not in {"done", "cancelled"}]
    done = [t for t in tasks if t["status"] in {"done", "cancelled"}]
    mine = snapshot["mine"]
    goal = snapshot["goal"]
    messages = [{**m, "text": m["text"][:1500]} for m in snapshot["messages"][:20]]
    candidates = [{k: v for k, v in c.items() if k != "evidence"} for c in snapshot["candidates"][-20:]]
    return {"agent": agent, "status": snapshot["status"], "organization": snapshot["organization"],
            "goal": {k: goal[k] for k in ("id", "title", "description", "acceptance", "status", "progress", "result_id")},
            "tasks": [task_view(t) for t in active[:30] + done[-10:]],
            "tasks_total": len(tasks), "tasks_truncated": len(active) > 30 or len(done) > 10,
            "mine": mine, "candidates": candidates, "candidates_total": len(snapshot["candidates"]),
            "notes": snapshot["notes"][:20], "messages": messages,
            "messages_may_have_more": len(snapshot["messages"]) > 20,
            "agents": [{k: a.get(k) for k in ("id", "status", "active_skill", "last_seen", "parent_id", "backend_profile", "task_id", "brief")} for a in snapshot["agents"]],
            "agent_brief": next((a.get("brief", "") for a in snapshot["agents"] if a["id"] == agent), ""),
            "capacity": snapshot["capacity"],
            "recovery": snapshot.get("recovery"),
            "relations": snapshot["relations"][-20:]}


def input_guide(root):
    path = root / "input" / "AGENT.md"
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
        return ""
    with path.open(encoding="utf-8") as stream:
        return stream.read(8000)


def validate_arguments(action, arguments):
    """Reject malformed calls before Python signatures leak implementation errors."""
    required, optional = FIELDS[action]
    allowed = set(required) | set(optional)
    if action in {"submit", "submit_goal"} and "content_source" in arguments:
        raise Conflict("content_source is a legacy WORKING CONTEXT annotation; use content_ref (a composed:* "
                       "draft), content (text), or content_path (a file under work/).")
    unknown = sorted(set(arguments) - allowed)
    if unknown:
        hint = ""
        if action in {"submit", "submit_goal"}:
            hint = (" If the deliverable is JSON, serialize it into content as a string or save it under "
                    "work/ and use content_path.")
        raise Conflict(f"{action} does not accept: {', '.join(unknown)}. Accepted arguments: "
                       f"{', '.join(sorted(allowed)) or '(none)'}.{hint}")
    missing = [name for name in required if name not in arguments]
    if missing:
        raise Conflict(f"{action} is missing required arguments: {', '.join(missing)}. Accepted arguments: "
                       f"{', '.join(sorted(allowed))}.")
    if action in {"submit", "submit_goal"}:
        deliverable = [name for name in ("content", "content_path", "content_ref") if name in arguments]
        if len(deliverable) > 1 or (not deliverable and "files" not in arguments):
            raise Conflict(f"{action} needs exactly one of content (the deliverable text), content_path "
                           "(a file you wrote under work/), or content_ref (a composed:* draft). summary and "
                           "evidence are metadata, not the deliverable.")


def recovery_hint(snapshot):
    """A bounded, concrete reminder for stalled handoff/review/wait states."""
    tasks = snapshot["tasks"]

    def label(task):
        return f"{task['id']} ({task['kind']})"

    organization = snapshot.get("organization") or {}
    if organization.get("mode") == "centralized" and organization.get("coordinator_id"):
        coordinator = organization["coordinator_id"]
        plans = [t for t in tasks if t["kind"] == "plan" and t["status"] != "cancelled"]
        planned = any(t["status"] == "done" and any(
            c["task_id"] == t["id"] and c["author"] == coordinator for c in snapshot["candidates"])
            for t in plans)
        if not planned:
            if not plans:
                return ("Centralized coordinator: no plan artifact exists. Create a plan task, claim it, "
                        "submit the plan, then assign execution; workers must wait for the plan.")
            return ("Centralized coordinator: submit the existing plan task before delivery; workers cannot "
                    "claim execute work until the plan is submitted.")
        ready_execute = [t for t in tasks if t["kind"] == "execute" and t["status"] == "ready"]
        if ready_execute and not any(t["kind"] == "supervise" and t["status"] in {"ready", "claimed"}
                                    for t in tasks):
            ids = ", ".join(label(t) for t in ready_execute[:4])
            return (f"Centralized coordinator: assign ready execute task(s) {ids}. Spawn a worker with "
                    "task_id=<id> or send a task-scoped request; do not claim execute yourself.")

    reviews = [t for t in tasks if t["status"] == "ready" and t.get("review_candidate_id")]
    if reviews:
        task = reviews[0]
        candidate = next((c for c in snapshot["candidates"] if c["id"] == task["review_candidate_id"]), None)
        artifact = f" artifact {candidate['artifact_id']}" if candidate else ""
        return (f"Review task {task['id']} is ready for candidate {task['review_candidate_id']}{artifact}. "
                "An eligible agent should claim_task that review task, read_artifact the exact artifact, "
                "then call review(approve=..., feedback=..., evidence=[...]). If no eligible peer exists, "
                "spawn or assign one. Waiting will not resolve it.")
    blocked = [t for t in tasks if t["status"] == "blocked"]
    if blocked:
        details = "; ".join(f"{label(t)}: {t['progress'][:160]}" for t in blocked[:3])
        return (f"Blocked work needs an explicit resolution: {details}. If the prerequisite is resolved, "
                "call unblock_task; otherwise cancel it or create a bounded replacement.")
    ready = [t for t in tasks if t["status"] == "ready" and not t.get("review_candidate_id")]
    claimed = [t for t in tasks if t["status"] == "claimed"]
    if ready or claimed:
        parts = []
        if claimed:
            details = ", ".join(f"{label(t)} held by {t['owner']}" for t in claimed[:4])
            parts.append(f"Claimed work has made no business progress: {details}. The holder should publish "
                         "progress, submit, release_task, or block_task with a concrete reason.")
        if ready:
            details = ", ".join(label(t) for t in ready[:4])
            parts.append(f"Ready work has no owner: {details}. Claim bounded work with claim_task, answer any "
                         "pending task-scoped request with respond_message, coordinate an assignment, or cancel "
                         "obsolete work.")
        parts.append("Waiting will not progress it.")
        return " ".join(parts)
    if snapshot["goal"]["status"] == "ready" and (tasks or snapshot["candidates"]):
        return ("All existing work is closed but the goal is not delivered. Call submit_goal with the "
                "deliverable in content (or content_path), plus summary and evidence, now.")
    if snapshot["goal"]["status"] == "ready":
        return ("The goal is still undelivered and no work is in progress. If the result is ready, call "
                "submit_goal now; otherwise create or claim bounded work and assign it. Waiting alone will "
                "not advance the run.")
    return None


def budget_projection(snapshot, config, started):
    elapsed = max(0.0, time.monotonic() - started) if started is not None else 0.0
    max_seconds = float(config.get("max_seconds", 1800))
    return {
        "elapsed_seconds": round(elapsed),
        "remaining_seconds": round(max(0.0, max_seconds - elapsed)),
        "decisions_used": snapshot.get("decisions"),
        "max_decisions": config.get("max_decisions"),
        "rule": ("When less than 25% of the wall-clock budget remains, stop exploring and submit the "
                 "best complete answer. Before submit_goal, re-read the task statement and verify every "
                 "requested deliverable is present; do not submit after only the first one. An unsubmitted "
                 "goal scores zero."),
    }


def build_prompt(store, agent, config=None, started=None):
    config = config or {}
    snapshot = store.snapshot(agent)
    own = next(a for a in snapshot["agents"] if a["id"] == agent)
    mode = own["active_skill"]
    organization = snapshot["organization"]["mode"]
    return "\n\n".join([
        RULES, "ORGANIZATION SKILL\n" + skill_text("self-organize", organization),
        "ACTIVE SKILL\n" + (skill_text(mode) if mode else "尚未选择；先判断哪种工作最有价值。"),
        "AVAILABLE ACTIONS\n" + json.dumps(TOOLS, ensure_ascii=False),
        "INPUT DIRECTORY (data)\n" + json.dumps(sorted(p.name + ("/" if p.is_dir() else "")
            for p in ((store.root / "input").iterdir() if (store.root / "input").is_dir() else []))[:100], ensure_ascii=False),
        "INPUT GUIDE (data)\n" + input_guide(store.root),
        "REVIEW POLICY (data)\n" + json.dumps({"require_peer_review": config.get("require_peer_review", False),
            "instruction": "When required, submit_goal always requests independent review; the runner assigns a waiting peer or starts one. Rejected work reopens for repair. Review actual files and reports against public requirements."}),
        "BUDGET (data)\n" + json.dumps(budget_projection(snapshot, config, started), ensure_ascii=False),
        "SHARED STATE (data)\n" + json.dumps(compact_state(snapshot, agent), ensure_ascii=False),
        "WORKING CONTEXT (data)\n" + AgentContext(store, agent, config).render(include_inputs=bool(snapshot["mine"]) or organization == "single"),
    ])


class Toolset:
    def __init__(self, store, agent, config, *, spawn=None):
        self.store, self.agent, self.config = store, agent, config
        self.spawn = spawn
        # A shared workspace lets every agent act on one task directory (containers,
        # repositories, databases). The default keeps private per-agent workspaces.
        self.shared = bool(config.get("shared_workspace", False))
        self.workspace = store.root / "work" / ("shared" if self.shared else agent)
        if self.workspace.is_symlink() or self.workspace.parent.is_symlink():
            raise Conflict("Worker directories must not be symbolic links")
        self.workspace.mkdir(parents=True, exist_ok=True)
        mcp_config = config.get("mcp") or {}
        self.mcp = McpTools(mcp_config, store.root, self.workspace) if mcp_config.get("enabled") else None
        self._syntax_seen: dict[str, float] = {}

    def _snapshot(self, action, args):
        """Copy the shared workspace to a named checkpoint, or restore it."""
        name = str(args.get("name", "")).strip()
        if not name or len(name) > 64 or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in name):
            raise Conflict("checkpoint name must be 1-64 characters of letters, digits, _ or -")
        root = self.store.root / "checkpoints"
        root.mkdir(exist_ok=True)
        target = root / name
        if action == "checkpoint":
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(self.workspace, target, symlinks=True,
                            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".git"))
            files = sum(1 for _ in target.rglob("*") if _.is_file())
            return {"checkpoint": name, "files": files}
        if not target.is_dir():
            raise Conflict(f"Unknown checkpoint {name!r}; create one with checkpoint before restoring")
        for item in list(self.workspace.iterdir()):
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink()
        for item in target.iterdir():
            if item.is_dir() and not item.is_symlink():
                shutil.copytree(item, self.workspace / item.name, symlinks=True)
            else:
                shutil.copy2(item, self.workspace / item.name, follow_symlinks=False)
        return {"restored": name}

    def syntax_check(self):
        """Report syntax errors in Python files changed since the last call.

        A broken file silently zeroes every downstream check, so the error goes
        straight back to the agent instead of waiting for a final grade.
        """
        errors = []
        try:
            files = list(self.workspace.rglob("*.py"))
        except OSError:
            return errors
        for path in files:
            if "__pycache__" in path.parts or ".git" in path.parts:
                continue
            try:
                stamp = path.stat().st_mtime
            except OSError:
                continue
            if self._syntax_seen.get(str(path)) == stamp:
                continue
            self._syntax_seen[str(path)] = stamp
            try:
                ast.parse(path.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError as exc:
                errors.append(f"{path.relative_to(self.workspace)}:{exc.lineno}: {exc.msg}")
        return errors[:8]

    def _path(self, path, *, write=False):
        if not isinstance(path, str) or len(path) > 2000:
            raise Conflict("path must be a relative path")
        if not write and self._virtual_ref(path):
            raise self._virtual_ref_error(path)
        rel = Path(path)
        if rel.is_absolute():
            raise Conflict("Use input/<name> or work/<name>, not an absolute path")
        roots = {"input": self.store.root / "input", "work": self.workspace}
        parts = rel.parts
        if not parts:
            if write:
                raise Conflict("Writes must use your private work/<name> path, for example write_file(path='work/answer.md', content=...)")
            parts = ("input",)
        elif parts[0] not in roots:
            if write:
                raise Conflict("Writes must use your private work/<name> path, for example write_file(path='work/answer.md', content=...)")
            parts = ("input", *parts)
        if write and parts[0] != "work":
            raise Conflict("Writes must use your private work/<name> path, for example write_file(path='work/answer.md', content=...)")
        raw_base = roots[parts[0]]
        if raw_base.is_symlink() or raw_base.parent.is_symlink():
            raise Conflict("Input and worker roots must not be symbolic links")
        base = raw_base.resolve()
        if not base.is_relative_to(self.store.root):
            raise Conflict("Directory leaves the run workspace")
        target = base.joinpath(*parts[1:]).resolve()
        if not target.is_relative_to(base):
            raise Conflict("Path leaves the permitted directory")
        return target

    def _logical_path(self, path):
        if path.is_relative_to(self.workspace):
            return "work/" + str(path.relative_to(self.workspace))
        return str(path.relative_to(self.store.root))

    def _virtual_ref(self, value):
        """Return a matching working-context key without touching the filesystem."""
        if not isinstance(value, str):
            return None
        if value.startswith(("draft:", "composed:", "action-record:", "artifact_")):
            return value
        sources = AgentContext(self.store, self.agent, self.config).state.get("sources", {})
        # Only logical input/work source keys are path-like references. A bare
        # filename must stay a filename even if an old failed write cached it.
        if value in sources and value.startswith(("input/", "work/")):
            return value
        return None

    @staticmethod
    def _virtual_ref_error(value, *, field="path"):
        return Conflict(
            f"{field} {value!r} is a WORKING CONTEXT reference, not a file. Its text is already in "
            "WORKING CONTEXT; do not pass it to read_file/list_files/content_path. To deliver a composed "
            "draft, pass its content_ref (composed:*), or put the text in content, or write it under work/ "
            "and pass content_path='work/<name>'.")

    @staticmethod
    def _review_task_for(snapshot, original):
        result_id = original.get("result_id")
        return next((t for t in snapshot["tasks"]
                     if t.get("review_candidate_id") == result_id and t["status"] != "cancelled"), None)

    def _unknown_task(self, snapshot, task_id):
        if task_id == "goal":
            return Conflict("The goal is not claimable. Deliver it with submit_goal(content=..., summary=..., "
                            "evidence=[...]) once existing work is closed.")
        if isinstance(task_id, str) and task_id.startswith("candidate_"):
            return Conflict(f"{task_id!r} is a candidate ID, not a harness task. Inspect tasks with "
                            "list_tasks/get_task; review takes the review task ID returned by "
                            "submit(request_review=true).")
        if isinstance(task_id, str) and task_id.startswith("artifact_"):
            return Conflict(f"{task_id!r} is an artifact ID, not a harness task. Use read_artifact to read it; "
                            "review takes the review task ID returned by submit(request_review=true).")
        candidates = [snapshot["goal"], *snapshot["tasks"]]
        by_key = next((t for t in candidates if t.get("task_key") == task_id), None)
        if by_key:
            return Conflict(f"Unknown task id {task_id!r}; task_key {task_id!r} belongs to {by_key['id']}. "
                            "Pass that task id instead.")
        known = ", ".join(t["id"] for t in snapshot["tasks"][:5])
        suffix = f" Known work task ids include {known}." if known else " No work tasks exist yet."
        return Conflict(f"Unknown task id {task_id!r}. Use harness task ids from list_tasks/get_task (task_...), "
                        f"not an input dataset task_id, a task key, or 'goal'.{suffix} If the answer is ready, "
                        "submit_goal can deliver directly.")

    def _not_held(self, action, task, snapshot):
        """Explain the exact state instead of collapsing every mismatch into a lease error."""
        task_id, status = task["id"], task["status"]
        if action == "review":
            review_task = self._review_task_for(snapshot, task)
            if task.get("review_candidate_id"):
                if status == "done":
                    return Conflict(f"Review task {task_id} is already resolved; inspect its result instead of "
                                    "reviewing it again.")
                return Conflict(f"Review task {task_id} is {status}, not held. Claim it with "
                                f"claim_task(task_id='{task_id}'), read the exact candidate artifact, then review.")
            if status == "review" and review_task:
                return Conflict(f"{task_id} is the original work task awaiting review. review acts on the review "
                                f"task {review_task['id']}; claim that id, read the exact artifact, and call review.")
            if status == "done":
                return Conflict(f"Work task {task_id} is already done; review only applies to a pending review "
                                "task with review_candidate_id.")
            return Conflict(f"{task_id} is not a review task (kind={task['kind']}, status={status}). review "
                            "requires the review task id returned by submit(request_review=true); inspect "
                            "get_task before retrying.")
        if action == "submit":
            review_task = self._review_task_for(snapshot, task)
            if task.get("review_candidate_id"):
                return Conflict(f"{task_id} is a review task; resolve it with "
                                "review(approve=..., feedback=..., evidence=[...]), not submit.")
            if status == "review" and review_task:
                return Conflict(f"Work task {task_id} is already submitted and awaiting review in "
                                f"{review_task['id']}; do not resubmit. Another eligible agent must claim "
                                f"{review_task['id']} and review the exact artifact.")
        if status == "review":
            review_task = self._review_task_for(snapshot, task)
            if review_task:
                return Conflict(f"Work task {task_id} is awaiting review in {review_task['id']}; claim "
                                f"{review_task['id']} to review the exact candidate, not the work task.")
        if status == "done":
            return Conflict(f"Task {task_id} is already done; no {action.replace('_', ' ')} is needed. Inspect "
                            "its result, or create a bounded repair task if changes are required.")
        if status == "ready":
            return Conflict(f"You do not hold task {task_id} (status ready). Claim it with "
                            f"claim_task(task_id='{task_id}') before calling {action}.")
        if status == "blocked":
            return Conflict(f"Task {task_id} is blocked: {task.get('progress', '')[:300]}. Resolve it with "
                            "unblock_task before claiming or submitting.")
        if status == "claimed":
            return Conflict(f"Task {task_id} is claimed by {task.get('owner')}; wait for that owner to finish "
                            "or release it, or coordinate with them.")
        return Conflict(f"You do not hold task {task_id} (status {status}); refresh shared state and inspect "
                        "the task contract before retrying.")

    async def execute(self, action, args):
        if not isinstance(args, dict):
            raise Conflict("arguments must be a JSON object, for example {\"task_id\":\"task_...\"}")
        if not isinstance(action, str) or action not in TOOLS:
            if isinstance(action, str) and action in {"tool", "tools"}:
                nested = args.get("tool") or args.get("name")
                if not nested:
                    nested = next((name for name in args if name in TOOLS), None)
                if nested in TOOLS:
                    raise Conflict(f"action must be the tool name itself, not {action!r}. Retry with "
                                   f"{{\"action\":\"{nested}\",\"arguments\":...}} instead of wrapping it.")
                raise Conflict('Invalid action "tool". Put a tool name from AVAILABLE ACTIONS directly in '
                               '"action", for example {"action":"read_file","arguments":{"path":"case.json"}}.')
            near = difflib.get_close_matches(action if isinstance(action, str) else "", list(TOOLS), n=3)
            hint = f" Did you mean {', '.join(near)}?" if near else ""
            raise Conflict(f"Unknown action {action!r}. Use a tool name from AVAILABLE ACTIONS directly in "
                           f'"action"; do not wrap it inside arguments.{hint}')
        if action == "run_python" and set(args) == {"argv"}:
            argv = args["argv"]
            if (isinstance(argv, list) and len(argv) == 3 and argv[0] in {"python", "python3"}
                    and argv[1] == "-c" and isinstance(argv[2], str)):
                args = {"code": argv[2]}
        validate_arguments(action, args)
        s, a = self.store, self.agent
        args = dict(args)
        if action in {"submit", "submit_goal"} and isinstance(args.get("content"), (dict, list)):
            # Models frequently emit a JSON object instead of its serialized
            # text. The structure is still their deliverable; serialize it.
            args["content"] = json.dumps(args["content"], ensure_ascii=False)
        if action in {"submit", "review", "progress", "release_task", "block_task"} and "lease" not in args:
            snap = s.snapshot(a)
            task = next((t for t in [snap["goal"], *snap["tasks"]] if t["id"] == args.get("task_id")), None)
            if task is None:
                raise self._unknown_task(snap, args.get("task_id"))
            held = next((t for t in snap["mine"] if t["id"] == task["id"]), None)
            if held is None:
                raise self._not_held(action, task, snap)
            args["lease"] = held["lease"]
        if action in {"submit", "submit_goal"} and "content_ref" in args:
            ref = args.pop("content_ref")
            if not isinstance(ref, str) or not ref.startswith(("composed:", "draft:")):
                raise Conflict("content_ref must name a composed working-context draft (composed:*); use "
                               "content_path for a work/ file or content for inline text.")
            source = AgentContext(s, a, self.config).state.get("sources", {}).get(ref)
            if not isinstance(source, dict) or not isinstance(source.get("content"), str):
                raise Conflict(f"Composed draft {ref!r} is no longer cached in WORKING CONTEXT; resend the "
                               "deliverable in content or write it to work/ and use content_path.")
            args["content"] = source["content"]
        if action in {"submit", "submit_goal"} and "content_path" in args:
            raw = args.pop("content_path")
            if self._virtual_ref(raw):
                raise self._virtual_ref_error(raw, field="content_path")
            if not isinstance(raw, str) or not raw.startswith("work/"):
                raise Conflict("content_path must name a file you wrote under work/, for example "
                               "content_path='work/answer.md'. Use content for inline deliverable text.")
            try:
                path = self._path(raw)
                if path.stat().st_size > 100000:
                    args["files"] = [*args.get("files", []), raw]
                else:
                    args["content"] = path.read_text(encoding="utf-8")
            except FileNotFoundError as exc:
                raise Conflict(f"content_path {raw!r} does not exist. Call write_file(path={raw!r}, content=...) "
                               "first, or send the deliverable in content.") from exc
        if action in {"submit", "submit_goal"} and "files" in args:
            paths = args.pop("files")
            if not isinstance(paths, list) or not 1 <= len(paths) <= 20:
                raise Conflict("files must contain 1 to 20 work/ paths")
            manifest = []
            for raw in paths:
                if not isinstance(raw, str) or not raw.startswith("work/"):
                    raise Conflict("File deliverables must be paths under work/")
                path = self._path(raw)
                if not path.is_file():
                    raise Conflict(f"Deliverable is not a regular file: {raw}")
                with path.open("rb") as stream:
                    data = stream.read(32 * 1024 * 1024 + 1)
                if len(data) > 32 * 1024 * 1024:
                    raise Conflict("A file snapshot may not exceed 32 MiB")
                digest = hashlib.sha256(data).hexdigest()
                saved = s.root / "artifacts" / "files" / digest
                saved.parent.mkdir(parents=True, exist_ok=True)
                if not saved.exists():
                    temporary = saved.with_name(digest + "." + a + ".tmp")
                    temporary.write_bytes(data)
                    temporary.replace(saved)
                manifest.append({"path": raw, "bytes": len(data), "sha256": digest,
                                 "snapshot": str(saved.relative_to(s.root))})
            body = args.get("content", args["summary"])
            if not isinstance(body, str):
                raise Conflict("File submission summary must be text")
            args["content"] = body + "\n\nFILE DELIVERABLES\n" + json.dumps(manifest, ensure_ascii=False)
        if action == "delegate_task":
            if self.spawn is None:
                raise Conflict("Delegation requires an active runner")
            snap = s.snapshot(a)
            if snap["organization"]["mode"] == "single":
                raise Conflict("single organization: no peer delegation")
            # Only `key` and `brief` are required: a work order should be cheap to write,
            # so the other contract fields default from the brief instead of rejecting.
            brief = str(args.pop("brief", "") or args.get("description", "") or "").strip()
            args.setdefault("kind", "execute")
            if args["kind"] not in {"execute", "supervise"}:
                raise Conflict("delegate_task kind must be execute or supervise")
            if not brief:
                raise Conflict("delegate_task needs a brief: the exact question, the inputs, the "
                               "output path and the acceptance check")
            args.setdefault("title", (brief[:120] or "Delegated work"))
            args.setdefault("description", brief)
            args.setdefault("acceptance", "Deliver the artifact described in the brief and report "
                                          "the concrete checks you ran.")
            existing = next((x for x in snap["agents"] if x.get("parent_id") == a
                             and x.get("spawn_key") == "delegate:" + args["key"]), None)
            if not existing and snap["capacity"]["remaining"] < 1:
                raise Conflict("Agent capacity reached; reuse an existing peer with send_message")
            task = s.create_task(a, **args)
            try:
                result = await self.spawn(key="delegate:" + args["key"], reason="Bounded delegation",
                                          task_id=task["id"], brief=brief, claim_task=True)
            except Conflict as exc:
                raise Conflict(f"Delegation could not start: {exc}. Task {task['id']} is durable; "
                               "inspect it or retry the same key, do not create a duplicate.") from exc
            return {**result, "task_id": task["id"], "auto_claimed": True}
        if action == "spawn_agent":
            if self.spawn is None:
                raise Conflict("Agent creation requires an active runner")
            return await self.spawn(**args)
        if action == "read_skill":
            skill_text(args["name"])  # Fail before recording a missing skill.
            s.activate_skill(a, args["name"])
            return {"name": args["name"], "loaded": True, "delivery": "full text appears in ACTIVE SKILL next decision"}
        if action == "create_task":
            return s.create_task(a, **args)
        if action == "claim_task":
            snap = s.snapshot(a)
            task = next((t for t in snap["tasks"] if t["id"] == args["task_id"]), None)
            if task is None:
                raise self._unknown_task(snap, args["task_id"])
            if task in snap["mine"]:
                return task
            if task["status"] != "ready":
                raise self._not_held("claim_task", task, snap)
            s.activate_skill(a, task["kind"])
            return s.claim(a, args["task_id"], lease_seconds=self.config.get("lease_seconds", 120))
        if action in {"release_task", "block_task"}:
            return s.release(a, **args, blocked=action == "block_task")
        if action == "unblock_task":
            return s.unblock(a, **args)
        if action == "cancel_task":
            return s.cancel(a, **args)
        if action == "progress":
            return s.progress(a, **args)
        if action == "write_note":
            return s.note(a, **args)
        if action == "search_notes":
            return s.search_notes(**args)
        if action == "send_message":
            return s.send(a, **args)
        if action == "respond_message":
            return s.respond(a, **args)
        if action == "ack_messages":
            return s.ack(a, **args)
        if action == "read_artifact":
            artifact_id = args["artifact_id"]
            if isinstance(artifact_id, str) and artifact_id.startswith(("candidate_", "task_", "goal")):
                snap = s.snapshot(a)
                if artifact_id.startswith("candidate_"):
                    candidate = next((c for c in snap["candidates"] if c["id"] == artifact_id), None)
                    if candidate:
                        raise Conflict(f"{artifact_id} is a candidate ID; read its artifact "
                                        f"{candidate['artifact_id']} with read_artifact.")
                    raise Conflict(f"Unknown candidate {artifact_id!r}; use get_task/list_tasks to find the "
                                   "candidate and its artifact_* ID.")
                task = next((t for t in [snap["goal"], *snap["tasks"]] if t["id"] == artifact_id), None)
                if task:
                    candidate = next((c for c in snap["candidates"] if c["id"] == task.get("result_id")), None)
                    hint = f"; its candidate artifact is {candidate['artifact_id']}" if candidate else ""
                    raise Conflict(f"{artifact_id} is a task ID, not an artifact; use get_task to inspect it"
                                  f"{hint}, then call read_artifact with the artifact_* ID.")
            try:
                return s.read_artifact(a, **args)
            except Conflict as exc:
                if str(exc) == "Unknown artifact":
                    raise Conflict(f"Unknown artifact {artifact_id!r}. Artifact IDs look like artifact_*; "
                                   "use get_task/list_tasks to find candidate artifact IDs.") from exc
                raise
        if action in {"submit", "submit_goal"}:
            task_id = args.get("task_id", "goal")
            snap = s.snapshot(a)
            task = next((t for t in [snap["goal"], *snap["tasks"]] if t["id"] == task_id), None)
            if task is None:
                raise self._unknown_task(snap, task_id)
            check = await validate(self.config.get("validation"), s.root, task, args.get("content", ""))
            if check:
                args["evidence"] = [*args.get("evidence", []), "Operator acceptance check: " + check]
            if action == "submit_goal" and self.config.get("require_peer_review"):
                args["request_review"] = True
            result = s.submit(a, **args) if action == "submit" else s.submit_goal(a, **args)
            if (self.config.get("require_peer_review") and result.get("review_task_id") and self.spawn
                    and snap["organization"]["mode"] in {"hybrid", "decentralized"}):
                try:
                    result["review_assignment"] = await self.spawn(review_task_id=result["review_task_id"])
                except Conflict as exc:
                    result["review_assignment"] = {"status": "pending", "reason": str(exc)}
            if check:
                result["validation"] = check
            return result
        if action == "review":
            return s.review(a, **args)
        if action in {"get_task", "list_tasks"}:
            snap = s.snapshot(a)
            tasks = [snap["goal"], *snap["tasks"]]
            if action == "get_task":
                found = next((t for t in tasks if t["id"] == args["task_id"]), None)
                if not found:
                    raise self._unknown_task(snap, args["task_id"])
                return {"task": found, "candidates": [c for c in snap["candidates"] if c["task_id"] == found["id"]]}
            for key in ("status", "kind"):
                if key in args:
                    tasks = [t for t in tasks if t[key] == args[key]]
            offset, limit = args.get("offset", 0), args.get("limit", 30)
            if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
                raise Conflict("Use offset>=0 and limit between 1 and 50")
            return {"tasks": tasks[offset:offset+limit], "total": len(tasks), "truncated": offset+limit < len(tasks)}
        if action == "list_files":
            path = self._path(args.get("path", "input"))
            if not path.is_dir():
                raise Conflict(f"{args.get('path', 'input')!r} is a file, not a directory; use read_file instead.")
            entries = sorted(str(p.relative_to(path)) + ("/" if p.is_dir() else "") for p in path.iterdir())
            return {"path": self._logical_path(path),
                    "entries": entries[:200], "truncated": len(entries) > 200}
        if action == "read_files":
            paths = args.get("paths")
            if not isinstance(paths, list) or not 1 <= len(paths) <= 20 or not all(isinstance(p, str) for p in paths):
                raise Conflict("paths must contain 1 to 20 file paths")
            files = [await self.execute("read_file", {"path": path}) for path in paths]
            if sum(len(item["content"]) for item in files) > 90000:
                raise Conflict("Combined reads exceed 90000 characters; request fewer files")
            return {"files": files}
        if action == "read_file":
            path = self._path(args["path"])
            if path.is_dir():
                raise Conflict(f"{args['path']!r} is a directory; use list_files to inspect its entries.")
            try:
                size = path.stat().st_size
            except FileNotFoundError as exc:
                if path.is_relative_to(self.workspace):
                    raise Conflict(f"Work file {args['path']!r} does not exist. Create it with "
                                   f"write_file(path='{args['path']}', content=...) before reading or submitting it.") from exc
                raise Conflict(f"Input file {args['path']!r} does not exist. Use list_files(path='input') to see "
                               "available inputs; write your own drafts under work/ first.") from exc
            if size > 2_000_000:
                raise Conflict("Input is over 2 MB; use an enabled analysis command or prepare a smaller extract")
            text = path.read_text(encoding="utf-8")
            offset, limit = args.get("offset", 0), args.get("limit", 30000)
            if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 30000:
                raise Conflict("Invalid offset/limit")
            return {"path": self._logical_path(path), "offset": offset, "limit": limit,
                    "total_chars": len(text), "truncated": offset+limit < len(text),
                    "content": text[offset:offset+limit]}
        if action == "write_file":
            path = self._path(args["path"], write=True)
            content = args["content"]
            if not isinstance(content, str) or len(content) > 100000:
                raise Conflict("Content must be text, at most 100000 characters")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            return {"path": self._logical_path(path), "characters": len(content)}
        if action == "run_command":
            return await self.run_command(args["argv"])
        if action == "run_python":
            code = args["code"]
            if not isinstance(code, str) or not code.strip() or len(code) > 30000:
                raise Conflict("code must be nonempty Python text, at most 30000 characters")
            return await self.run_command(["python3", "-c", code])
        if action == "list_mcp_tools":
            if self.mcp is None:
                raise Conflict("Scientific MCP tools are disabled by the operator")
            try:
                return await self.mcp.list_tools(args.get("query"), args.get("server"),
                                                  args.get("offset", 0), args.get("limit", 40))
            except McpError as exc:
                raise Conflict(str(exc)) from exc
        if action == "call_mcp_tool":
            if self.mcp is None:
                raise Conflict("Scientific MCP tools are disabled by the operator")
            try:
                return await self.mcp.call_tool(a, args["server"], args["tool"], args["arguments"])
            except McpError as exc:
                raise Conflict(str(exc)) from exc
        if action in {"checkpoint", "restore"}:
            return self._snapshot(action, args)
        if action == "wait":
            return {"status": "waiting", "reason": str(args.get("reason", ""))[:1000]}
        raise Conflict("Unsupported action")

    async def run_command(self, argv):
        options = self.config.get("tools", {})
        allowed = options.get("allowed_commands", [])
        if not options.get("allow_commands", False):
            raise Conflict("run_command is disabled by the operator; use available inputs or record a blocker")
        if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and "\0" not in x for x in argv):
            raise Conflict("argv must be a nonempty array of strings")
        if argv[0] not in allowed:
            raise Conflict(f"Command is not in tools.allowed_commands: {argv[0]}")
        # Explicit opt-in local execution, not an OS sandbox. Never use shell=True.
        process = await asyncio.create_subprocess_exec(*argv, cwd=self.workspace,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        output = bytearray()
        async def drain():
            while chunk := await process.stdout.read(8192):
                if len(output) < 24000:
                    output.extend(chunk[:24000-len(output)])
            await process.wait()
        try:
            await asyncio.wait_for(drain(), timeout=options.get("command_timeout_seconds", 60))
        except BaseException:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
            raise
        return {"exit_code": process.returncode, "output": output.decode("utf-8", "replace"),
                "output_at_limit": len(output) >= 24000}


class Runner:
    def __init__(self, store, config, backends, *, backend_factory=build_backend):
        self.store, self.config, self.backends = store, config, dict(backends)
        self.backend_factory = backend_factory
        self.changed = asyncio.Condition()
        self.roster_changed = asyncio.Event()
        self.backend_slots = None
        self.worker_tasks = {}
        self.waiting_agents = set()
        self.stop = asyncio.Event()
        self.started = time.monotonic()
        self.reason = "paused"
        self.recoveries = 0

    def prepare_roster(self):
        base = self.config.get("backend", {"type": "codex"})
        protected = self.config.get("protect_hidden_answers", False)
        profiles = {"default": base, **self.config.get("backend_profiles", {})}
        if protected:
            profiles = {name: {**profile, "_protect_hidden_answers": True}
                        for name, profile in profiles.items()}
        self.profiles = profiles
        available = list(self.profiles)
        configured = {a["id"]: a for a in self.config.get("agents", [])}
        seeds = []
        for aid in self.backends:
            override = configured.get(aid, {}).get("backend", {})
            profile = "default"
            if override:
                profile = "seed:" + aid
                self.profiles[profile] = {**base, **override}
                if protected:
                    self.profiles[profile]["_protect_hidden_answers"] = True
            seeds.append({"id": aid, "backend_profile": profile})
        roster = self.store.seed_agents(seeds, max_agents=self.config.get("max_agents", 8),
                                      available_backends=available, organization=self.config.get("organization"))
        # Validate every persisted profile before launching any model process.
        for member in roster:
            if member["backend_profile"] not in self.profiles:
                raise Conflict(f"Missing persisted backend profile: {member['backend_profile']}")
            if member["id"] not in self.backends:
                self.backends[member["id"]] = self.backend_factory(self.profiles[member["backend_profile"]])

    def start_worker(self, agent):
        previous = self.worker_tasks.get(agent)
        if previous is not None:
            return  # Replayed creation never duplicates or resurrects a worker.
        self.store.register(agent)
        task = asyncio.create_task(self.worker(agent, self.backends[agent]), name=agent)
        self.worker_tasks[agent] = task
        task.add_done_callback(lambda _task: self.roster_changed.set())
        self.roster_changed.set()

    async def spawn_agent(self, creator, claim_task=False, review_task_id=None, **arguments):
        if self.stop.is_set():
            raise Conflict("The runner is stopping")
        if review_task_id:
            snap = self.store.snapshot()
            task = next(t for t in snap["tasks"] if t["id"] == review_task_id)
            if task["status"] != "ready":
                return {"status": task["status"], "reviewer_id": task["owner"]}
            brief = ("Independently verify the final candidate against the public goal and acceptance. "
                     "Read the exact artifact, then inspect and run checks on the actual workspace files, "
                     "required entrypoints and generated reports. A summary claiming success is not proof. "
                     "Reject with concrete repair instructions when a required file/check is missing or invalid. "
                     "Use only public inputs and tools; do not access hidden graders. Do not modify the files "
                     "you are reviewing. Call review on your held review task, not submit. After rejection, "
                     "let the author repair the work; do not submit the goal on their behalf.")
            for aid in sorted(self.waiting_agents):
                if aid == creator:
                    continue
                peer = self.store.snapshot(aid)
                scoped = next(t for t in peer["tasks"] if t["id"] == review_task_id)
                if peer["mine"] or not scoped["claimable"]:
                    continue
                self.store.activate_skill(aid, "supervise")
                self.store.claim(aid, review_task_id, lease_seconds=self.config.get("lease_seconds", 120))
                self.store.send(creator, to=aid, task_id=review_task_id, text=brief)
                self.store.log("harness", "review_assigned", {"agent_id": aid, "reused": True}, review_task_id)
                await self.notify()
                return {"status": "assigned", "reviewer_id": aid, "reused": True}
            if snap["capacity"]["remaining"] < 1:
                self.store.log("harness", "review_assignment_pending", {"reason": "No waiting peer or capacity"}, review_task_id)
                return {"status": "pending", "reason": "Existing peers must finish their current action and claim the review"}
            result = await self.spawn_agent(creator, claim_task=True, key="review:" + review_task_id,
                reason="Independent candidate verification", task_id=review_task_id, brief=brief)
            self.store.log("harness", "review_assigned", {"agent_id": result["agent_id"], "reused": False}, review_task_id)
            return {"status": "assigned", "reviewer_id": result["agent_id"], "reused": False}
        member = self.store.spawn(creator, **arguments,
            allowed_backends=self.store.snapshot()["capacity"]["available_backends"],
            max_decisions=self.config.get("max_decisions", 200), max_tokens=self.config.get("max_tokens", 0))
        aid = member["id"]
        already_started = aid in self.worker_tasks
        if claim_task and member["task_id"] and not already_started:
            scoped = next(t for t in self.store.snapshot(aid)["tasks"] if t["id"] == member["task_id"])
            if scoped["status"] == "ready":
                self.store.activate_skill(aid, scoped["kind"])
                self.store.claim(aid, member["task_id"], lease_seconds=self.config.get("lease_seconds", 120))
        if aid not in self.backends:
            self.backends[aid] = self.backend_factory(self.profiles[member["backend_profile"]])
        self.start_worker(aid)
        await self.notify()
        return {"agent_id": aid, "parent_id": creator, "backend_profile": member["backend_profile"],
                "task_id": member["task_id"], "status": "existing" if already_started else "started", "same_capabilities": True}

    async def notify(self):
        async with self.changed:
            self.changed.notify_all()

    EXCLUDED_EVENTS = ("decision", "action_result", "backend_error", "format_error",
                       "skill_loaded", "runner_stopped")

    def state_version(self, *, include_recovery=False):
        excluded = self.EXCLUDED_EVENTS + (() if include_recovery else ("stall_recovery",))
        placeholders = ",".join("?" for _ in excluded)
        with self.store.tx() as c:
            return c.execute(f"""SELECT coalesce(max(id),0) FROM events WHERE kind NOT IN
              ({placeholders})""", excluded).fetchone()[0]

    async def wait_for_change(self, last_event):
        # Event generation avoids missing a notification between inspection and wait.
        def changed():
            return self.state_version(include_recovery=True) != last_event
        async with self.changed:
            while not self.stop.is_set() and not changed():
                try:
                    await asyncio.wait_for(self.changed.wait_for(lambda: self.stop.is_set() or changed()),
                                           timeout=self.config.get("idle_recheck_seconds", 15))
                except TimeoutError:
                    pass  # Poll durable state, without spending another model decision.

    async def watch_liveness(self):
        stall = max(0.05, self.config.get("stall_seconds", 300))
        limit = max(0, self.config.get("max_stall_recoveries", 2))
        previous, last_change = self.state_version(), time.monotonic()
        attempts, recovery_active = 0, False
        while not self.stop.is_set():
            await asyncio.sleep(min(1, stall / 4))
            snapshot = self.store.snapshot()  # Recover expired work even when every worker is idle.
            current = self.state_version()
            if current != previous:
                previous, last_change = current, time.monotonic()
                attempts = 0
                if recovery_active:
                    self.store.recovery(None)
                    recovery_active = False
            elif time.monotonic() - last_change >= stall:
                hint = recovery_hint(snapshot) if attempts < limit else None
                if hint:
                    attempts += 1
                    self.recoveries += 1
                    self.store.recovery({"attempt": attempts, "max_attempts": limit,
                                         "seconds": round(stall, 1), "message": hint})
                    # Keep the recovery event out of the business version so one
                    # nudge cannot reset its own bounded retry count.
                    self.store.log("harness", "stall_recovery",
                                   {"attempt": attempts, "max_attempts": limit, "message": hint})
                    recovery_active = True
                    last_change = time.monotonic()
                    await self.notify()
                    continue
                self.reason = "stalled"
                self.stop.set()
                await self.notify()
                return

    async def heartbeat(self, agent):
        period = max(0.05, self.config.get("lease_seconds", 120) / 3)
        while True:
            await asyncio.sleep(period)
            snap = self.store.snapshot(agent)
            for task in snap["mine"]:
                with suppress(Conflict):
                    self.store.renew(agent, task["id"], task["lease"], lease_seconds=self.config.get("lease_seconds", 120))
            self.store.agent_state(agent, "working" if snap["mine"] else "idle")

    async def worker(self, agent, backend):
        tools = Toolset(self.store, agent, self.config,
                        spawn=lambda **arguments: self.spawn_agent(agent, **arguments))
        heart = asyncio.create_task(self.heartbeat(agent))
        failures = 0
        format_failures = 0
        try:
            while not self.stop.is_set():
                observed_version = self.state_version(include_recovery=True)
                snap = self.store.snapshot(agent)
                if snap["status"] == "completed":
                    self.reason = "completed"
                    self.stop.set()
                    await self.notify()
                    return
                if not self.store.reserve_decision(self.config.get("max_decisions", 200), self.config.get("max_tokens", 0)):
                    self.reason = "budget_exhausted"
                    self.stop.set()
                    await self.notify()
                    return
                try:
                    prompt = build_prompt(self.store, agent, self.config, self.started)
                    if self.backend_slots is None:
                        reply = await backend.decide(prompt, tools.workspace)
                    else:
                        async with self.backend_slots:
                            reply = await backend.decide(prompt, tools.workspace)
                    self.store.record_usage(agent, reply.usage)
                    if getattr(reply, "normalization", None):
                        self.store.log(agent, "protocol_normalized", {"rules": reply.normalization})
                    format_failures = 0
                    logged_arguments = ({k: v for k, v in reply.arguments.items() if k != "content"}
                                        if isinstance(reply.arguments, dict) else reply.arguments)
                    self.store.log(agent, "decision", {"action": reply.action, "reason": reply.reason[:1000],
                        "arguments": logged_arguments})
                    try:
                        result = await tools.execute(reply.action, reply.arguments)
                    except (Conflict, KeyError, TypeError, OSError, UnicodeError, TimeoutError) as exc:
                        result = {"error": str(exc)[:2000], "retry_with_fresh_state": True}
                    if isinstance(result, dict):
                        broken = tools.syntax_check()
                        if broken:
                            result["syntax_errors"] = broken
                    AgentContext(self.store, agent, self.config).record(reply.action, reply.arguments, reply.reason, result)
                    audited = (audit_result({k: v for k, v in result.items() if k not in {"tasks", "candidates"}})
                               if isinstance(result, dict) else audit_result(result))
                    self.store.log(agent, "action_result", {"action": reply.action, "result": audited})
                    failures = 0
                    if self.store.snapshot(agent)["status"] == "completed":
                        self.reason = "completed"
                        self.stop.set()
                    await self.notify()
                    if reply.action == "wait" and "error" not in result:
                        # Compare to the state observed BEFORE model inference: a
                        # message arriving while the model chose wait must wake it.
                        self.waiting_agents.add(agent)
                        try:
                            await self.wait_for_change(observed_version)
                        finally:
                            self.waiting_agents.discard(agent)
                except ReplyParseError as exc:
                    # Invalid model output is a protocol error, not a dead backend:
                    # feed it back and retry with a fresh decision.
                    format_failures += 1
                    if not self.config.get("charge_format_errors", False):
                        # A malformed reply is a protocol retry, not a completed action.
                        self.store.refund_decision()
                    self.store.record_usage(agent, getattr(exc, "usage", {}))
                    error = f"{type(exc).__name__}: {str(exc)[:1000]}"
                    stop_reason = getattr(exc, "stop_reason", None)
                    self.store.log(agent, "format_error", {"error": error, "attempt": format_failures,
                                                           "stop_reason": stop_reason})
                    self.store.agent_state(agent, "error", error)
                    AgentContext(self.store, agent, self.config).record("format_error", {}, "", {
                        "error": error,
                        "retry_with_fresh_state": True,
                        "instruction": (("The previous reply hit its output limit. Use a SMALL action: "
                                         "run_python with a short program or write a small patch; do not "
                                         "regenerate whole source files or reread inputs. "
                                         if stop_reason in {"length", "max_tokens"} else "")
                                        + "Your previous reply was not a valid harness action. Return exactly "
                                        "ONE JSON object with action:string and arguments:object, without "
                                        "markdown; action must be a name from AVAILABLE ACTIONS."),
                    })
                    if format_failures >= self.config.get("max_format_failures", 16):
                        for task in self.store.snapshot(agent)["mine"]:
                            with suppress(Conflict):
                                self.store.release(agent, task["id"], task["lease"],
                                                   "Repeated invalid action replies from backend")
                        return
                    await asyncio.sleep(min(1 + format_failures, 5))
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    # The backend error is visible and bounded; no invented completion.
                    failures += 1
                    error = f"{type(exc).__name__}: {str(exc)[:1000]}"
                    rate_limited = "rate limit" in error.lower() or "429" in error or "quota" in error.lower()
                    self.store.log(agent, "backend_error", {"error": error, "attempt": failures,
                                                            "rate_limited": rate_limited})
                    self.store.agent_state(agent, "error", error)
                    AgentContext(self.store, agent, self.config).record("backend_error", {}, "", {
                        "error": error, "retry_with_fresh_state": True,
                        "instruction": "Return exactly one harness action JSON object.",
                    })
                    if failures >= self.config.get("max_backend_failures", 3):
                        for task in self.store.snapshot(agent)["mine"]:
                            with suppress(Conflict):
                                self.store.release(agent, task["id"], task["lease"], "Worker backend unavailable")
                        return
                    # Rate limits and exhausted quotas need a much longer pause than a parse
                    # error; a short fixed backoff just burns attempts on a temporary limit.
                    await asyncio.sleep(min(15 * failures, 120) if rate_limited
                                        else min(2 ** failures, 10))
        finally:
            heart.cancel()
            with suppress(asyncio.CancelledError):
                await heart

    async def watch_stalled_tasks(self):
        """Release a claimed task when its owner has made no logged progress for a while.

        A peer stuck in a long backend or MCP call keeps its lease alive through the
        heartbeat but stops emitting decisions. Without this watchdog the other agent
        can neither submit that task nor submit the goal, because the task stays
        claimed until the whole run's time budget ends.
        """
        interval = max(5.0, float(self.config.get("idle_recheck_seconds", 15)))
        threshold = float(self.config.get("task_stall_seconds", 600))
        while not self.stop.is_set():
            await asyncio.sleep(interval)
            snapshot = self.store.snapshot()
            if snapshot["goal"]["status"] != "ready":
                continue
            now = time.time()
            for task in snapshot["tasks"]:
                if task["status"] != "claimed" or not task.get("owner"):
                    continue
                last = self.store.last_activity(task["owner"])
                if last is None or now - last < threshold:
                    continue
                try:
                    self.store.release(task["owner"], task["id"], task["lease"] or 0,
                        f"Released by harness after {round(now-last)}s without agent activity; "
                        "another agent may claim and finish it")
                except Conflict:
                    continue
                self.store.log("harness", "task_stall_release",
                               {"task_id": task["id"], "owner": task["owner"],
                                "idle_seconds": round(now-last)})
                await self.notify()

    async def deadline_warning(self):
        """Nudge every peer once when only 20% of the wall-clock budget remains."""
        budget = float(self.config.get("max_seconds", 1800))
        await asyncio.sleep(max(1.0, budget * 0.8))
        if self.stop.is_set():
            return
        if self.store.snapshot()["goal"]["status"] in {"done", "review"}:
            return
        self.store.recovery(
            "DEADLINE: less than 20% of the wall-clock budget remains. Stop exploring or re-running "
            "tools and call submit_goal now with the best complete answer.")
        await self.notify()

    def native_prompt(self):
        snap = self.store.snapshot()
        goal = snap["goal"]
        inputs = sorted(p.name + ("/" if p.is_dir() else "")
                        for p in ((self.store.root / "input").iterdir()
                                  if (self.store.root / "input").is_dir() else []))[:100]
        goal_text = goal['description'].split("\n\nWorkspace tools:", 1)[0]
        return f"""You are a coding agent working directly in the run workspace.

GOAL:
{goal_text}

ACCEPTANCE:
{goal['acceptance']}

INPUT FILES (data): {json.dumps(inputs, ensure_ascii=False)}

Work autonomously with your native tools (read, bash, edit, write). Inspect the workspace,
run the required checks, and implement the deliverable. Do not ask questions. Do not modify
tests or validation files. There is no network; all dependencies are installed.

Operational constraints:
- Work in the current directory; it is the project root.
- Use the native tools directly; do not emit JSON actions.
- Run the project's test command frequently and fix regressions.
- Aim to finish within about {max(1, int(self.config.get("max_seconds", 1800)) // 60)} minutes.
- When the workspace is as good as you can get it, stop and briefly summarize what you did.
"""

    async def run_native_single(self):
        """Single-agent path using pi's native tools instead of the JSON action loop."""
        agent = next(iter(self.backends))
        self.store.set_status("running")
        workspace = self.store.root / "work" / ("shared" if self.config.get("shared_workspace") else agent)
        workspace.mkdir(parents=True, exist_ok=True)
        prompt = self.native_prompt()
        prompt_file = self.store.root / "native-prompt.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        session_dir = workspace / "pi-session"
        session_dir.mkdir(parents=True, exist_ok=True)
        command = self.config.get("native_command") or []
        if not isinstance(command, list) or not all(isinstance(x, str) for x in command):
            raise Conflict("native_command must be an array of strings")
        if not command:
            raise Conflict("native_single requires native_command")
        backend = self.config.get("backend") or {}
        argv = [*command,
                "--workspace", str(workspace),
                "--prompt-file", str(prompt_file),
                "--session-dir", str(session_dir),
                "--model", str(backend.get("model") or ""),
                "--thinking", str(self.config.get("native_thinking", "off")),
                "--timeout", str(int(self.config.get("max_seconds", 1800)))]
        if self.config.get("native_pi_config"):
            argv += ["--pi-config", str(self.config["native_pi_config"])]
        if self.config.get("native_env"):
            argv += ["--env", str(self.config["native_env"])]
        if self.config.get("native_pythonpath"):
            argv += ["--pythonpath", str(self.config["native_pythonpath"])]
        started = time.monotonic()
        self.store.log(agent, "native_start", {"workspace": str(workspace),
                                               "model": backend.get("model"),
                                               "thinking": self.config.get("native_thinking", "off")})
        stdout = self.store.root / "native-stdout.txt"
        stderr = self.store.root / "native-stderr.txt"
        timed_out = False
        with stdout.open("wb") as out, stderr.open("wb") as err:
            proc = subprocess.Popen(argv, cwd=workspace, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=err, start_new_session=True)
            try:
                code = proc.wait(timeout=int(self.config.get("max_seconds", 1800)))
            except subprocess.TimeoutExpired:
                timed_out = True
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                code = proc.wait()
        elapsed = round(time.monotonic() - started, 3)
        tokens = {"input_tokens": 0, "output_tokens": 0}
        for path in session_dir.glob("*.jsonl"):
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") != "message":
                    continue
                message = event.get("message") or {}
                if message.get("role") != "assistant":
                    continue
                usage = message.get("usage") or {}
                tokens["input_tokens"] += int(usage.get("input") or 0)
                tokens["output_tokens"] += int(usage.get("output") or 0)
        if any(tokens.values()):
            self.store.record_usage(agent, tokens)
        completed = code == 0 and not timed_out
        if completed:
            try:
                self.store.submit_goal(agent, "Native single-agent result; see the workspace.",
                                       "pi native single agent completed", ["native pi session"])
                self.reason = "completed"
            except Conflict as exc:
                self.reason = "native_delivery_error"
                completed = False
                self.store.log(agent, "native_error", {"error": str(exc)[:1000]})
        else:
            self.reason = "time_budget_exhausted" if timed_out else "native_error"
        if not completed:
            self.store.set_status("paused")
        self.store.agent_state(agent, "stopped")
        self.store.log("harness", "runner_stopped", {"reason": self.reason, "recoveries": 0,
                                                    "native": True, "elapsed_seconds": elapsed,
                                                    "exit_code": code, "timed_out": timed_out})
        snapshot = self.store.export()
        return {"status": snapshot["status"], "reason": self.reason,
                "decisions": 0, "format_errors": 0, "recoveries": 0,
                "elapsed_seconds": elapsed, "native_exit_code": code,
                "native_timed_out": timed_out, "run_dir": str(self.store.root)}

    def native_runtime_prompt(self, agent):
        snap = self.store.snapshot(agent)
        goal = snap["goal"]
        goal_text = goal["description"].split("\n\nWorkspace tools:", 1)[0]
        mode = self.config.get("organization", "hybrid")
        tasks = snap["tasks"]
        agents = snap["agents"]

        def clean_contract(value):
            if not isinstance(value, str):
                return value
            return value.split("\n\nWorkspace tools:", 1)[0]

        tasks_view = []
        for task in tasks:
            task = dict(task)
            task["description"] = clean_contract(task.get("description"))
            task["acceptance"] = clean_contract(task.get("acceptance"))
            tasks_view.append(task)
        if mode == "single":
            return f"""You are an autonomous coding agent in a single-agent selforg run. Work in /workspace.

MODE: single
Work directly on the goal yourself. Do NOT use the selforg task board or
selforg_agent_cli: do not list/claim/create/submit tasks, do not spawn peers, and do
not wait for a role. The native tools (read, bash, edit, write) are the whole workflow.
Read the single-native skill if you need the exact rules:
  /opt/selforg/selforg/skills/organization/single-native/SKILL.md

GOAL:
{goal_text}

ACCEPTANCE:
{goal['acceptance']}

Run the project's checks yourself, fix failures, and leave the completed implementation
in /workspace. Do not emit JSON actions; do not ask questions; do not modify tests or
validation files. There is no network. Aim to finish within about
{max(1, int(self.config.get("max_seconds", 1800)) // 60)} minutes.
"""
        cli = f"python /opt/selforg/selforg_agent_cli.py --root /runstate --agent {agent}"
        lease_seconds = max(1800, int(self.config.get("max_seconds", 1800)))
        examples = f"""COORDINATION CLI (run it with bash):
  {cli} preflight --mode {mode} --lease-seconds {lease_seconds}
  {cli} list
  {cli} get --task <TASK_ID>
  {cli} claim --task <TASK_ID> --lease-seconds 1800
  {cli} create --key <unique> --title <title> --description <what/why> --acceptance <how to verify> --kind execute
  {cli} spawn --key <unique> --reason <why> --brief <exact work order> [--task <TASK_ID>]
  {cli} submit --task <TASK_ID> --lease <LEASE> --summary <one line> --content "<result summary>"
  {cli} send --to <agent> --text "<message>"
  {cli} messages
  {cli} goal-submit --summary "<one line>" --content "<final summary>"
The CLI prints JSON. Use `list` before claiming. One claimed task per agent at a time."""
        return f"""You are an autonomous coding agent in a selforg run. Work in /workspace (shared workspace).

MODE: {mode}
You have no preassigned role. Decide what the work needs and act accordingly.
If you need organization guidance, read the mode skill (and other skills) yourself:
  /opt/selforg/selforg/skills/organization/{mode}/SKILL.md
  /opt/selforg/selforg/skills/
Do not wait for a coordinator or a role assignment. You may work alone, create tasks, spawn
bounded peers, or coordinate, depending on what the goal and the Store gates require.

PREFLIGHT (required before editing):
1. Run `{cli} preflight --mode {mode} --lease-seconds {lease_seconds}`. It returns the mode skill and claims a ready task.
2. Read the returned `skill` text before acting. If no task is returned, run `list`, create
   or choose a ready task, and claim it.
3. Do not edit or write files until you have a claimed task.
4. Before exiting, submit every claimed task. If you leave one claimed, the harness will
   auto-submit the final workspace on your behalf; an unsubmitted task is not a valid finish.

GOAL:
{goal_text}

ACCEPTANCE:
{goal['acceptance']}

CURRENT TASKS:
{json.dumps(tasks_view, ensure_ascii=False)[:6000]}

CURRENT AGENTS:
{json.dumps(agents, ensure_ascii=False)[:3000]}

{examples}

Use your native tools (read, bash, edit, write) for the actual coding. Do not emit JSON actions;
do not ask questions. Do not modify tests or validation files. There is no network.
The workspace is shared; coordinate through the CLI and avoid overwriting peers' work.
The Store gates are authoritative: if a mode requires contributors or an assignment, the CLI
will say so; read the mode skill and adapt. Spawned agents start automatically.
"""

    async def run_native_runtime(self):
        """Run native pi agents; one initial agent, dynamic spawn, Store gates unchanged."""
        self.store.set_status("running")
        first = next(iter(self.backends))
        snap = self.store.snapshot()
        if not snap["tasks"] and self.config.get("organization") != "single":
            goal = snap["goal"]
            try:
                self.store.activate_skill(first, "execute")
                self.store.create_task(first, key="goal-task", title="Complete the goal",
                                       description=goal["description"].split("\n\nWorkspace tools:", 1)[0],
                                       acceptance=goal["acceptance"], kind="execute")
            except Conflict as exc:
                self.store.log("harness", "native_task_seed_failed", {"error": str(exc)[:1000]})
        harness_root = str(Path(__file__).resolve().parent.parent)
        command = self.config.get("native_command") or []
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise Conflict("native_runtime requires native_command")
        backend = self.config.get("backend") or {}
        deadline = time.monotonic() + float(self.config.get("max_seconds", 1800))
        processes = {}
        sessions = {}
        outputs = {}

        def start_agent(agent):
            if agent in processes:
                return
            self.store.register(agent)
            prompt = self.native_runtime_prompt(agent)
            prompt_file = self.store.root / f"native-prompt-{agent}.txt"
            prompt_file.write_text(prompt, encoding="utf-8")
            session = self.store.root / "work" / "shared" / f"pi-session-{agent}"
            session.mkdir(parents=True, exist_ok=True)
            argv = [*command,
                    "--workspace", str(self.store.root / "work" / "shared"),
                    "--prompt-file", str(prompt_file),
                    "--session-dir", str(session),
                    "--model", str(backend.get("model") or ""),
                    "--thinking", str(self.config.get("native_thinking", "off")),
                    "--timeout", str(max(1, int(deadline - time.monotonic()))),
                    "--root", str(self.store.root),
                    "--harness", harness_root,
                    "--agent", agent]
            if self.config.get("native_pi_config"):
                argv += ["--pi-config", str(self.config["native_pi_config"])]
            if self.config.get("native_env"):
                argv += ["--env", str(self.config["native_env"])]
            if self.config.get("native_pythonpath"):
                argv += ["--pythonpath", str(self.config["native_pythonpath"])]
            out = (self.store.root / f"native-{agent}.stdout.txt").open("wb")
            err = (self.store.root / f"native-{agent}.stderr.txt").open("wb")
            outputs[agent] = (out, err)
            self.store.log(agent, "native_start", {"workspace": str(self.store.root / "work" / "shared")})
            processes[agent] = subprocess.Popen(argv, cwd=self.store.root / "work" / "shared",
                                                stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                                start_new_session=True)
            sessions[agent] = session

        start_agent(first)
        timed_out = False
        while time.monotonic() < deadline:
            snap = self.store.snapshot()
            if snap["goal"]["status"] == "done":
                break
            for member in snap["agents"]:
                agent = member["id"]
                if agent not in processes:
                    start_agent(agent)
            if all(proc.poll() is not None for proc in processes.values()):
                break
            await asyncio.sleep(min(3, max(0.1, deadline - time.monotonic())))
        else:
            timed_out = True
        for proc in processes.values():
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
        for out, err in outputs.values():
            try: out.close()
            except OSError: pass
            try: err.close()
            except OSError: pass
        for agent, session in sessions.items():
            tokens = {"input_tokens": 0, "output_tokens": 0}
            for path in session.glob("*.jsonl"):
                for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if event.get("type") != "message":
                        continue
                    message = event.get("message") or {}
                    if message.get("role") != "assistant":
                        continue
                    usage = message.get("usage") or {}
                    tokens["input_tokens"] += int(usage.get("input") or 0)
                    tokens["output_tokens"] += int(usage.get("output") or 0)
            if any(tokens.values()):
                self.store.record_usage(agent, tokens)
        # Enforce submission at the execution layer: a claimed task that the agent
        # leaves behind is submitted by the harness before goal delivery.
        snap = self.store.snapshot()
        for task in snap["tasks"]:
            if task["status"] != "claimed" or not task["owner"]:
                continue
            try:
                candidate = self.store.submit(
                    task["owner"], task["id"], task["lease"],
                    "Native agent exited; the final workspace is the deliverable. "
                    f"Task: {task['title']}",
                    "auto-submitted by harness at agent exit",
                    ["native session final workspace"])
                self.store.log("harness", "auto_submit", {"task_id": task["id"],
                                                          "owner": task["owner"],
                                                          "candidate_id": candidate.get("id")},
                               task_id=task["id"])
            except Conflict as exc:
                self.store.log("harness", "auto_submit_failed", {"task_id": task["id"],
                                                                 "error": str(exc)[:1000]})
        snap = self.store.snapshot()
        if snap["goal"]["status"] != "done":
            unfinished = [t for t in snap["tasks"] if t["status"] not in {"done", "cancelled"}]
            if not unfinished and (not timed_out or self.config.get("organization") != "single"):
                try:
                    self.store.submit_goal(first, "All native-agent tasks completed; see the workspace.",
                                           "native agents completed the task board", ["native sessions"])
                except Conflict as exc:
                    self.store.log("harness", "native_goal_submit_failed", {"error": str(exc)[:1000]})
            snap = self.store.snapshot()
        if self.config.get("organization") != "single" and snap["goal"]["status"] == "done":
            submitted = self.store.root / "submitted"
            if submitted.exists():
                shutil.rmtree(submitted)
            submitted.mkdir(parents=True)
            shutil.copytree(self.store.root / "work" / "shared",
                            submitted / "work" / "shared",
                            ignore=shutil.ignore_patterns("pi-session-*", ".native-*", "native-*"))
            (submitted / "READY").write_text("submitted workspace snapshot\n", encoding="utf-8")
            self.store.log("harness", "submitted_workspace", {"path": str(submitted)})
        if snap["goal"]["status"] == "done":
            self.reason = "completed"
        elif timed_out:
            self.reason = "time_budget_exhausted"
            self.store.set_status("paused")
        else:
            self.reason = "native_finished_incomplete"
            self.store.set_status("paused")
        for agent in processes:
            self.store.agent_state(agent, "stopped")
        self.store.log("harness", "runner_stopped", {"reason": self.reason, "recoveries": 0,
                                                    "native": True, "timed_out": timed_out})
        status = self.store.snapshot()["status"]
        return {"status": status, "reason": self.reason, "decisions": 0,
                "format_errors": 0, "recoveries": 0, "run_dir": str(self.store.root),
                "native_timed_out": timed_out}

    async def run_meta_runtime(self):
        from .meta import MetaRunner
        from .state_port import SQLiteStateBackend
        snap = self.store.snapshot()
        goal = snap["goal"]
        sub_opts = dict(self.config.get("subharness_options") or {})
        if self.config.get("subharness_executable"):
            sub_opts["executable"] = self.config["subharness_executable"]
        if self.config.get("subharness_extra_args"):
            sub_opts["extra_args"] = list(self.config["subharness_extra_args"])
        backend_profile = self.config.get("backend") or {}
        run_config = {
            "goal": goal.get("description") or "",
            "acceptance": goal.get("acceptance") or "",
            "organization": self.config.get("organization", "hybrid"),
            "subharness": self.config.get("subharness", "pi"),
            "subharness_options": sub_opts,
            "backend_options": dict(self.config.get("backend_options") or {}),
            "max_seconds": self.config.get("max_seconds", 1800),
            "max_tokens": self.config.get("max_tokens", 0),
            "max_decisions": self.config.get("max_decisions", 10000),
            "max_agents": self.config.get("max_agents", 8),
            "shared_workspace": self.config.get("shared_workspace", True),
            "workspace_dir": self.config.get("workspace_dir"),
            "model": self.config.get("model") or backend_profile.get("model") or "",
            "thinking": self.config.get("native_thinking", ""),
            "extra_instructions": self.config.get("extra_instructions") or "",
        }
        meta = MetaRunner(
            self.store.root, SQLiteStateBackend(self.store), run_config,
            subharness_factory=getattr(self, "subharness_factory", None),
        )
        result = await meta.run()
        self.reason = result.get("reason", "native_finished_incomplete")
        self.store.set_status("completed" if result.get("reason") == "completed" else "paused")
        return result

    async def run(self):
        self.prepare_roster()
        if self.config.get("native_runtime") or (
                self.config.get("native_single") and self.config.get("organization") == "single"):
            if self.config.get("native_command"):
                return await self.run_native_runtime()
            return await self.run_meta_runtime()
        parallel = self.config.get("max_parallel_backends", 0)
        self.backend_slots = asyncio.Semaphore(parallel) if parallel else None
        self.store.set_status("running")
        for agent in self.backends:
            self.start_worker(agent)
        monitor = asyncio.create_task(self.watch_liveness())
        stall_watch = asyncio.create_task(self.watch_stalled_tasks())
        deadline_task = asyncio.create_task(self.deadline_warning())
        stopping = asyncio.create_task(self.stop.wait())
        roster_update = None
        try:
            deadline = time.monotonic() + self.config.get("max_seconds", 1800)
            while not self.stop.is_set():
                self.roster_changed.clear()
                for task in self.worker_tasks.values():
                    if task.done() and not task.cancelled():
                        task.result()  # Surface an unexpected infrastructure exception.
                if not any(not t.done() for t in self.worker_tasks.values()):
                    self.reason = "backends_unavailable"
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.reason = "time_budget_exhausted"
                    break
                roster_update = asyncio.create_task(self.roster_changed.wait())
                done, _ = await asyncio.wait({roster_update, stopping}, timeout=remaining,
                                             return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    self.reason = "time_budget_exhausted"
                    break
                roster_update.cancel()
                await asyncio.gather(roster_update, return_exceptions=True)
        finally:
            self.stop.set()
            await self.notify()
            monitor.cancel()
            stall_watch.cancel()
            deadline_task.cancel()
            stopping.cancel()
            if roster_update is not None:
                roster_update.cancel()
            tasks = list(self.worker_tasks.values())
            if self.reason in {"budget_exhausted", "completed"}:
                await asyncio.gather(*tasks, return_exceptions=True)
            else:
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.gather(monitor, stopping, *([roster_update] if roster_update is not None else []),
                                 return_exceptions=True)
            for agent in self.backends:
                for task in self.store.snapshot(agent)["mine"]:
                    with suppress(Conflict):
                        self.store.release(agent, task["id"], task["lease"], "Runner stopped; resume from durable state")
                self.store.agent_state(agent, "stopped")
            self.store.set_status("paused")
            self.store.log("harness", "runner_stopped", {"reason": self.reason, "recoveries": self.recoveries})
            snapshot = self.store.export()
        return {"status": snapshot["status"], "reason": self.reason, "decisions": snapshot["decisions"],
                "format_errors": self.store.count_events("format_error"),
                "recoveries": self.recoveries, "run_dir": str(self.store.root)}
