"""Pure-stdlib Commit0 grader used inside Harbor's separate verifier container.

Restores pristine tests over the graded tree, runs each package's pytest under a
per-package timeout with PYTHONPATH pointing at its source dir, and counts test
outcomes from JUnit XML (immune to colored stdout parsing and collection aborts).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

PKG_DENOMINATORS = {"flask": 477, "sqlparse": 460, "cachetools": 215}
TASK_PACKAGES = {
    "flask": ["flask"],
    "sqlparse": ["sqlparse"],
    "duo": ["sqlparse", "cachetools"],
    "trio": ["sqlparse", "cachetools", "flask"],
}
TASK_DENOMINATORS = {"flask": 477, "sqlparse": 460, "duo": 675, "trio": 1152}


def package_layout(task_name: str) -> list[dict]:
    pkgs = TASK_PACKAGES[task_name]
    out = []
    for p in pkgs:
        rel_dir = "." if len(pkgs) == 1 else p
        src_sub = "src" if p in {"flask", "cachetools"} else "."
        out.append({"name": p, "dir": rel_dir, "src": src_sub, "denominator": PKG_DENOMINATORS[p]})
    return out


def parse_junit(xml_path: Path) -> dict[str, int]:
    result = {"passed": 0, "failed": 0, "skipped": 0, "collected": 0}
    if not xml_path.is_file():
        return result
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError:
        return result
    for case in root.iter("testcase"):
        result["collected"] += 1
        if case.find("skipped") is not None:
            result["skipped"] += 1
        elif case.find("failure") is not None or case.find("error") is not None:
            result["failed"] += 1
        else:
            result["passed"] += 1
    return result


def default_pytest_runner(pkg_dir: Path, src_dir: Path, junit_path: Path, timeout_sec: int,
                          log_path: Path) -> dict:
    cmd = [
        "timeout", str(timeout_sec), os.environ.get("PYTHON", "python3"), "-m", "pytest",
        "tests", "--tb=no", "-q", "-p", "no:cacheprovider",
        f"--junitxml={junit_path}",
    ]
    env = {
        **os.environ,
        "PYTHONPATH": str(src_dir),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }
    try:
        proc = subprocess.run(cmd, cwd=str(pkg_dir), env=env, capture_output=True, text=True,
                              timeout=timeout_sec + 30)
        rc, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        rc = 124
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = "grader subprocess timeout\n"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(f"exit={rc}\n{out[-8000:]}\n--- stderr ---\n{err[-4000:]}\n", encoding="utf-8")
    except OSError:
        pass
    stats = parse_junit(junit_path)
    stats["timed_out"] = 1 if rc == 124 else 0
    stats["exit_code"] = rc
    return stats


def evaluate_tree(source_tree: Path, pristine_root: Path, config: dict, logs_dir: Path,
                  runner=default_pytest_runner) -> dict:
    work = Path(tempfile.mkdtemp(prefix="commit0-eval-")) / "work"
    shutil.copytree(source_tree, work, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(".git", ".pytest_cache"))
    totals = {"passed": 0, "failed": 0, "skipped": 0, "timed_out": 0}
    per_pkg: dict[str, dict] = {}
    for pkg in config["packages"]:
        name = pkg["name"]
        pkg_dir = (work / pkg["dir"]).resolve()
        dst_tests = pkg_dir / "tests"
        if dst_tests.exists():
            shutil.rmtree(dst_tests, ignore_errors=True)
        pristine_tests = pristine_root / name / "tests"
        shutil.copytree(pristine_tests, dst_tests)
        for cache in list(pkg_dir.rglob("__pycache__")):
            shutil.rmtree(cache, ignore_errors=True)
        src_dir = (pkg_dir / pkg["src"]).resolve()
        junit_path = Path(tempfile.mkdtemp(prefix=f"junit-{name}-")) / "results.xml"
        stats = runner(pkg_dir, src_dir, junit_path, config.get("per_pkg_timeout_sec", 120),
                       logs_dir / f"pytest-{name}.log")
        for key in totals:
            totals[key] += int(stats.get(key, 0))
        per_pkg[name] = stats

    denominator = int(config["denominator"])
    passed = totals["passed"]
    reward = round(min(1.0, max(0.0, passed / denominator)), 6) if denominator else 0.0
    rewards = {
        "reward": reward,
        "passed": passed,
        "denominator": denominator,
        "failed": totals["failed"],
        "skipped": totals["skipped"],
        "timed_out": totals["timed_out"],
    }
    for name, st in per_pkg.items():
        rewards[f"passed_{name}"] = int(st.get("passed", 0))
    return rewards


def run_from_env(environ=None) -> dict:
    env = environ or os.environ
    config = json.loads(Path(env.get("COMMIT0_CONFIG", "/tests/config.json")).read_text(encoding="utf-8"))
    grading_source = env.get("GRADING_SOURCE", "submitted")
    artifacts = Path(env.get("ARTIFACTS_ROOT", "/logs/artifacts"))
    logs_dir = Path(env.get("VERIFIER_LOGS", "/logs/verifier"))
    logs_dir.mkdir(parents=True, exist_ok=True)

    if grading_source == "submitted":
        if not (artifacts / "submitted" / "READY").is_file():
            rewards = {"reward": 0.0, "passed": 0, "denominator": int(config["denominator"]),
                       "failed": 0, "skipped": 0, "timed_out": 0, "submitted": 0}
            (logs_dir / "reward.json").write_text(json.dumps(rewards, indent=2), encoding="utf-8")
            return rewards
        source = artifacts / "submitted" / "work" / "shared"
    else:
        source = artifacts / "workspace"
        if not source.is_dir():
            rewards = {"reward": 0.0, "passed": 0, "denominator": int(config["denominator"]),
                       "failed": 0, "skipped": 0, "timed_out": 0, "submitted": 0}
            (logs_dir / "reward.json").write_text(json.dumps(rewards, indent=2), encoding="utf-8")
            return rewards

    rewards = evaluate_tree(source, Path(env.get("PRISTINE_ROOT", "/tests/pristine")), config, logs_dir)
    rewards["submitted"] = 1 if grading_source == "submitted" else 0
    (logs_dir / "reward.json").write_text(json.dumps(rewards, indent=2), encoding="utf-8")
    return rewards


if __name__ == "__main__":
    print(json.dumps(run_from_env(), indent=2))
