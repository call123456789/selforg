#!/usr/bin/env python3
"""Runs inside a Harbor task container; drives selforg Runner and exports artifacts."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import sys

SRC_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC_DIR))

from selforg.runtime import Runner  # noqa: E402
from selforg.store import Store  # noqa: E402


class _UnusedBackend:
    async def decide(self, prompt, workspace):
        raise RuntimeError("legacy decide() is not used in meta-harness runtime")


def main() -> None:
    spec_path = Path(sys.argv[1])
    spec = {
        "acceptance": "Satisfy the task instruction.",
        "thinking": "off", "workspace_dir": "/app", "logs_root": "/logs",
        "max_seconds": 1800, "max_agents": 4, "max_tokens": 0, "max_decisions": 10000,
        "subharness_executable": "", "model": "", "extra_instructions": "",
        **json.loads(spec_path.read_text(encoding="utf-8")),
    }
    run_dir = Path(spec.get("run_dir") or "/tmp/selforg-meta-run")
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    org = spec["organization"]
    max_agents = 1 if org == "single" else int(spec["max_agents"])
    store = Store(run_dir)
    store.initialize(spec["goal"], spec["acceptance"], max_agents=max_agents, organization=org)
    sub_opts = dict(spec.get("subharness_options") or {})
    if spec.get("subharness_executable"):
        sub_opts["executable"] = spec["subharness_executable"]
    run_config = {
        "organization": org,
        "native_runtime": True,
        "subharness": spec["subharness"],
        "subharness_options": sub_opts,
        "backend_options": dict(spec.get("backend_options") or {}),
        "max_seconds": float(spec["max_seconds"]),
        "max_tokens": int(spec["max_tokens"]),
        "max_decisions": int(spec["max_decisions"]),
        "subharness_retries": int(spec.get("subharness_retries", 1)),
        "subharness_retry_delay": float(spec.get("subharness_retry_delay", 2.0)),
        "max_agents": max_agents,
        "shared_workspace": True,
        "workspace_dir": spec["workspace_dir"],
        "model": spec["model"],
        "native_thinking": spec["thinking"],
        "extra_instructions": spec["extra_instructions"],
        "backend": {"type": "codex"},
    }
    summary: dict
    try:
        runner = Runner(store, run_config, {"agent-1": _UnusedBackend()})
        summary = asyncio.run(runner.run())
    except Exception as exc:
        summary = {"status": "error", "reason": "meta_exception", "error": f"{type(exc).__name__}: {exc}",
                   "usage": {"input_tokens": 0, "output_tokens": 0}, "agents_started": 0}
    summary["organization"] = org
    summary["subharness"] = spec["subharness"]

    logs_root = Path(spec.get("logs_root") or "/logs")
    pub = logs_root / "artifacts"
    agent_log_dir = logs_root / "agent"
    pub.mkdir(parents=True, exist_ok=True)
    agent_log_dir.mkdir(parents=True, exist_ok=True)
    published_submitted = False
    submitted_src = run_dir / "submitted"
    if org != "single" and (submitted_src / "READY").is_file():
        shutil.copytree(submitted_src, pub / "submitted", dirs_exist_ok=True)
        published_submitted = True
    ws = Path(spec["workspace_dir"])
    if ws.is_dir():
        shutil.copytree(ws, pub / "workspace", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".selforg-subharness", ".git"))
    summary["published_submitted"] = published_submitted
    (agent_log_dir / "selforg_result.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    persist_dir = agent_log_dir / "selforg"
    persist_dir.mkdir(parents=True, exist_ok=True)
    for traj in run_dir.glob("subharness-*.jsonl"):
        try:
            shutil.copy2(traj, persist_dir / traj.name)
        except OSError:
            pass
    for fname in ("status.json", "events.jsonl"):
        if (run_dir / fname).is_file():
            try:
                shutil.copy2(run_dir / fname, persist_dir / fname)
            except OSError:
                pass
    (run_dir / "selforg_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
