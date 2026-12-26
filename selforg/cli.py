"""Local CLI: initialize, run/resume, inspect and export a selforg meta-harness run."""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import math
from pathlib import Path
import shutil
import tomllib

from .organization import MODES, setup_error
from .runtime import Runner, runner_lock
from .store import Conflict, Store
from .subharness import SUBHARNESS_CLASSES


DEFAULT_CONFIG = """[run]
organization = "hybrid"
subharness = "pi"
workers = 1
max_agents = 8
min_contributors = 0
max_decisions = 200
max_seconds = 1800
max_tokens = 0
max_tasks = 100
shared_workspace = true
protect_hidden_answers = false

[backend]
model = ""
"""

HIDDEN_ANSWER_FIELDS = {"answer", "answers", "supporting_facts", "canonical_solution", "test", "tests",
                        "gold", "gold_answer", "expected", "expected_output", "reference_answer", "solution"}


def _assert_no_hidden_fields(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str) and key.casefold() in HIDDEN_ANSWER_FIELDS:
                raise Conflict("Protected run input contains a hidden-answer/test field; prepare answer-free inputs first")
            _assert_no_hidden_fields(child)
    elif isinstance(value, list):
        for child in value:
            _assert_no_hidden_fields(child)


def assert_answer_free_input(path):
    """Fail closed if protected run input could expose known benchmark answer/test fields."""
    root = Path(path)
    if root.is_symlink():
        raise Conflict("Protected run input cannot be a symbolic link")
    paths = [root] if root.is_file() else sorted(root.rglob("*"))
    for item in paths:
        if item.is_symlink():
            raise Conflict("Protected run input cannot contain symbolic links")
        if item.is_dir():
            if item.name.casefold() == "source":
                raise Conflict("Protected run input cannot include a dataset source directory")
            continue
        if not item.is_file():
            continue
        if "source" in {part.casefold() for part in item.relative_to(root).parts[:-1]}:
            raise Conflict("Protected run input cannot include a dataset source directory")
        name = item.name.casefold()
        if name.endswith(".jsonl.gz"):
            opener = gzip.open
        elif item.suffix.casefold() == ".jsonl":
            opener = open
        elif item.suffix.casefold() == ".json":
            try:
                _assert_no_hidden_fields(json.loads(item.read_text(encoding="utf-8")))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise Conflict("Protected run input contains an unreadable JSON file") from exc
            continue
        elif item.suffix.casefold() in {".md", ".txt"}:
            continue
        else:
            raise Conflict("Protected run input supports only JSON, JSONL, Markdown, and text files")
        try:
            with opener(item, "rt", encoding="utf-8") as stream:
                for line in stream:
                    if line.strip():
                        _assert_no_hidden_fields(json.loads(line))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise Conflict("Protected run input contains an unreadable JSONL file") from exc


def _validate_int(config, name, default, minimum, maximum=None):
    value = config.setdefault(name, default)
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise Conflict(f"run.{name} must be an integer in [{minimum}, {maximum or 'inf'}]")
    return value


def _validate_config(document):
    if not isinstance(document, dict) or set(document) - {"run", "backend"}:
        raise Conflict("Only [run] and [backend] top-level configuration tables are supported")
    config = dict(document.get("run") or {})
    allowed = {
        "organization", "subharness", "workers", "max_agents", "min_contributors",
        "max_decisions", "max_seconds", "max_tokens", "max_tasks",
        "shared_workspace", "protect_hidden_answers", "subharness_options",
        "subharness_executable", "subharness_extra_args", "backend_options",
        "extra_instructions", "workspace_dir", "model", "thinking",
    }
    if set(config) - allowed:
        unknown = ", ".join(sorted(set(config) - allowed))
        raise Conflict(f"Unknown run configuration field: {unknown}")
    backend = document.get("backend", {})
    if not isinstance(backend, dict) or not all(isinstance(k, str) for k in backend):
        raise Conflict("backend must be a configuration table")
    model_in_backend = backend.get("model", "")
    if model_in_backend is not None and not isinstance(model_in_backend, str):
        raise Conflict("backend.model must be a string")

    organization = config.setdefault("organization", "hybrid")
    if not isinstance(organization, str) or organization not in MODES:
        raise Conflict("organization must be hybrid, single, centralized or decentralized")
    subharness = config.setdefault("subharness", "pi")
    if not isinstance(subharness, str) or subharness not in SUBHARNESS_CLASSES:
        raise Conflict(f"subharness must be one of {sorted(SUBHARNESS_CLASSES)}")

    _validate_int(config, "workers", 1, 1, 32)
    _validate_int(config, "max_agents", 8, 1, 32)
    _validate_int(config, "min_contributors", 0, 0, 32)
    _validate_int(config, "max_decisions", 200, 1)
    _validate_int(config, "max_tokens", 0, 0)
    _validate_int(config, "max_tasks", 100, 1, 1000)
    max_seconds = config.setdefault("max_seconds", 1800)
    if isinstance(max_seconds, bool) or not isinstance(max_seconds, (int, float)) or not math.isfinite(max_seconds) or max_seconds <= 0:
        raise Conflict("run.max_seconds must be finite and positive")

    if type(config.setdefault("shared_workspace", True)) is not bool:
        raise Conflict("run.shared_workspace must be true or false")
    if type(config.setdefault("protect_hidden_answers", False)) is not bool:
        raise Conflict("run.protect_hidden_answers must be true or false")
    for name in ("subharness_options", "backend_options"):
        value = config.setdefault(name, {})
        if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
            raise Conflict(f"{name} must be a table with string keys")
    if not isinstance(config.setdefault("subharness_executable", ""), str):
        raise Conflict("subharness_executable must be a string")
    if not isinstance(config.setdefault("subharness_extra_args", []), list) or not all(
            isinstance(x, str) and x for x in config["subharness_extra_args"]):
        raise Conflict("subharness_extra_args must be an array of nonempty strings")
    if not isinstance(config.setdefault("extra_instructions", ""), str):
        raise Conflict("extra_instructions must be a string")
    if not isinstance(config.setdefault("thinking", ""), str):
        raise Conflict("thinking must be a string")
    if config.get("workspace_dir") is not None and not isinstance(config["workspace_dir"], str):
        raise Conflict("workspace_dir must be a string")
    model = config.setdefault("model", model_in_backend or "")
    if not isinstance(model, str):
        raise Conflict("run.model must be a string")
    if config.get("workspace_dir") == "":
        config["workspace_dir"] = None

    if organization == "single":
        config["max_agents"] = 1
        config["workers"] = 1
    if config["workers"] > config["max_agents"]:
        raise Conflict("workers cannot exceed max_agents")
    seed_count = 1 if organization in {"single", "centralized"} else config["workers"]
    if error := setup_error(organization, seed_count, config["max_agents"]):
        raise Conflict(error)
    if config["min_contributors"] > config["max_agents"]:
        raise Conflict("min_contributors cannot exceed max_agents")
    config["backend"] = {"model": model}
    return config


def load_config(path):
    try:
        document = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise Conflict(f"Invalid TOML configuration: {exc}") from exc
    return _validate_config(document)


def initialize(args):
    root = Path(args.run_dir).resolve()
    if root.exists() and any(root.iterdir()):
        raise Conflict("Choose a new or empty run directory")
    if args.config:
        text = Path(args.config).read_text(encoding="utf-8")
        config = load_config(args.config)
    else:
        text = DEFAULT_CONFIG
        config = _validate_config(tomllib.loads(DEFAULT_CONFIG))
    goal = Path(args.goal_file).read_text(encoding="utf-8") if args.goal_file else args.goal
    if not goal:
        raise Conflict("Provide --goal or --goal-file")
    raw_source = Path(args.input) if args.input else None
    if raw_source and raw_source.is_symlink():
        raise Conflict("Prepare an input directory without symbolic links")
    source = raw_source.resolve() if raw_source else None
    if source and (not source.exists() or (source.is_dir() and root.is_relative_to(source))):
        raise Conflict("Input must exist and cannot contain the run directory")
    if source and (source.is_symlink() or (source.is_dir() and any(p.is_symlink() for p in source.rglob("*")))):
        raise Conflict("Prepare an input directory without symbolic links")
    if source and config.get("protect_hidden_answers", False):
        assert_answer_free_input(source)
    store = Store(root)
    store.initialize(goal, args.acceptance, max_tasks=config["max_tasks"], max_agents=config["max_agents"],
                     organization=config["organization"],
                     min_contributors=config.get("min_contributors", 0))
    (root / "config.toml").write_text(text, encoding="utf-8")
    (root / "input").mkdir()
    if source:
        if source.is_dir():
            shutil.copytree(source, root / "input", dirs_exist_ok=True)
        else:
            shutil.copy2(source, root / "input" / source.name)
    return {"run_dir": str(root), "status": "ready", "next": f"python3 -m selforg run {root}"}


def run_team(args):
    root = Path(args.run_dir).resolve()
    if not (root / "state.sqlite3").is_file():
        raise Conflict("No run found; initialize it first")
    config = load_config(args.config or root / "config.toml")
    if config.get("protect_hidden_answers", False):
        assert_answer_free_input(root / "input")
    store = Store(root)
    snapshot = store.snapshot()
    if snapshot["organization"]["mode"] != config["organization"]:
        raise Conflict("Organization mode is fixed for this run; initialize a new run to compare modes")
    with runner_lock(root):
        if snapshot["status"] == "completed":
            store.export()
            return {"status": "completed", "run_dir": str(root), "result": str(root / "result.md")}
        return asyncio.run(Runner(store, config).run())


def main(argv=None):
    parser = argparse.ArgumentParser(description="Selforg meta-harness with pluggable inner CLI harnesses")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="Create a run with one shared goal")
    init.add_argument("run_dir")
    group = init.add_mutually_exclusive_group()
    group.add_argument("--goal")
    group.add_argument("--goal-file")
    init.add_argument("--acceptance", required=True)
    init.add_argument("--input", help="Copy a UTF-8 file or directory into the run input area")
    init.add_argument("--config")
    run = sub.add_parser("run", aliases=["resume"], help="Run the meta-harness on a run directory")
    run.add_argument("run_dir")
    run.add_argument("--config", help="Use this TOML file instead of the run's saved configuration")
    for name in ("status", "export"):
        sub.add_parser(name).add_argument("run_dir")
    events = sub.add_parser("events", help="Print recent structured events")
    events.add_argument("run_dir")
    events.add_argument("--limit", type=int, default=30)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            result = initialize(args)
        elif args.command in {"run", "resume"}:
            result = run_team(args)
        else:
            store = Store(args.run_dir)
            if not store.db.is_file():
                raise Conflict("No run found")
            if args.command == "status":
                result = store.snapshot()
            elif args.command == "export":
                with runner_lock(store.root):
                    result = store.export()
            else:
                if not 1 <= args.limit <= 1000:
                    raise Conflict("limit must be between 1 and 1000")
                with store.tx() as c:
                    result = [dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (args.limit,))]
                for row in result:
                    row["data"] = json.loads(row["data"])
        print(json.dumps(result, ensure_ascii=False, default=str, indent=2))
        return_code = 2 if args.command in {"run", "resume"} and result.get("status") != "completed" else 0
        if argv is None:
            raise SystemExit(return_code)
        return return_code
    except (Conflict, OSError, ValueError) as exc:
        parser.exit(1, f"selforg: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "selforg: interrupted; state saved, use resume\n")
