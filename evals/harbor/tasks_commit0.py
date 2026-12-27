"""Generate Harbor tasks for the DeepSeek Commit0 tasks reported in docs/.

Uses the public commit-0 GitHub forks' commit0_combined skeleton branches (which
match docs: flask=477, sqlparse=460, duo=sqlparse+cachetools=675,
trio=sqlparse+cachetools+flask=1152). Strips .git from the agent environment so no
git history reference is reachable; bakes pristine tests into verifier images.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

from .commit0_grader import TASK_DENOMINATORS, TASK_PACKAGES, package_layout

BASE_IMAGE = "selforg-c0-base:latest"
PKG_SRC_SUB = {"flask": "src", "cachetools": "src", "sqlparse": "."}


def _copy_clean(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(
        ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
        "*.egg-info", ".tox", "*.pyc",
    ))


def build_task(name: str, source_dir: Path, output_dir: Path, *,
               max_seconds: int = 1800, cpus: int = 2, memory_mb: int = 3072,
               base_image: str = BASE_IMAGE) -> Path:
    if name not in TASK_PACKAGES:
        raise ValueError(f"unknown Commit0 task {name!r}; expected {list(TASK_PACKAGES)}")
    task_dir = output_dir / f"commit0-{name}"
    if task_dir.exists():
        shutil.rmtree(task_dir)
    (task_dir / "environment" / "repo").mkdir(parents=True)
    (task_dir / "tests" / "pristine").mkdir(parents=True)

    packages = package_layout(name)
    for pkg in packages:
        pname = pkg["name"]
        repo_src = source_dir / pname
        if not repo_src.is_dir():
            raise FileNotFoundError(f"skeleton repo missing: {repo_src}")
        repo_dst = task_dir / "environment" / "repo" / pname
        _copy_clean(repo_src, repo_dst)
        _copy_clean(repo_src / "tests", task_dir / "tests" / "pristine" / pname / "tests")

    lines = [f"FROM {base_image}", "RUN useradd -m -u 1000 agent", "WORKDIR /app"]
    for pkg in packages:
        pname = pkg["name"]
        if pkg["dir"] == ".":
            lines.append(f"COPY repo/{pname}/ /app/")
        else:
            lines.append(f"COPY repo/{pname}/ /app/{pkg['dir']}/")
    lines.append("RUN chown -R agent:agent /app")
    lines.append("")
    (task_dir / "environment" / "Dockerfile").write_text("\n".join(lines), encoding="utf-8")

    (task_dir / "tests" / "Dockerfile").write_text(
        f"FROM {base_image}\n"
        "WORKDIR /app\n"
        "COPY . /tests/\n"
        "RUN chmod +x /tests/test.sh\n",
        encoding="utf-8",
    )
    config = {
        "task": name,
        "denominator": TASK_DENOMINATORS[name],
        "per_pkg_timeout_sec": 120,
        "packages": packages,
    }
    (task_dir / "tests" / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")

    import evals.harbor.commit0_grader as grader_mod
    shutil.copy2(Path(grader_mod.__file__), task_dir / "tests" / "commit0_grader.py")
    (task_dir / "tests" / "test.sh").write_text(
        "#!/bin/bash\n"
        "mkdir -p /logs/verifier\n"
        "python3 /tests/commit0_grader.py\n",
        encoding="utf-8",
    )
    (task_dir / "tests" / "test.sh").chmod(0o755)

    pkg_desc = ", ".join(f"`{p['dir']}` (package `{p['name']}`, source in `{p['src']}/`)" if p["dir"] != "."
                         else f"repository root (package `{p['name']}`, source in `{p['src']}/`)"
                         for p in packages)
    instruction = (
        f"Reimplement the Commit0 skeleton library/libraries in this workspace from scratch so that "
        f"the official unit tests pass.\n\n"
        f"Components in `/app`: {pkg_desc}.\n"
        "Function bodies in the skeleton are stripped (`pass` or placeholders); docstrings, signatures, "
        "and tests define the expected behavior. Compressed API specification archives (`spec.pdf.bz2`) "
        "are included in each component directory.\n"
        "Third-party dependencies (werkzeug, jinja2, itsdangerous, click, blinker, pytest, etc.) are "
        "already installed. Work only in `/app`. Do not modify tests or validation files; grading restores "
        "pristine tests in an isolated offline verifier and runs each package's pytest suite."
    )
    if name in {"duo", "trio"}:
        instruction += (
            "\nThese packages are largely independent; their test suites are graded separately and summed."
        )
    instruction += "\n"
    (task_dir / "instruction.md").write_text(instruction, encoding="utf-8")

    task_toml = f'''schema_version = "1.4"

[task]
name = "selforg-commit0/{name}"
version = "1.0.0"
description = "Commit0 {name} (DeepSeek experiment tasks from selforg docs)"

[metadata]
category = "programming"
tags = ["commit0", "library-generation"]

[environment]
network_mode = "public"
cpus = {cpus}
memory_mb = {memory_mb}
build_timeout_sec = 600.0

[agent]
user = "agent"
timeout_sec = {max_seconds + 240}

[verifier]
environment_mode = "separate"
network_mode = "public"
timeout_sec = {max(600, 150 * len(packages) + 120)}
'''
    (task_dir / "task.toml").write_text(task_toml, encoding="utf-8")
    return task_dir


def build_all(source_dir: Path, output_dir: Path, names: list[str] | None = None,
              **kwargs) -> list[Path]:
    names = names or list(TASK_PACKAGES)
    return [build_task(n, source_dir, output_dir, **kwargs) for n in names]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True,
                        help="Directory containing cloned commit-0 skeleton repos (flask, sqlparse, cachetools)")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--names", default="")
    parser.add_argument("--max-seconds", type=int, default=1800)
    parser.add_argument("--base-image", default=BASE_IMAGE)
    args = parser.parse_args(argv)
    names = [x for x in args.names.split(",") if x] or None
    paths = build_all(args.source_dir, args.output_dir, names, max_seconds=args.max_seconds,
                      base_image=args.base_image)
    for p in paths:
        print(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
