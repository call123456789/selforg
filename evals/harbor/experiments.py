#!/usr/bin/env python3
"""Reproducible experiment entry points for selforg Harbor runs (stdlib only).

Subcommands:
  build-base       Build the pre-baked runtime base Docker image (Pi + Claude CLIs included).
  prepare-commit0  Clone public Commit0 skeleton branches (commit0_combined) and generate Harbor tasks.
  run              Run a Harbor job matrix (subharness x organization modes) via official `harbor run --config`.

API keys are read from environment or `--env-file` and passed ONLY via child process env;
they are never written into Harbor job config JSON files.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from .runner import build_job_config, default_uv_mirror_env, summarize_job, write_summary_csv
from .tasks_commit0 import TASK_PACKAGES, build_all

REPO_ROOT = Path(__file__).resolve().parents[2]
BASE_DOCKERFILE_DIR = REPO_ROOT / "docker"
DEFAULT_BASE_TAG = "selforg-runtime-base:latest"


def read_env_file(path: Path | str) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        result[key] = val
    return result


def resolve_verifier_mode(explicit: str, task_paths: list[str]) -> str:
    if explicit != "auto":
        return explicit
    return "commit0" if all(Path(p).name.startswith("commit0-") for p in task_paths) else "task"


def subharness_defaults(subharness: str, install_subharness: bool) -> dict[str, Any]:
    if subharness == "pi":
        return {
            "subharness": "pi",
            "model": "deepseek/deepseek-flash",
            "thinking": "xhigh",
            "install_subharness": install_subharness,
            "subharness_options": {
                "no_extensions": True,
                "no_context_files": True,
                "extra_args": ["--no-skills", "--no-context-files", "--no-prompt-templates"],
            },
        }
    if subharness in ("claude", "claude-code"):
        return {
            "subharness": "claude",
            "model": "deepseek-flash",
            "install_subharness": install_subharness,
            "subharness_options": {
                "skip_permissions": True,
                "bare": True,
                "extra_args": ["--effort", "max"],
            },
        }
    return {"subharness": subharness, "install_subharness": install_subharness}


def build_child_env(base_env: dict[str, str], env_file: Path | str | None,
                    model_for_pi: str, model_for_claude: str) -> dict[str, str]:
    child = dict(base_env)
    if env_file:
        child.update(read_env_file(env_file))
    ds_key = child.get("DEEPSEEK_API_KEY") or child.get("OPENAI_API_KEY") or ""
    if ds_key:
        child.setdefault("DEEPSEEK_API_KEY", ds_key)
        # Claude Code pointed at DeepSeek's Anthropic-compatible endpoint. Passed via process env only.
        child["ANTHROPIC_BASE_URL"] = child.get("ANTHROPIC_BASE_URL") or (
            "https://api.deepseek.com/anthropic" if "deepseek" in model_for_claude.lower() else child.get("ANTHROPIC_BASE_URL", "")
        )
        if "deepseek" in model_for_claude.lower():
            child["ANTHROPIC_AUTH_TOKEN"] = ds_key
            child["ANTHROPIC_API_KEY"] = ds_key
    child["PYTHONPATH"] = str(REPO_ROOT) + ((":" + child["PYTHONPATH"]) if child.get("PYTHONPATH") else "")
    return child


def run_experiments(*, task_paths: list[str], subharnesses: list[str], modes: list[str],
                    env_name: str = "docker", n_concurrent: int = 2,
                    max_seconds: int = 1800, max_tokens: int = 40_000_000,
                    max_agents: int = 5, grade_workspace: bool = False,
                    jobs_dir: Path = Path("runs/repro-harbor"), prefix: str = "repro",
                    verifier_mode: str = "auto", install_subharness: bool = False,
                    model_overrides: dict[str, str] | None = None,
                    env_file: Path | str | None = None, dry_run: bool = False,
                    runtime_bundle_image: str = "", runtime_mount_dir: str = "/opt/selforg-runtime") -> dict[str, Any]:
    vmode = resolve_verifier_mode(verifier_mode, task_paths)
    if grade_workspace and vmode != "commit0":
        raise ValueError("Workspace grading requires the Commit0 verifier")
    if max_agents < 1:
        raise ValueError("max_agents must be positive")
    model_overrides = model_overrides or {}
    runs_plan: list[dict[str, Any]] = []
    for sub in subharnesses:
        for mode in modes:
            spec = subharness_defaults(sub, install_subharness)
            # Pi disables discovery in evaluation containers. Load just the
            # bundled team status extension explicitly for Hybrid.
            if sub == "pi" and mode == "hybrid":
                spec["backend_options"] = {"hybrid_status": True}
            spec["model"] = model_overrides.get(sub, spec.get("model", ""))
            spec.update({
                "organization": mode,
                "max_agents": 1 if mode == "single" else max_agents,
                "workspace_dir": "/app",
                "max_seconds": max_seconds,
                "max_tokens": max_tokens,
                "subharness_retries": 2,
                "subharness_retry_delay": 3.0,
            })
            job_name = f"{prefix}-{sub}-{mode}" if len(subharnesses) > 1 else f"{prefix}-{mode}"
            if runtime_bundle_image:
                spec["runtime_mount_dir"] = runtime_mount_dir
                spec["install_subharness"] = False
            agent = {"import_path": "evals.harbor.agent:SelforgAgent", "kwargs": spec}
            mounts = None
            if runtime_bundle_image:
                mounts = [{
                    "type": "image", "source": runtime_bundle_image,
                    "target": runtime_mount_dir, "read_only": True,
                    "image": {"subpath": runtime_mount_dir.strip("/")},
                }]
            verifier_env = default_uv_mirror_env() if vmode == "task" else None
            if vmode == "commit0":
                verifier_env = {"GRADING_SOURCE": "live" if grade_workspace or mode == "single" else "submitted"}
            cfg = build_job_config(
                paths=task_paths, agents=[agent], environment=env_name,
                n_concurrent=n_concurrent, job_name=job_name,
                jobs_dir=str(jobs_dir.resolve()), verifier_env=verifier_env,
                environment_mounts=mounts,
            )
            cfg["environment"]["delete"] = True
            runs_plan.append((job_name, mode, spec["model"], cfg))

    config_dir = Path(jobs_dir) / "_experiment_configs"
    config_dir.mkdir(parents=True, exist_ok=True)
    child_env = build_child_env(os.environ, env_file, model_overrides.get("pi", "deepseek/deepseek-flash"),
                                model_overrides.get("claude", "deepseek-flash"))
    harbor_bin = Path(sys.prefix) / "bin" / "harbor"
    harbor_cmd = str(harbor_bin) if harbor_bin.exists() else (shutil.which("harbor") or "harbor")

    all_rows: list[dict[str, Any]] = []
    results_summary: dict[str, Any] = {"verifier_mode": vmode, "jobs": []}
    for job_name, mode, model_used, cfg in runs_plan:
        cfg_path = config_dir / f"{job_name}.config.json"
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        job_dir = Path(jobs_dir).resolve() / job_name
        if dry_run:
            print(f"[dry-run] wrote {cfg_path}")
            results_summary["jobs"].append({"job_name": job_name, "config": str(cfg_path), "dry_run": True})
            continue
        print(f"Running Harbor job {job_name} ({len(task_paths)} tasks, subharness model={model_used})...", flush=True)
        proc = subprocess.run([harbor_cmd, "run", "--config", str(cfg_path), "-y"],
                              cwd=str(REPO_ROOT), env=child_env)
        rows = summarize_job(job_dir)
        write_summary_csv(rows, job_dir / "summary.csv")
        for row in rows:
            row["job_name"] = job_name
            row["subharness_mode"] = mode
        all_rows.extend(rows)
        subprocess.run(["docker", "container", "prune", "-f"], capture_output=True)
        subprocess.run(["docker", "builder", "prune", "-f", "--keep-storage=2GB"], capture_output=True)
        results_summary["jobs"].append({
            "job_name": job_name, "harbor_exit_code": proc.returncode,
            "n_trials_summarized": len(rows), "summary_csv": str(job_dir / "summary.csv"),
        })
        print(f"Job {job_name} finished exit={proc.returncode} trials={len(rows)}", flush=True)

    if not dry_run:
        (Path(jobs_dir) / f"{prefix}_all_results.json").write_text(
            json.dumps(all_rows, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return results_summary


def clone_commit0_sources(source_dir: Path) -> Path:
    source_dir.mkdir(parents=True, exist_ok=True)
    for repo in ("flask", "sqlparse", "cachetools"):
        dst = source_dir / repo
        if dst.is_dir() and (dst / "pyproject.toml").is_file():
            continue
        if dst.exists():
            shutil.rmtree(dst)
        subprocess.run([
            "git", "clone", "--depth", "1", "--branch", "commit0_combined",
            f"https://github.com/commit-0/{repo}.git", str(dst),
        ], check=True)
    return source_dir


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build-base", help="Build pre-baked runtime base Docker image")
    b.add_argument("--tag", default=DEFAULT_BASE_TAG)
    b.add_argument("--official", action="store_true", help="Use official nodejs/npm/pypi endpoints instead of China mirrors")
    b.add_argument("--bundle", action="store_true", help="Build the type:image mountable runtime bundle Dockerfile instead")

    p = sub.add_parser("prepare-commit0", help="Clone Commit0 skeletons and generate Harbor tasks")
    p.add_argument("--source-dir", type=Path, default=Path("runs/commit0-source"))
    p.add_argument("--output-dir", type=Path, default=Path("runs/commit0-tasks"))
    p.add_argument("--names", default="")
    p.add_argument("--base-image", default=DEFAULT_BASE_TAG)
    p.add_argument("--max-seconds", type=int, default=1800)

    r = sub.add_parser("run", help="Run Harbor experiment matrix with SelforgAgent")
    r.add_argument("--task-path", action="append", required=True)
    r.add_argument("--subharness", default="pi,claude")
    r.add_argument("--modes", default="single,hybrid")
    r.add_argument("--env-name", default="docker")
    r.add_argument("--n-concurrent", type=int, default=2)
    r.add_argument("--max-seconds", type=int, default=1800)
    r.add_argument("--max-agents", type=int, default=5, help="Team capacity including the initial agent")
    r.add_argument("--grade-workspace", action="store_true",
                   help="Grade the final workspace for all Commit0 modes, including unsubmitted work")
    r.add_argument("--max-tokens", type=int, default=40_000_000)
    r.add_argument("--jobs-dir", type=Path, default=Path("runs/repro-harbor"))
    r.add_argument("--prefix", default="repro")
    r.add_argument("--verifier-mode", choices=["auto", "commit0", "task"], default="auto")
    r.add_argument("--install-subharness", action="store_true",
                   help="Install inner CLI via npmmirror at runtime (use for stock TB images without prebaked CLIs)")
    r.add_argument("--model", action="append", default=[], help="Per-harness override like pi=deepseek/deepseek-flash")
    r.add_argument("--env-file", type=Path, default=None)
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--runtime-bundle-image", default="",
                   help="Mount a prebuilt toolchain image read-only via Harbor environment.mounts (local Docker)")

    args = parser.parse_args(argv)
    if args.command == "build-base":
        dockerfile_name = "Dockerfile.runtime-bundle" if args.bundle else "Dockerfile.runtime-base"
        cmd = ["docker", "build", "-f", str(BASE_DOCKERFILE_DIR / dockerfile_name), "-t", args.tag]
        if args.official:
            cmd += [
                "--build-arg", "NODE_DIST_BASE=https://nodejs.org/dist/v22.14.0",
                "--build-arg", "NPM_REGISTRY=https://registry.npmjs.org",
                "--build-arg", "PIP_INDEX_URL=https://pypi.org/simple",
            ]
        cmd.append(str(BASE_DOCKERFILE_DIR))
        return subprocess.run(cmd).returncode

    if args.command == "prepare-commit0":
        src = clone_commit0_sources(args.source_dir.resolve())
        names = [x for x in args.names.split(",") if x] or None
        paths = build_all(src, args.output_dir.resolve(), names,
                          max_seconds=args.max_seconds, base_image=args.base_image)
        for p in paths:
            print(p)
        return 0

    overrides = {}
    for item in args.model:
        if "=" not in item:
            parser.error(f"--model expects kind=model, got {item!r}")
        k, v = item.split("=", 1)
        overrides[k.strip()] = v.strip()
    summary = run_experiments(
        task_paths=args.task_path,
        subharnesses=[x for x in args.subharness.split(",") if x],
        modes=[x for x in args.modes.split(",") if x],
        env_name=args.env_name, n_concurrent=args.n_concurrent,
        max_seconds=args.max_seconds, max_tokens=args.max_tokens,
        max_agents=args.max_agents, grade_workspace=args.grade_workspace,
        jobs_dir=args.jobs_dir, prefix=args.prefix,
        verifier_mode=args.verifier_mode, install_subharness=args.install_subharness,
        model_overrides=overrides, env_file=args.env_file, dry_run=args.dry_run,
        runtime_bundle_image=args.runtime_bundle_image,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
