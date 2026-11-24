#!/usr/bin/env python3
"""Run a released WorkflowArena verifier on the host and return its reward.

The released scripts hardcode /tests, /logs/verifier and /workspace. Here they
are staged into a private directory and those absolute prefixes are rewritten to
local paths. Nothing else about the verifier is changed: the same test.sh,
grade_entry.py / verify.py and normalize_score.py produce the same reward.json.

Deviation from the paper harness: no container isolation. The evaluator lives
outside the agent workspace and is never handed to the model.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from dataset.workflowarena import catalog

TEXT_SUFFIXES = {".py", ".sh", ".bash", ".cfg", ".txt"}


def rewrite(path: Path, tests: Path, logs: Path, workspace: Path, python: str) -> None:
    text = path.read_text(encoding="utf-8")
    text = text.replace("/logs/verifier", str(logs))
    text = text.replace("/tests", str(tests))
    text = text.replace("/workspace", str(workspace))
    text = re.sub(r"(?<![\w/.\"])python3(?![\w.\"])", f'"{python}"', text)
    path.write_text(text, encoding="utf-8")


def grade(task_id: str, workspace: Path, *, env: dict[str, str] | None = None,
          keep: Path | None = None) -> dict:
    package = catalog.task_dir(task_id)
    evaluator = package / "evaluator"
    if not evaluator.is_dir():
        raise ValueError(f"{task_id}: missing evaluator package")
    workspace = workspace.resolve()
    if not workspace.is_dir():
        raise ValueError(f"{task_id}: workspace {workspace} does not exist")
    stage_root = Path(keep) if keep else Path(tempfile.mkdtemp(prefix="wa-grade-"))
    tests, logs = stage_root / "tests", stage_root / "verifier"
    if stage_root.exists() and keep:
        shutil.rmtree(stage_root)
    tests.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    shutil.copytree(evaluator, tests, dirs_exist_ok=True)
    for path in sorted(tests.rglob("*")):
        if path.is_file() and path.suffix in TEXT_SUFFIXES:
            rewrite(path, tests, logs, workspace, sys.executable)
    entry = tests / "test.sh"
    if not entry.is_file():
        raise ValueError(f"{task_id}: evaluator has no test.sh")
    run_env = dict(os.environ)
    run_env.update(env or {})
    result = subprocess.run(["bash", str(entry)], cwd=tests, env=run_env,
                            capture_output=True, text=True, timeout=3600)
    reward_file = logs / "reward.json"
    payload = {"task_id": task_id, "returncode": result.returncode,
               "stdout": result.stdout[-4000:], "stderr": result.stderr[-4000:]}
    if not keep:
        payload["staging"] = str(stage_root)
    if not reward_file.is_file():
        payload.update(status="grading_error",
                       error=(result.stderr or result.stdout or "no reward.json")[-1500:])
        if not keep:
            shutil.rmtree(stage_root, ignore_errors=True)
        return payload
    record = json.loads(reward_file.read_text(encoding="utf-8"))
    payload.update(status="graded",
                   reward=float(record["reward"]),
                   score=float(record.get("score", 100 * float(record["reward"]))),
                   full_success=bool(record.get("full_success", record["reward"] >= 1)),
                   details={k: v for k, v in record.items() if isinstance(v, (int, float, bool))})
    if keep:
        payload["staging"] = str(stage_root)
    else:
        shutil.rmtree(stage_root, ignore_errors=True)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Grade a WorkflowArena case on the host")
    parser.add_argument("--task", required=True)
    parser.add_argument("--workspace", type=Path, required=True, help="Materialized /workspace directory")
    parser.add_argument("--keep-staging", type=Path, default=None, help="Keep rewritten evaluator files here")
    args = parser.parse_args(argv)
    try:
        payload = grade(args.task, args.workspace, keep=args.keep_staging)
    except (ValueError, OSError) as exc:
        print(f"grade: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["status"] == "graded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
