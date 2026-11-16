#!/usr/bin/env python3
"""Evaluate one HumanEval completion per task in an isolated Docker container."""
from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import uuid


DEFAULT_GOLD = Path(__file__).resolve().parent / "source" / "HumanEval.jsonl.gz"
DEFAULT_IMAGE = "python:3.11-slim"
TIMEOUT_SECONDS = 10


def load_jsonl(path: Path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"Invalid JSONL at line {line_number}") from exc


def load_predictions(path: Path) -> dict[str, str]:
    results = {}
    for row in load_jsonl(path):
        if not isinstance(row, dict) or not isinstance(row.get("task_id"), str) or not isinstance(row.get("completion"), str):
            raise ValueError("Each prediction line must have task_id and completion strings")
        if row["task_id"] in results:
            raise ValueError(f"Duplicate prediction for task_id {row['task_id']}")
        results[row["task_id"]] = row["completion"]
    return results


def image_available(docker: str, image: str) -> bool:
    try:
        result = subprocess.run([docker, "image", "inspect", image], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=15, check=False)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def run_case(docker: str, image: str, row: dict, completion: str) -> bool:
    entry_point = row.get("entry_point")
    if not isinstance(entry_point, str) or not entry_point.isidentifier():
        raise ValueError("Invalid HumanEval entry_point in source")
    source = "\n".join((row["prompt"], completion, row["test"], f"check({entry_point})", ""))
    container_name = f"selforg-he-{uuid.uuid4().hex}"
    command = [docker, "run", "--name", container_name, "--network", "none", "--read-only",
               "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m", "--memory", "256m",
               "--cpus", "1", "--pids-limit", "64", "--user", "65534:65534",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               image, "python", "-I", "-"]
    try:
        result = subprocess.run(command, input=source.encode("utf-8"), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=TIMEOUT_SECONDS, check=False)
    except subprocess.TimeoutExpired:
        return False
    finally:
        # The CLI may time out before the engine stops the container. Remove it explicitly.
        try:
            subprocess.run([docker, "rm", "--force", container_name], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return result.returncode == 0


def evaluate(gold_path: Path, predictions_path: Path, *, docker="docker", image=DEFAULT_IMAGE,
             max_cases: int | None = None) -> dict:
    if not shutil.which(docker):
        raise ValueError("Docker CLI is required; generated code will not be executed on the host")
    if not image_available(docker, image):
        raise ValueError(f"Docker image {image!r} is not present locally; pull a trusted image before evaluation")
    predictions = load_predictions(predictions_path)
    count = passed = missing = 0
    for row in load_jsonl(gold_path):
        task_id = row.get("task_id")
        if not isinstance(task_id, str) or not isinstance(row.get("prompt"), str) or not isinstance(row.get("test"), str):
            raise ValueError("Invalid HumanEval source row")
        if max_cases is not None and count >= max_cases:
            break
        count += 1
        completion = predictions.get(task_id)
        if completion is None:
            missing += 1
            continue
        passed += int(run_case(docker, image, row, completion))
    if count == 0:
        raise ValueError("No HumanEval cases selected")
    return {"count": count, "passed": passed, "missing_predictions": missing,
            "pass@1": passed / count, "sandbox": "docker: network=none, read_only, 256MiB, 1 CPU, 10s/task"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", type=Path, help="JSONL: one {task_id, completion} object per task")
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--image", default=DEFAULT_IMAGE, help="Already-present trusted Docker image")
    parser.add_argument("--docker", default="docker")
    parser.add_argument("--max-cases", type=int, help="Score only the first N tasks")
    args = parser.parse_args(argv)
    if args.max_cases is not None and args.max_cases < 1:
        parser.error("--max-cases must be at least 1")
    try:
        print(json.dumps(evaluate(args.gold, args.predictions, docker=args.docker,
                                  image=args.image, max_cases=args.max_cases), indent=2))
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.exit(1, f"evaluate: {exc}\n")


if __name__ == "__main__":
    main()
