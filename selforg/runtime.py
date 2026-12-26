"""Run entry point wrapping MetaRunner (pluggable SubHarness meta-harness)."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
from pathlib import Path

from .meta import MetaRunner
from .state_port import SQLiteStateBackend
from .store import Conflict


@contextmanager
def runner_lock(root):
    """One scheduler per run directory; sub-agents inside it are concurrent."""
    with (Path(root) / "runner.lock").open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Conflict("Another runner already owns this run") from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class Runner:
    """Thin compatibility facade delegating execution to MetaRunner."""

    def __init__(self, store, config, backends=None, backend_factory=None):
        self.store = store
        self.config = dict(config or {})
        self.subharness_factory = None
        self.reason = "not_started"

    async def run(self):
        snap = self.store.snapshot()
        goal = snap["goal"]
        sub_opts = dict(self.config.get("subharness_options") or {})
        if self.config.get("subharness_executable"):
            sub_opts["executable"] = self.config["subharness_executable"]
        if self.config.get("subharness_extra_args"):
            sub_opts["extra_args"] = list(self.config["subharness_extra_args"])
        backend_profile = self.config.get("backend") or {}
        run_config = {
            "goal": goal.get("description") or self.config.get("goal") or "",
            "acceptance": goal.get("acceptance") or self.config.get("acceptance") or "",
            "organization": self.config.get("organization", "hybrid"),
            "subharness": self.config.get("subharness", "pi"),
            "subharness_options": sub_opts,
            "backend_options": dict(self.config.get("backend_options") or {}),
            "max_seconds": self.config.get("max_seconds", 1800),
            "max_tokens": self.config.get("max_tokens", 0),
            "max_decisions": self.config.get("max_decisions", 10000),
            "subharness_retries": self.config.get("subharness_retries", 1),
            "subharness_retry_delay": self.config.get("subharness_retry_delay", 2.0),
            "max_agents": self.config.get("max_agents", 8),
            "workers": self.config.get("workers", 1),
            "shared_workspace": self.config.get("shared_workspace", True),
            "workspace_dir": self.config.get("workspace_dir"),
            "model": self.config.get("model") or backend_profile.get("model") or "",
            "thinking": self.config.get("thinking") or self.config.get("native_thinking", ""),
            "extra_instructions": self.config.get("extra_instructions") or "",
        }
        meta = MetaRunner(
            self.store.root, SQLiteStateBackend(self.store), run_config,
            subharness_factory=self.subharness_factory,
        )
        result = await meta.run()
        self.reason = result.get("reason", "native_finished_incomplete")
        return result
