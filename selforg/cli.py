"""Local CLI: initialize, run/resume, inspect and export a team."""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import math
from pathlib import Path
import re
import shutil
import sys
import tomllib

from .backends import BackendError, build_backend
from .demo import DEMO_ACCEPTANCE, DEMO_GOAL, DEMO_INPUT, DemoBackend
from .runtime import Runner, runner_lock
from .store import Conflict, Store
from .organization import MODES, setup_error


DEFAULT_CONFIG = """[run]
organization = "hybrid"
workers = 1
max_agents = 8
min_contributors = 0
max_parallel_backends = 0
charge_format_errors = false
max_format_failures = 16
native_single = false
native_runtime = false
native_thinking = "off"
native_command = []
native_pi_config = ""
native_env = ""
native_pythonpath = ""
max_decisions = 200
max_seconds = 1800
max_tokens = 0
max_tasks = 100
lease_seconds = 120
idle_recheck_seconds = 15
stall_seconds = 300
max_stall_recoveries = 2  # bounded nudges before reporting stalled
protect_hidden_answers = false

[backend]
type = "codex"
timeout_seconds = 180
# model = "your-model"  # Omit to keep the CLI's configured model.

[tools]
allow_commands = false
allowed_commands = []
command_timeout_seconds = 60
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
    """Fail closed if protected runs could expose known benchmark answer/test fields."""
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


def load_config(path):
    document = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    if set(document) - {"run", "backend", "backend_profiles", "agents", "tools", "validation", "mcp"}:
        raise Conflict("Unknown top-level configuration field")
    config = dict(document.get("run", {}))
    allowed = {"workers", "max_agents", "max_decisions", "max_seconds", "max_tokens", "max_tasks", "lease_seconds",
               "idle_recheck_seconds", "max_backend_failures", "stall_seconds", "max_stall_recoveries",
               "protect_hidden_answers", "organization", "shared_workspace", "require_peer_review",
               "min_contributors", "max_parallel_backends", "charge_format_errors", "max_format_failures",
               "native_single", "native_runtime", "native_thinking", "native_command", "native_pi_config", "native_env",
               "native_pythonpath", "subharness", "subharness_options", "subharness_executable",
               "subharness_extra_args", "backend_options", "extra_instructions", "workspace_dir",
               "task_stall_seconds", "context_source_chars", "context_history_turns", "context_history_chars"}
    if set(config) - allowed:
        raise Conflict("Unknown run configuration field")
    organization = config.setdefault("organization", "hybrid")
    if not isinstance(organization, str) or organization not in MODES:
        raise Conflict("organization must be hybrid, single, centralized or decentralized")
    for name, default in {"workers": 1, "max_agents": 8, "min_contributors": 0,
                          "max_parallel_backends": 0, "max_decisions": 200,
                          "max_format_failures": 16,
                          "max_tokens": 0, "max_tasks": 100, "max_backend_failures": 3,
                          "max_stall_recoveries": 2}.items():
        value = config.setdefault(name, default)
        if type(value) is not int or value < (0 if name in {"max_tokens", "max_stall_recoveries",
                                                            "min_contributors", "max_parallel_backends"} else 1):
            raise Conflict(f"run.{name} must be a valid integer")
    if type(config.setdefault("charge_format_errors", False)) is not bool:
        raise Conflict("charge_format_errors must be boolean")
    if type(config.setdefault("native_single", False)) is not bool:
        raise Conflict("native_single must be boolean")
    if type(config.setdefault("native_runtime", False)) is not bool:
        raise Conflict("native_runtime must be boolean")
    if not isinstance(config.setdefault("native_thinking", "off"), str) or config["native_thinking"] not in {"off", "minimal", "low", "medium", "high", "xhigh", "max"}:
        raise Conflict("native_thinking must be a pi thinking level")
    if not isinstance(config.setdefault("native_command", []), list) or not all(isinstance(x, str) and x for x in config["native_command"]):
        raise Conflict("native_command must be an array of nonempty strings")
    for name in ("native_pi_config", "native_env", "native_pythonpath"):
        if not isinstance(config.setdefault(name, ""), str):
            raise Conflict(f"{name} must be a string")
    if config["native_single"] and config.get("organization") != "single":
        raise Conflict("native_single is only supported with organization=single")
    from .subharness import SUBHARNESS_CLASSES
    subharness = config.setdefault("subharness", "pi")
    if not isinstance(subharness, str) or subharness not in SUBHARNESS_CLASSES:
        raise Conflict(f"subharness must be one of {sorted(SUBHARNESS_CLASSES)}")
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
    if config.get("workspace_dir") is not None and not isinstance(config["workspace_dir"], str):
        raise Conflict("workspace_dir must be a string")
    for name, default in {"max_seconds": 1800, "lease_seconds": 120, "idle_recheck_seconds": 15,
                          "stall_seconds": 300, "task_stall_seconds": 600}.items():
        value = config.setdefault(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise Conflict(f"run.{name} must be finite and positive")
    for name, default, minimum in (("context_source_chars", 96000, 1000),
                                   ("context_history_turns", 16, 2),
                                   ("context_history_chars", 16000, 1000)):
        value = config.setdefault(name, default)
        if type(value) is not int or value < minimum:
            raise Conflict(f"run.{name} must be an integer >= {minimum}")
    if organization == "single":
        config["max_agents"] = 1
    if type(config.setdefault("require_peer_review", False)) is not bool:
        raise Conflict("require_peer_review must be boolean")
    if config["require_peer_review"] and (organization not in {"hybrid", "decentralized"} or config["max_agents"] < 2):
        raise Conflict("require_peer_review needs hybrid/decentralized and max_agents>=2")
    if config["max_parallel_backends"] > 32:
        raise Conflict("max_parallel_backends must be 0-32")
    if not 1 <= config["max_agents"] <= 32 or config["workers"] > config["max_agents"] or config["max_tasks"] > 1000:
        raise Conflict("Use max_agents=1–32, workers<=max_agents and max_tasks<=1000")
    validation = document.get("validation")
    if validation is not None:
        if (not isinstance(validation, dict) or set(validation) - {"argv", "kinds", "timeout_seconds"}
                or not isinstance(validation.get("argv"), list) or not validation["argv"]
                or not all(isinstance(x, str) and x for x in validation["argv"])
                or not isinstance(validation.get("kinds", ["execute", "goal"]), list)
                or any(not isinstance(k, str) or k not in {"execute", "plan", "coordinate", "supervise", "goal"} for k in validation.get("kinds", []))):
            raise Conflict("validation requires an operator-configured argv and valid task kinds")
        timeout = validation.get("timeout_seconds", 30)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise Conflict("validation.timeout_seconds must be finite and positive")
        config["validation"] = validation
    config["backend"] = document.get("backend", {"type": "codex"})
    if not isinstance(config["backend"], dict):
        raise Conflict("backend must be a configuration table")
    config["backend_profiles"] = document.get("backend_profiles", {})
    if not isinstance(config["backend_profiles"], dict):
        raise Conflict("backend_profiles must contain named configuration tables")
    for name, profile in config["backend_profiles"].items():
        if name == "default" or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", name) or not isinstance(profile, dict):
            raise Conflict("Use named backend profile tables; 'default' is reserved for [backend]")
        build_backend(profile)  # Validate without starting the executable.
    config["tools"] = document.get("tools", {})
    if set(config["tools"]) - {"allow_commands", "allowed_commands", "command_timeout_seconds"}:
        raise Conflict("Unknown tools configuration field")
    tools = config["tools"]
    if type(tools.get("allow_commands", False)) is not bool or not isinstance(tools.get("allowed_commands", []), list):
        raise Conflict("Invalid local command configuration")
    if not all(isinstance(x, str) and x for x in tools.get("allowed_commands", [])):
        raise Conflict("allowed_commands must contain executable names")
    timeout = tools.get("command_timeout_seconds", 60)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise Conflict("command_timeout_seconds must be finite and positive")
    mcp = document.get("mcp", {})
    if not isinstance(mcp, dict):
        raise Conflict("mcp must be a configuration table")
    if set(mcp) - {"enabled", "catalog", "servers", "python", "root", "timeout_seconds", "max_output_chars", "cache_calls", "cache_generation",
                   "blocked_tools", "path_allow_prefixes", "path_deny_markers"}:
        raise Conflict("Unknown mcp configuration field")
    if mcp:
        if type(mcp.get("enabled", False)) is not bool:
            raise Conflict("mcp.enabled must be true or false")
        if mcp.get("enabled"):
            if not isinstance(mcp.get("catalog"), str) or not mcp["catalog"]:
                raise Conflict("mcp.catalog must name the MCP server catalog JSON file")
            servers = mcp.get("servers")
            if not isinstance(servers, list) or not servers or not all(isinstance(s, str) and s for s in servers):
                raise Conflict("mcp.servers must be a non-empty list of server names")
            timeout = mcp.get("timeout_seconds", 600)
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
                raise Conflict("mcp.timeout_seconds must be finite and positive")
            max_output = mcp.get("max_output_chars", 12000)
            if type(max_output) is not int or max_output < 1000:
                raise Conflict("mcp.max_output_chars must be an integer >= 1000")
            if type(mcp.get("cache_calls", True)) is not bool:
                raise Conflict("mcp.cache_calls must be true or false")
            if type(mcp.get("cache_generation", False)) is not bool:
                raise Conflict("mcp.cache_generation must be true or false")
            for name in ("blocked_tools", "path_allow_prefixes", "path_deny_markers"):
                value = mcp.get(name, [])
                if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
                    raise Conflict(f"mcp.{name} must be a list of non-empty strings")
    config["mcp"] = mcp
    if "agents" in document:
        agents = document["agents"]
        if not isinstance(agents, list) or not 1 <= len(agents) <= config["max_agents"]:
            raise Conflict("Configure 1–max_agents initial workers; descendants are created at runtime")
        seen = set()
        for agent in agents:
            if not isinstance(agent, dict) or set(agent) - {"id", "backend"}:
                raise Conflict("Each agent has id and optional backend")
            aid = agent.get("id", "")
            if not isinstance(aid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", aid) or aid in seen:
                raise Conflict("Agent IDs must be unique filesystem-safe names")
            seen.add(aid)
            if "backend" in agent and not isinstance(agent["backend"], dict):
                raise Conflict("Agent backend must be a configuration table")
        config["agents"] = agents
    else:
        config["agents"] = [{"id": f"agent-{i+1}"} for i in range(config["workers"])]
    if config.get("native_runtime") and len(config["agents"]) != 1:
        raise Conflict("native_runtime starts with exactly one initial agent; it may spawn peers at runtime")
    if error := setup_error(organization, len(config["agents"]), config["max_agents"]):
        raise Conflict(error)
    config["protect_hidden_answers"] = config.get("protect_hidden_answers", False)
    if type(config["protect_hidden_answers"]) is not bool:
        raise Conflict("run.protect_hidden_answers must be true or false")
    config["shared_workspace"] = config.get("shared_workspace", False)
    if type(config["shared_workspace"]) is not bool:
        raise Conflict("run.shared_workspace must be true or false")
    if config["shared_workspace"] and config["protect_hidden_answers"]:
        raise Conflict("Shared workspaces cannot be combined with protect_hidden_answers")
    if config["protect_hidden_answers"]:
        if tools.get("allow_commands", False) or tools.get("allowed_commands", []):
            raise Conflict("Protected benchmark runs require tools.allow_commands=false and an empty allowed_commands list")
        profiles = [config["backend"], *config["backend_profiles"].values()]
        profiles.extend({**config["backend"], **agent.get("backend", {})} for agent in config["agents"])
        if any(profile.get("type") == "command" for profile in profiles):
            raise Conflict("Protected benchmark runs cannot use the command backend")
    return config


def initialize(args):
    root = Path(args.run_dir).resolve()
    if root.exists() and any(root.iterdir()):
        raise Conflict("Choose a new or empty run directory")
    text = Path(args.config).read_text(encoding="utf-8") if args.config else DEFAULT_CONFIG
    # Validate before creating a durable run.
    if args.config:
        config = load_config(args.config)
    else:
        config = {"max_tasks": 100, "max_agents": 8, "organization": "hybrid"}
    goal = Path(args.goal_file).read_text(encoding="utf-8") if args.goal_file else args.goal
    if not goal:
        raise Conflict("Provide --goal or --goal-file")
    raw_source = Path(args.input) if args.input else None
    if raw_source and raw_source.is_symlink():
        raise Conflict("Prepare an input directory without symbolic links")
    source = raw_source.resolve() if raw_source else None
    if source and (not source.exists() or (source.is_dir() and root.is_relative_to(source))):
        raise Conflict("Input must exist and cannot contain the run directory")
    # Reject links so copied input cannot silently expose files outside its tree.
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
    if snapshot["status"] == "completed":
        with runner_lock(root):
            store.export()
        return {"status": "completed", "run_dir": str(root), "result": str(root / "result.md")}
    backends = {a["id"]: build_backend({**config["backend"], **a.get("backend", {}),
                                         "_protect_hidden_answers": config["protect_hidden_answers"]})
                for a in config["agents"]}
    with runner_lock(root):
        return asyncio.run(Runner(store, config, backends).run())


def demo(args):
    root = Path(args.run_dir).resolve()
    store = Store(root)
    store.initialize(DEMO_GOAL, DEMO_ACCEPTANCE, max_agents=3)
    (root / "input").mkdir()
    (root / "input" / "venues.json").write_text(json.dumps(DEMO_INPUT, ensure_ascii=False, indent=2), encoding="utf-8")
    config = {"max_decisions": 250, "max_seconds": 20, "lease_seconds": 10, "idle_recheck_seconds": 0.05,
              "stall_seconds": 5, "max_agents": 3}
    with runner_lock(root):
        result = asyncio.run(Runner(store, config, {"agent-1": DemoBackend()},
                                    backend_factory=lambda _profile: DemoBackend()).run())
    result["demo"] = "scripted infrastructure check; no LLM calls and no claim of emergent organization"
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Task-neutral, self-organizing peer harness")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="Create a run with one shared goal and no fixed planner")
    init.add_argument("run_dir")
    group = init.add_mutually_exclusive_group()
    group.add_argument("--goal")
    group.add_argument("--goal-file")
    init.add_argument("--acceptance", required=True)
    init.add_argument("--input", help="Copy a UTF-8 file or directory into the shared input area")
    init.add_argument("--config")
    run = sub.add_parser("run", aliases=["resume"], help="Run or resume peers from durable state")
    run.add_argument("run_dir")
    run.add_argument("--config", help="Use this TOML file instead of the run's saved configuration")
    for name in ("status", "export"):
        sub.add_parser(name).add_argument("run_dir")
    events = sub.add_parser("events", help="Print recent structured events")
    events.add_argument("run_dir")
    events.add_argument("--limit", type=int, default=30)
    scripted = sub.add_parser("demo", help="Offline scripted protocol check (not an LLM experiment)")
    scripted.add_argument("run_dir")
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            result = initialize(args)
        elif args.command in {"run", "resume"}:
            result = run_team(args)
        elif args.command == "demo":
            result = demo(args)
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
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.command in {"run", "resume", "demo"} and result["status"] != "completed":
            return_code = 2
        else:
            return_code = 0
        if argv is None:
            raise SystemExit(return_code)
        return return_code
    except (Conflict, BackendError, OSError, ValueError) as exc:
        parser.exit(1, f"selforg: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "selforg: interrupted; state saved, use resume\n")
