#!/usr/bin/env python3
"""Fetch the WorkflowArena OPS/FIN/LAW task packages used by the host adapter.

Two sources are supported:

  --source DIR   an existing WorkflowArena checkout (sparse checkout is fine)
  --clone        sparse-clone the needed paths into <data-dir>/../_source

Only solver packages (benchmark/tasks) and evaluator packages (evaluation/tasks)
are copied. The evaluator stays out of the agent-visible workspace; grade.py
stages it into a private temporary directory at scoring time.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from dataset.workflowarena.catalog import DOMAINS, EXPECTED, data_dir

REPO = "https://github.com/Einsia/WorkflowArena.git"
SKIP_PARTS = {".git"}
DELIVERABLE_RE = re.compile(r"`([A-Za-z0-9_./\-]+\.(?:csv|json|jsonl|txt|md|xlsx))`")


def load_manifest(source: Path) -> list[dict]:
    path = source / "benchmark" / "manifest.jsonl"
    if not path.is_file():
        raise SystemExit(f"Missing {path}; point --source at a WorkflowArena checkout")
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"Invalid manifest line {number}: {exc}") from exc
    return rows


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_tree(source: Path, target: Path) -> None:
    if not source.is_dir():
        raise SystemExit(f"Missing package directory: {source}")
    for item in source.rglob("*"):
        relative = item.relative_to(source)
        if any(part in SKIP_PARTS for part in relative.parts):
            continue
        destination = target / relative
        if item.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, destination)


def deliverables(instruction: str) -> list[dict]:
    """Declared deliverable files, taken from the Deliverables section when present."""
    lines = instruction.splitlines()
    start = next((i for i, line in enumerate(lines) if line.lower().startswith("## deliverable")), None)
    if start is None:
        section = instruction
    else:
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        section = "\n".join(lines[start:end])
    found: list[dict] = []
    ignored = {"contract.json", "prompt.md", "submission.template.json", "judgment.template.json",
               "defendants.json", "deal_points_template.csv", "chart_of_accounts.csv"}
    for token in DELIVERABLE_RE.findall(section):
        path = token.removeprefix("/workspace/").removeprefix("./")
        name = path.rsplit("/", 1)[-1]
        if path.startswith(("inputs/", "templates/")) or name in ignored:
            continue
        if any(item["name"] == name for item in found):
            continue
        found.append({"path": path, "name": name})
    return found[:16]


def build_case(source: Path, row: dict) -> dict:
    task_id, domain = row["task_id"], row["domain"]
    solver_src, eval_src = source / row["path"], source / row["evaluation_path"]
    metadata = json.loads((solver_src / "metadata.json").read_text(encoding="utf-8"))
    instruction = (solver_src / "instruction.md").read_text(encoding="utf-8")
    files = {}
    for kind, root in (("solver", solver_src), ("evaluator", eval_src)):
        for item in sorted(root.rglob("*")):
            if item.is_file() and not any(part in SKIP_PARTS for part in item.relative_to(root).parts):
                relative = (Path(kind) / item.relative_to(root)).as_posix()
                files[relative] = {"size": item.stat().st_size, "sha256": sha256(item)}
    submission = deliverables(instruction)
    if not submission:
        raise SystemExit(f"{task_id}: no deliverable path found in instruction.md")
    return {
        "schema": 1,
        "task_id": task_id,
        "domain": domain,
        "title": row["title"],
        "form": metadata["task_form"],
        "budget_seconds": metadata.get("budget_seconds", 14400),
        "workdir": "/workspace",
        "submission_files": submission,
        "instruction_tokens": len(instruction.split()),
        "files": files,
        "bytes": sum(entry["size"] for entry in files.values()),
    }


def verify(case: dict, target: Path) -> list[str]:
    problems = []
    for relative, entry in case["files"].items():
        path = target / relative
        if not path.is_file():
            problems.append(f"missing {relative}")
        elif path.stat().st_size != entry["size"] or sha256(path) != entry["sha256"]:
            problems.append(f"changed {relative}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch WorkflowArena task packages")
    parser.add_argument("--source", type=Path, help="Existing WorkflowArena checkout")
    parser.add_argument("--clone", action="store_true", help="Sparse-clone the needed paths first")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--domains", default=",".join(DOMAINS))
    parser.add_argument("--tasks", default="", help="Comma-separated task ids (overrides --domains)")
    parser.add_argument("--check", action="store_true", help="Verify existing packages and exit")
    parser.add_argument("--force", action="store_true", help="Re-copy packages that already exist")
    args = parser.parse_args(argv)

    target_root = (args.data_dir or data_dir()).resolve()
    source = args.source.resolve() if args.source else None
    if args.clone or source is None:
        source = target_root.parent / "_source"
        if not (source / "benchmark" / "manifest.jsonl").is_file():
            clone(source)
        elif args.clone:
            print(f"Reusing existing checkout at {source}", file=sys.stderr)

    domains = [item.strip().upper() for item in args.domains.split(",") if item.strip()]
    unknown = set(domains) - set(DOMAINS)
    if unknown:
        parser.error(f"unsupported domains: {sorted(unknown)}")
    wanted = {item.strip() for item in args.tasks.split(",") if item.strip()}

    rows = [row for row in load_manifest(source) if row["domain"] in domains]
    if wanted:
        known = {row["task_id"] for row in rows}
        missing = wanted - known
        if missing:
            parser.error(f"unknown tasks for this selection: {sorted(missing)}")
        rows = [row for row in rows if row["task_id"] in wanted]
    if not rows:
        parser.error("selection is empty")

    if args.check:
        failures = 0
        for row in rows:
            case_path = target_root / row["task_id"] / "case.json"
            if not case_path.is_file():
                print(f"{row['task_id']}: missing package", file=sys.stderr)
                failures += 1
                continue
            case = json.loads(case_path.read_text(encoding="utf-8"))
            problems = verify(case, target_root / row["task_id"])
            print(f"{row['task_id']}: {'ok' if not problems else '; '.join(problems[:3])}")
            failures += bool(problems)
        return 1 if failures else 0

    counts = {domain: 0 for domain in domains}
    total = 0
    for row in rows:
        task_id = row["task_id"]
        target = target_root / task_id
        if target.exists() and not args.force:
            case = json.loads((target / "case.json").read_text(encoding="utf-8"))
            problems = verify(case, target)
            if not problems:
                counts[row["domain"]] += 1
                print(f"{task_id}: present ({case['bytes'] / 1e6:.1f} MB)")
                continue
            raise SystemExit(f"{task_id}: existing package is damaged ({problems[:3]}); use --force")
        if target.exists():
            shutil.rmtree(target)
        case = build_case(source, row)
        for kind in ("solver", "evaluator"):
            copy_tree(source / (row["path"] if kind == "solver" else row["evaluation_path"]), target / kind)
        (target / "case.json").write_text(json.dumps(case, indent=2) + "\n", encoding="utf-8")
        counts[row["domain"]] += 1
        total += case["bytes"]
        print(f"{task_id}: fetched {case['bytes'] / 1e6:.1f} MB")

    expected = {domain: EXPECTED[domain] for domain in domains}
    if not wanted and counts != expected:
        raise SystemExit(f"selection incomplete: got {counts}, expected {expected}")
    print(json.dumps({"tasks": len(rows), "bytes": total, "counts": counts}, ensure_ascii=False))
    return 0


def clone(target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    patterns = []
    for domain in DOMAINS:
        patterns += [f"/benchmark/tasks/WFA-{domain}-*", f"/evaluation/tasks/WFA-{domain}-*"]
    patterns += ["/benchmark/manifest.jsonl", "/NOTICE.md"]
    steps = [
        ["git", "clone", "--filter=blob:none", "--no-checkout", "--depth", "1", REPO, str(target)],
        ["git", "-C", str(target), "sparse-checkout", "init", "--no-cone"],
        ["git", "-C", str(target), "sparse-checkout", "set", *patterns],
        ["git", "-C", str(target), "checkout"],
    ]
    for command in steps:
        print("+", " ".join(command), file=sys.stderr)
        result = subprocess.run(command)
        if result.returncode:
            raise SystemExit(f"command failed with {result.returncode}: {' '.join(command)}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Interrupted; re-run the same command to resume.", file=sys.stderr)
        raise SystemExit(130)
