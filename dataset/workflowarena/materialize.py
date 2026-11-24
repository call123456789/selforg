#!/usr/bin/env python3
"""Materialize a WorkflowArena solver environment on the host, without Docker.

Only the filesystem parts of the task Dockerfile are reproduced: COPY/ADD,
ENV, WORKDIR and a small whitelist of RUN clauses (mkdir, ln -s, printf > file,
chmod +x, cd). Package installs and anything else are skipped and reported.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from dataset.workflowarena import catalog

CONTAINER_PATHS = ("/workspace", "/work", "/usr/local/bin", "/opt", "/tests")
SKIP_PREFIXES = ("pip", "pip3", "uv ", "apt-get", "apt ", "npm ", "go install", "cargo",
                 "ulimit", "rm -rf /var/lib/apt/lists", "Rscript", "conda")
SAFE = re.compile(r"^(mkdir|ln|printf|echo|chmod|cd|true|:|test)\b")


def split_clauses(command: str) -> list[str]:
    """Split on && outside of single quotes, so printf payloads stay intact."""
    parts, buffer, quote = [], [], False
    index = 0
    while index < len(command):
        char = command[index]
        if char == "'":
            quote = not quote
        if not quote and command.startswith("&&", index):
            parts.append("".join(buffer).strip())
            buffer = []
            index += 2
            continue
        buffer.append(char)
        index += 1
    parts.append("".join(buffer).strip())
    return [part for part in parts if part]


def parse(text: str) -> list[tuple[str, str]]:
    instructions = []
    for raw in text.replace("\\\n", " ").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        head, _, rest = line.partition(" ")
        instructions.append((head.upper(), rest.strip()))
    return instructions


def writer(case_dir: Path):
    workspace = case_dir / "workspace"

    roots = {"/workspace": workspace, "/work": case_dir / "work",
             "/usr/local/bin": case_dir / "rootfs" / "usr" / "local" / "bin"}
    pattern = re.compile(
        r"(" + "|".join(re.escape(item) for item in sorted(CONTAINER_PATHS, key=len, reverse=True))
        + r")(?=/|$|[\s'\";])")

    def local(path: str) -> str:
        if path == "/workspace" or path.startswith("/workspace/"):
            return str(workspace) + path[len("/workspace"):]
        if path == "/work" or path.startswith("/work/"):
            return str(case_dir / "work") + path[len("/work"):]
        if path.startswith(str(case_dir)):
            return path
        if path.startswith("/"):
            return str(case_dir / "rootfs" / path.lstrip("/"))
        return path

    def translate(text: str) -> str:
        def replace(match):
            return str(roots.get(match.group(1), case_dir / "rootfs" / match.group(1).lstrip("/")))
        translated = pattern.sub(replace, text)
        return re.sub(r"(?<![\w/.])python3(?![\w.])", sys.executable, translated)

    return local, translate


def materialize(task_id: str, case_dir: Path, *, force: bool = False) -> dict:
    package = catalog.task_dir(task_id)
    case = catalog.load_case(task_id)
    solver = package / "solver"
    dockerfile = solver / "environment" / "Dockerfile"
    if not dockerfile.is_file():
        raise ValueError(f"{task_id}: missing environment/Dockerfile")
    workspace = case_dir / "workspace"
    if case_dir.exists() and any(case_dir.iterdir()):
        if not force:
            raise ValueError(f"{case_dir} is not empty; choose a new case directory")
        shutil.rmtree(case_dir)
    workspace.mkdir(parents=True)
    env: dict[str, str] = {}
    warnings: list[str] = []
    workdir = "/workspace"
    local, translate = writer(case_dir)
    for instruction, rest in parse(dockerfile.read_text(encoding="utf-8")):
        if instruction in {"FROM", "LABEL", "EXPOSE", "USER", "SHELL"}:
            continue
        if instruction == "WORKDIR":
            workdir = rest.split()[0]
            Path(local(workdir)).mkdir(parents=True, exist_ok=True)
            continue
        if instruction == "ENV":
            pairs = rest.split()
            if "=" in pairs[0]:
                for pair in pairs:
                    key, _, value = pair.partition("=")
                    env[key] = os.path.expandvars(value) if "$" in value else value
            elif len(pairs) >= 2:
                env[pairs[0]] = " ".join(pairs[1:])
            continue
        if instruction in {"COPY", "ADD"}:
            copy_instruction(solver / "environment", rest, local, warnings)
            continue
        if instruction == "RUN":
            run_instruction(rest, translate, local, workspace, warnings)
            continue
        warnings.append(f"unsupported instruction {instruction}")
    env = {key: translate(value) for key, value in env.items()}
    if workdir not in {"/workspace"}:
        warnings.append(f"workdir {workdir} is not /workspace; adapter assumes /workspace")
    binary_dir = case_dir / "rootfs" / "usr" / "local" / "bin"
    for script in sorted((solver / "environment" / "bin").glob("*.py")):
        wrapper = binary_dir / script.stem.removeprefix("ooo_")
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{local("/usr/local/bin/" + script.name)}" "$@"\n',
                           encoding="utf-8")
        wrapper.chmod(0o755)
    environment = {
        "task_id": task_id,
        "workdir": local("/workspace"),
        "workspace": str(workspace),
        "env": env,
        "path": str(binary_dir),
        "python": sys.executable,
        "warnings": warnings,
    }
    (case_dir / "environment.json").write_text(json.dumps(environment, indent=2) + "\n", encoding="utf-8")
    return environment


def copy_instruction(base: Path, rest: str, local, warnings: list[str]) -> None:
    sources = [part for part in rest.split() if not part.startswith("--")]
    if len(sources) < 2:
        warnings.append(f"cannot parse COPY {rest!r}")
        return
    destination = local(sources[-1])
    for raw in sources[:-1]:
        source = base / raw
        if not source.exists():
            warnings.append(f"missing COPY source {raw}")
            continue
        target = Path(destination)
        if target.is_dir() or sources[-1].endswith("/") or len(sources) > 2:
            target.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, target, dirs_exist_ok=True, symlinks=True) if source.is_dir() else shutil.copy2(source, target)
        elif source.is_dir():
            shutil.copytree(source, target, dirs_exist_ok=True, symlinks=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


def run_instruction(command: str, translate, local, workspace: Path, warnings: list[str]) -> None:
    command = re.sub(r"^set\s+-[a-z]+;\s*", "", command)
    for clause in split_clauses(command):
        head = clause.split()[0] if clause.split() else ""
        if head in {"pip", "pip3", "apt-get", "apt", "npm", "cargo"} or clause.startswith(SKIP_PREFIXES):
            warnings.append("skipped package install: " + clause[:80])
            continue
        if not SAFE.match(clause):
            warnings.append("skipped RUN clause: " + clause[:80])
            continue
        try:
            result = subprocess.run(["bash", "-c", translate(clause)], cwd=workspace,
                                    capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            warnings.append(f"RUN clause failed ({exc}): {clause[:80]}")
            continue
        if result.returncode:
            warnings.append(f"RUN clause exited {result.returncode}: {clause[:80]} :: {result.stderr.strip()[:160]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Materialize a WorkflowArena solver environment")
    parser.add_argument("--task", required=True)
    parser.add_argument("--case-dir", type=Path, required=True)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        environment = materialize(args.task, args.case_dir.resolve(), force=args.force)
    except ValueError as exc:
        print(f"materialize: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({k: v for k, v in environment.items() if k != "warnings"}, ensure_ascii=False))
    for warning in environment["warnings"]:
        print("warning:", warning, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
