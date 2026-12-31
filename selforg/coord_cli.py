"""Task-board CLI for sub-harness agents (`python3 -m selforg.coord_cli`)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .coord import Board
from .store import Conflict


def emit(value, code=0):
    print(json.dumps(value, ensure_ascii=False, default=str))
    raise SystemExit(code)


def resolve_context(args):
    env_root = os.environ.get("SELFORG_ROOT")
    env_agent = os.environ.get("SELFORG_AGENT_ID")
    if env_root and args.root and Path(env_root).resolve() != Path(args.root).resolve():
        raise Conflict(f"--root {args.root!r} conflicts with SELFORG_ROOT environment ({env_root})")
    if env_agent and args.agent and env_agent != args.agent:
        raise Conflict(f"--agent {args.agent!r} conflicts with SELFORG_AGENT_ID environment ({env_agent})")
    root = env_root or args.root
    agent = env_agent or args.agent
    if not root or not agent:
        raise Conflict("run directory and agent identity required (set SELFORG_ROOT/SELFORG_AGENT_ID or pass --root/--agent)")
    return root, agent


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=None)
    parser.add_argument("--agent", default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status")
    sub.add_parser("messages")

    p = sub.add_parser("list")
    p.add_argument("--all", action="store_true")
    p.add_argument("--brief", action="store_true", help="Show compact ownership, time and message counts")

    p = sub.add_parser("get")
    p.add_argument("--task", required=True)

    p = sub.add_parser("activate")
    p.add_argument("--skill", required=True)

    p = sub.add_parser("create")
    p.add_argument("--key", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--description", required=True)
    p.add_argument("--acceptance", required=True)
    p.add_argument("--kind", default="execute")

    p = sub.add_parser("preflight")
    p.add_argument("--mode", default=None)
    p.add_argument("--lease-seconds", type=int, default=7200)

    p = sub.add_parser("spawn")
    p.add_argument("--key", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--brief", required=True)
    p.add_argument("--task", default=None)
    p.add_argument("--backend", default=None)

    p = sub.add_parser("claim")
    p.add_argument("--task", required=True)
    p.add_argument("--lease-seconds", type=int, default=7200)

    p = sub.add_parser("release")
    p.add_argument("--task", required=True)
    p.add_argument("--lease", type=int, required=True)
    p.add_argument("--reason", default="released")

    p = sub.add_parser("submit")
    p.add_argument("--task", required=True)
    p.add_argument("--lease", type=int, required=True)
    p.add_argument("--content", default=None)
    p.add_argument("--content-file", default=None)
    p.add_argument("--summary", required=True)
    p.add_argument("--evidence", action="append", default=[])

    p = sub.add_parser("goal-submit")
    p.add_argument("--content", default=None)
    p.add_argument("--content-file", default=None)
    p.add_argument("--summary", required=True)
    p.add_argument("--evidence", action="append", default=[])

    p = sub.add_parser("send")
    p.add_argument("--to", required=True)
    p.add_argument("--text", required=True)
    p.add_argument("--task", default=None)
    p.add_argument("--request", action="store_true")

    p = sub.add_parser("respond")
    p.add_argument("--id", type=int, required=True)
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--accept", action="store_true")
    choice.add_argument("--decline", action="store_true")
    p.add_argument("--text", required=True)

    p = sub.add_parser("wait")
    p.add_argument("--after-id", type=int, default=None)
    p.add_argument("--timeout-sec", type=float, default=20.0)

    p = sub.add_parser("ack")
    p.add_argument("--id", type=int, action="append", required=True)
    return parser


def run_command(board: Board, args) -> dict:
    cmd = args.command
    if cmd == "preflight":
        return board.preflight(mode=args.mode, lease_seconds=args.lease_seconds)
    if cmd == "status":
        return board.status()
    if cmd == "list":
        return board.list_tasks(all_tasks=args.all, brief=args.brief)
    if cmd == "get":
        return board.get_task(args.task)
    if cmd == "activate":
        return board.activate_skill(args.skill)
    if cmd == "create":
        return board.create_task(args.key, args.title, args.description, args.acceptance, kind=args.kind)
    if cmd == "spawn":
        return board.spawn(args.key, args.reason, args.brief, task_id=args.task, backend=args.backend)
    if cmd == "claim":
        return board.claim(args.task, lease_seconds=args.lease_seconds)
    if cmd == "release":
        return board.release(args.task, args.lease, args.reason)
    if cmd == "submit":
        return board.submit(args.task, args.lease, args.content, args.content_file, args.summary, args.evidence or None)
    if cmd == "goal-submit":
        return board.goal_submit(args.content, args.content_file, args.summary, args.evidence or None)
    if cmd == "send":
        return board.send(args.to, args.text, task_id=args.task, request=args.request)
    if cmd == "respond":
        return board.respond(args.id, args.accept, args.text)
    if cmd == "wait":
        return board.wait(after_event_id=args.after_id, timeout=args.timeout_sec)
    if cmd == "messages":
        return board.messages()
    if cmd == "ack":
        return board.ack(args.id)
    raise Conflict(f"unknown command {cmd!r}")


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        root, agent = resolve_context(args)
        board = Board(root, agent)
        emit(run_command(board, args))
    except Conflict as exc:
        emit({"error": str(exc)}, 1)
    except Exception as exc:
        emit({"error": type(exc).__name__ + ": " + str(exc)}, 1)


if __name__ == "__main__":
    main()
