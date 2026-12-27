#!/usr/bin/env python3
"""Thin experiment-matrix wrapper around official `harbor run`.

Generates a Harbor JobConfig JSON (agents x tasks cross-product is native to
Harbor), invokes official Harbor CLI against local Docker or any cloud provider,
and summarizes per-trial rewards plus selforg metadata into summary.csv.

Pure stdlib. Example:
  ~/.local/share/venvs/harbor/bin/python -m evals.harbor.runner \
    --task tasks/example --agent selforg:organization=hybrid,subharness=claude \
    --agent claude-code --model claude-sonnet-4-5 -e docker -n 1
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SELFORG_IMPORT_PATH = "evals.harbor.agent:SelforgAgent"


def default_uv_mirror_env() -> dict[str, str]:
    return {
        "UV_INSTALLER_GITHUB_BASE_URL": "https://gh-proxy.com/https://github.com",
        "UV_PYTHON_INSTALL_MIRROR": "https://gh-proxy.com/https://github.com/astral-sh/python-build-standalone/releases/download",
        "UV_DEFAULT_INDEX": "https://mirrors.pku.edu.cn/pypi/simple",
        "PIP_INDEX_URL": "https://mirrors.pku.edu.cn/pypi/simple",
    }


def split_kv_pairs(raw: str) -> list[str]:
    parts, buf, depth = [], [], 0
    for ch in raw:
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf).strip())
    return parts


def parse_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def parse_agent_spec(spec: str, model: str | None = None) -> dict[str, Any]:
    name, sep, rest = spec.partition(":")
    kwargs: dict[str, Any] = {}
    if sep and rest.strip():
        for pair in split_kv_pairs(rest):
            if "=" not in pair:
                raise ValueError(f"invalid agent kwarg {pair!r}; expected key=value in {spec!r}")
            key, val = pair.split("=", 1)
            kwargs[key.strip()] = parse_value(val.strip())
    agent: dict[str, Any]
    if name == "selforg":
        agent = {"import_path": SELFORG_IMPORT_PATH, "kwargs": kwargs}
    else:
        if kwargs:
            agent = {"name": name, "kwargs": kwargs}
        else:
            agent = {"name": name}
    if model:
        agent["model_name"] = model
    return agent


def build_job_config(*, paths: list[str] | None = None, datasets: list[str] | None = None,
                     agents: list[dict[str, Any]], environment: str = "docker",
                     n_concurrent: int = 2, job_name: str, jobs_dir: str,
                     override_memory_mb: int | None = None,
                     override_cpus: float | None = None,
                     verifier_env: dict[str, str] | None = None,
                     environment_mounts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    task_entries = [{"path": str(Path(p).resolve())} for p in (paths or [])]
    dataset_entries = []
    for d in datasets or []:
        if "@" in d:
            dname, dver = d.split("@", 1)
            dataset_entries.append({"name": dname, "version": dver})
        elif "/" in d:
            dataset_entries.append({"name": d})
        else:
            dataset_entries.append({"name": d})
    env_cfg: dict[str, Any] = {"type": environment}
    if override_memory_mb is not None:
        env_cfg["override_memory_mb"] = override_memory_mb
    cfg: dict[str, Any] = {
        "schema_version": 2,
        "job_name": job_name,
        "jobs_dir": str(Path(jobs_dir).resolve()),
        "n_concurrent_trials": n_concurrent,
        "environment": env_cfg,
        "agents": agents,
        "tasks": task_entries,
        "datasets": dataset_entries,
    }
    if override_cpus is not None:
        cfg["environment"]["override_cpus"] = override_cpus
    if verifier_env:
        cfg["verifier"] = {"env": dict(verifier_env)}
    if environment_mounts:
        cfg["environment"]["mounts"] = list(environment_mounts)
    return cfg


def summarize_job(job_dir: Path | str) -> list[dict[str, Any]]:
    job_dir = Path(job_dir)
    rows: list[dict[str, Any]] = []
    for trial_result in sorted(job_dir.glob("*/result.json")):
        try:
            data = json.loads(trial_result.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        agent_result = data.get("agent_result") or {}
        meta = agent_result.get("metadata") or {}
        verifier_result = data.get("verifier_result") or {}
        rewards = verifier_result.get("rewards") or {}
        config_agent = ((data.get("config") or {}).get("agent")) or {}
        agent_info = data.get("agent_info") or {}
        exc = data.get("exception_info")
        exc_str = ""
        if isinstance(exc, dict):
            exc_str = str(exc.get("exception_type") or exc.get("message") or "")
        elif exc:
            exc_str = str(exc)
        rows.append({
            "trial_name": data.get("trial_name") or trial_result.parent.name,
            "task_name": data.get("task_name") or "",
            "agent": agent_info.get("name") or config_agent.get("name") or "",
            "model": config_agent.get("model_name") or "",
            "reward": rewards.get("reward", ""),
            "rewards_json": json.dumps(rewards, ensure_ascii=False) if rewards else "",
            "input_tokens": agent_result.get("n_input_tokens") if agent_result.get("n_input_tokens") is not None else "",
            "output_tokens": agent_result.get("n_output_tokens") if agent_result.get("n_output_tokens") is not None else "",
            "cost_usd": agent_result.get("cost_usd") if agent_result.get("cost_usd") is not None else "",
            "selforg_organization": meta.get("selforg_organization", ""),
            "selforg_subharness": meta.get("selforg_subharness", ""),
            "selforg_reason": meta.get("selforg_reason", ""),
            "selforg_agents_started": meta.get("selforg_agents_started", ""),
            "selforg_published_submitted": meta.get("selforg_published_submitted", ""),
            "exception": exc_str,
        })
    return rows


def write_summary_csv(rows: list[dict[str, Any]], out_path: Path | str) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0].keys()) if rows else [
        "trial_name", "task_name", "agent", "model", "reward", "rewards_json",
        "input_tokens", "output_tokens", "cost_usd", "exception",
    ]
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return out_path


def find_job_dir(jobs_dir: Path | str, job_name: str) -> Path:
    base = Path(jobs_dir).resolve() / job_name
    if base.is_dir():
        return base
    matches = sorted(Path(jobs_dir).resolve().glob(f"{job_name}*"), reverse=True)
    return matches[0] if matches else base


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", action="append", default=[])
    parser.add_argument("--dataset", action="append", default=[])
    parser.add_argument("--agent", action="append", default=[])
    parser.add_argument("--model", action="append", default=[])
    parser.add_argument("-e", "--env", default="docker")
    parser.add_argument("-n", "--n-concurrent", type=int, default=2)
    parser.add_argument("--memory-mb", type=int, default=None)
    parser.add_argument("--cpus", type=float, default=None)
    parser.add_argument("--jobs-dir", default="runs/harbor")
    parser.add_argument("--job-name", default=None)
    parser.add_argument("--verifier-env", action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--summarize", default=None)
    args, extra = parser.parse_known_args(argv)

    if args.summarize:
        job_dir = Path(args.summarize)
        rows = summarize_job(job_dir)
        out = write_summary_csv(rows, job_dir / "summary.csv")
        print(json.dumps({"summary_csv": str(out), "rows": len(rows)}))
        return 0

    if not args.agent:
        parser.error("at least one --agent is required (or use --summarize <job_dir>)")
    models = args.model or [None]
    agents = [parse_agent_spec(a, m) for a in args.agent for m in models]
    verifier_env = {}
    for item in args.verifier_env:
        if "=" not in item:
            parser.error(f"--verifier-env expects KEY=VALUE, got {item!r}")
        k, v = item.split("=", 1)
        verifier_env[k] = v
    job_name = args.job_name or "selforg-exp"
    cfg = build_job_config(
        paths=args.task, datasets=args.dataset, agents=agents,
        environment=args.env, n_concurrent=args.n_concurrent,
        job_name=job_name, jobs_dir=args.jobs_dir,
        override_memory_mb=args.memory_mb, override_cpus=args.cpus,
        verifier_env=verifier_env or None,
    )
    job_dir = Path(args.jobs_dir).resolve() / job_name
    job_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = job_dir / "experiment.config.json"
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    if args.dry_run:
        print(json.dumps({"config_path": str(cfg_path), "config": cfg}, indent=2))
        return 0

    harbor_bin = Path(sys.prefix) / "bin" / "harbor"
    argv_cmd = [str(harbor_bin) if harbor_bin.exists() else "harbor", "run", "--config", str(cfg_path), "-y", *extra]
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT) + (":" + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")}
    proc = subprocess.run(argv_cmd, cwd=str(REPO_ROOT), env=env)
    actual_job_dir = find_job_dir(args.jobs_dir, job_name)
    if actual_job_dir.is_dir():
        rows = summarize_job(actual_job_dir)
        out = write_summary_csv(rows, actual_job_dir / "summary.csv")
        print(f"Summary CSV: {out} ({len(rows)} trials)", flush=True)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
