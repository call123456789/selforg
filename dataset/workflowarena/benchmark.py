#!/usr/bin/env python3
"""Run WorkflowArena OPS/FIN/LAW tasks through the self-organizing harness.

Each task gets its own run directory. The materialized solver workspace is seeded
into the run's work area (shared, so every agent sees the same /workspace), the
harness runs with its normal organization mode, and the untouched released
verifier scores the final workspace.

    python3 -m dataset.workflowarena.benchmark --run-dir runs/wa-ops --limit 3 --prepare-only
    python3 -m dataset.workflowarena.benchmark --run-dir runs/wa-ops --limit 3
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

from dataset.workflowarena import catalog, grade, materialize
from selforg.cli import initialize, load_config, run_team
from selforg.store import Store

ROOT = catalog.ROOT
DEFAULT_CONFIG = catalog.PACKAGE / "benchmark.toml"

GOAL = (
    "Read input/TASK.md and complete the task it describes. "
    "For run_command and run_python, the task workspace is the current working directory: "
    "use relative shell paths such as state.db, policies/ and submission/ there. "
    "For harness file tools, input/TASK.md is the public task text and work/ names the same "
    "current shared workspace; use work/submission/... or work/state.db for those tools. "
    "Deliverables and required state must end up in the actual task workspace. "
    "Follow the configured organization mode and the acceptance conditions in input/TASK.md. "
    "Do not look for hidden graders, reference answers or files outside this run."
)
ACCEPTANCE = (
    "The task workspace contains every deliverable named in input/TASK.md under submission/, "
    "with the exact file names and column/key structure required, and contains the requested state "
    "such as state.db. Harness file-tool paths use work/ as the prefix for this same workspace."
)


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def suite_manifest(cases: list[dict], *, organization: str, limits: dict) -> dict:
    return {"dataset": "workflowarena", "mode": "individual", "organization": organization,
            "count": len(cases), "limits": limits, "cases": cases}


def prepare_case(root: Path, index: int, task_id: str, config: Path, *, force: bool) -> dict:
    relative = f"cases/{index:05d}"
    case_dir = root / relative
    if case_dir.exists() and any(case_dir.iterdir()) and not force:
        raise ValueError(f"{case_dir} already exists; resume the suite or use a new run directory")
    environment = materialize.materialize(task_id, case_dir, force=force)
    case = catalog.load_case(task_id)
    instruction = (catalog.task_dir(task_id) / "solver" / "instruction.md").read_text(encoding="utf-8")
    input_dir = case_dir / "input"
    input_dir.mkdir(exist_ok=True)
    (input_dir / "TASK.md").write_text(instruction, encoding="utf-8")
    goal = GOAL + f" The only requested task_id is {task_id}."
    initialize(SimpleNamespace(run_dir=str(case_dir / "run"), config=str(config), input=str(input_dir),
                               goal_file=None, goal=goal, acceptance=ACCEPTANCE))
    shared = load_config(config).get("shared_workspace", False)
    target = case_dir / "run" / "work" / ("shared" if shared else "agent-1")
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(environment["workspace"], target, dirs_exist_ok=True, symlinks=True)
    digest = hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
    return {"task_id": task_id, "domain": case["domain"], "form": case["form"],
            "run": f"{relative}/run", "case": relative, "case_sha256": digest,
            "workspace": str(target.relative_to(case_dir / "run")), "bytes": case["bytes"]}


def case_env(case_dir: Path) -> dict:
    environment = json.loads((case_dir / "environment.json").read_text(encoding="utf-8"))
    return environment


def run_case(root: Path, entry: dict, config: Path) -> dict:
    case_dir = root / entry["case"]
    environment = case_env(case_dir)
    previous = {key: os.environ.get(key) for key in list(environment["env"]) + ["PATH"]}
    try:
        for key, value in environment["env"].items():
            os.environ[key] = value
        os.environ["PATH"] = environment["path"] + os.pathsep + previous["PATH"] if previous["PATH"] else environment["path"]
        run_dir = root / entry["run"]
        store = Store(run_dir)
        if store.snapshot()["status"] == "completed":
            result = {"status": "completed"}
        else:
            result = run_team(SimpleNamespace(run_dir=str(run_dir), config=None))
        return {"status": result["status"], "run": str(run_dir), "workspace": str(run_dir / entry["workspace"]),
                "environment": environment}
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def aggregate(results: list[dict]) -> dict:
    domains: dict[str, list[dict]] = {}
    for item in results:
        domains.setdefault(item["domain"], []).append(item)
    summary = {}
    for domain, items in sorted(domains.items()):
        graded = [item for item in items if item.get("status") == "graded"]
        summary[domain] = {
            "tasks": len(items),
            "graded": len(graded),
            "resolved": sum(1 for item in graded if item.get("full_success")),
            "resolved_rate": round(100 * sum(1 for item in graded if item.get("full_success")) / len(graded), 2) if graded else None,
            "mean_score": round(sum(item.get("score", 0.0) for item in graded) / len(graded), 2) if graded else None,
        }
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WorkflowArena host adapter (OPS/FIN/LAW)")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--tasks", default="", help="Comma-separated task ids")
    parser.add_argument("--domains", default=",".join(catalog.DOMAINS))
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--force", action="store_true", help="Rebuild existing case directories")
    args = parser.parse_args(argv)

    root = args.run_dir.resolve()
    if root.is_relative_to(catalog.PACKAGE):
        print("Keep suite runs outside dataset/workflowarena/", file=sys.stderr)
        return 2
    config = load_config(args.config)
    available = catalog.catalog()
    domains = {item.strip().upper() for item in args.domains.split(",") if item.strip()}
    selected = [item for item in sorted(available.values(), key=lambda case: case["task_id"])
                if item["domain"] in domains]
    if args.tasks:
        wanted = {item.strip() for item in args.tasks.split(",") if item.strip()}
        missing = wanted - set(available)
        if missing:
            print(f"Unknown tasks: {sorted(missing)}", file=sys.stderr)
            return 2
        selected = [item for item in selected if item["task_id"] in wanted]
    if args.limit is not None:
        selected = selected[:args.limit]
    if not selected:
        print("No tasks selected", file=sys.stderr)
        return 2

    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        root.mkdir(parents=True, exist_ok=True)
        entries = [prepare_case(root, index, case["task_id"], args.config, force=args.force)
                   for index, case in enumerate(selected)]
        write_json(manifest_path, suite_manifest(entries, organization=config["organization"], limits={
            "tasks": [case["task_id"] for case in selected], "count": len(selected)}))
        print(json.dumps({"status": "prepared", "cases": len(entries), "run_dir": str(root)}, ensure_ascii=False))
    else:
        entries = json.loads(manifest_path.read_text(encoding="utf-8"))["cases"]
        print(json.dumps({"status": "resuming", "cases": len(entries), "run_dir": str(root)}, ensure_ascii=False))
    if args.prepare_only:
        return 0

    results = []
    for entry in entries:
        outcome = run_case(root, entry, args.config)
        record = {"task_id": entry["task_id"], "domain": entry["domain"], "form": entry["form"],
                  "harness_status": outcome["status"]}
        if outcome["status"] == "completed":
            scored = grade.grade(entry["task_id"], Path(outcome["workspace"]))
            record.update(status=scored["status"], reward=scored.get("reward"),
                          score=scored.get("score"), full_success=scored.get("full_success"),
                          error=scored.get("error"))
        else:
            record.update(status="paused", error="harness did not complete")
        results.append(record)
        write_json(root / "partial_results.json", results)
    write_json(root / "results.json", results)
    metrics = aggregate(results)
    write_json(root / "metrics.json", {"organization": config["organization"], "domains": metrics})
    print(json.dumps({"status": "completed", "metrics": metrics}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Paused; resume with the same --run-dir.", file=sys.stderr)
        raise SystemExit(130)
