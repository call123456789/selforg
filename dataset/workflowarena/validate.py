#!/usr/bin/env python3
"""Structural pre-checks for a WorkflowArena submission (not the official score).

The released verifier remains the only source of truth. These checks exist so a
run can fail fast on a missing or empty deliverable instead of spending a full
budget and then discovering it.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from dataset.workflowarena import catalog


def check(task_id: str, workspace: Path) -> list[str]:
    case = catalog.load_case(task_id)
    problems = []
    for item in case["submission_files"]:
        name = item["name"]
        candidates = [workspace / item["path"], workspace / "submission" / name,
                      workspace / "output" / name, workspace / name]
        path = next((candidate for candidate in candidates if candidate.is_file()), None)
        if path is None:
            problems.append(f"missing deliverable {name}")
            continue
        if path.stat().st_size == 0:
            problems.append(f"empty deliverable {name}")
            continue
        suffix = path.suffix.lower()
        try:
            if suffix == ".csv":
                with path.open(newline="", encoding="utf-8-sig") as handle:
                    rows = list(csv.reader(handle))
                if not rows or not any(cell.strip() for cell in rows[0]):
                    problems.append(f"{name}: empty header")
                elif len(rows) < 2:
                    problems.append(f"{name}: header only, no rows")
            elif suffix in {".json", ".jsonl"}:
                text = path.read_text(encoding="utf-8")
                if suffix == ".json":
                    json.loads(text)
                else:
                    for number, line in enumerate(text.splitlines(), 1):
                        if line.strip():
                            json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError, csv.Error) as exc:
            problems.append(f"{name}: unreadable ({exc})")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a WorkflowArena submission layout")
    parser.add_argument("--task", required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        problems = check(args.task, args.workspace.resolve())
    except ValueError as exc:
        print(f"validate: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"task_id": args.task, "problems": problems}, ensure_ascii=False, indent=2))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
