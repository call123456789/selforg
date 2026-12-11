#!/usr/bin/env python3
"""Small coordination CLI used by native pi agents.

The harness still owns the Store; native agents call this CLI from bash to
list/create/claim/submit tasks, exchange messages, and submit the goal.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from selforg.store import Conflict, Store


def emit(value, code=0):
    print(json.dumps(value, ensure_ascii=False, default=str))
    raise SystemExit(code)


def read_content(args):
    if args.content_file:
        return Path(args.content_file).read_text(encoding="utf-8")
    if args.content is not None:
        return args.content
    raise Conflict("provide --content or --content-file")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--agent", required=True)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status")
    sub.add_parser("messages")

    p = sub.add_parser("list")
    p.add_argument("--all", action="store_true")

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
    p.add_argument("--mode", default="hybrid")
    p.add_argument("--lease-seconds", type=int, default=1800)

    p = sub.add_parser("spawn")
    p.add_argument("--key", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--brief", required=True)
    p.add_argument("--task", default=None)
    p.add_argument("--backend", default=None)

    p = sub.add_parser("claim")
    p.add_argument("--task", required=True)
    p.add_argument("--lease-seconds", type=int, default=1800)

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

    p = sub.add_parser("ack")
    p.add_argument("--id", type=int, action="append", required=True)

    args = parser.parse_args(argv)
    store = Store(Path(args.root))
    agent = args.agent
    try:
        if args.command == "preflight":
            skill_path = Path("/opt/selforg/selforg/skills/organization") / args.mode / "SKILL.md"
            skill_text = skill_path.read_text(encoding="utf-8") if skill_path.is_file() else ""
            store.log(agent, "skill_read", {"mode": args.mode, "path": str(skill_path),
                                            "chars": len(skill_text)})
            snap = store.snapshot(agent)
            task = next((t for t in snap["tasks"] if t.get("claimable")), None)
            claimed = None
            if task:
                store.activate_skill(agent, task["kind"])
                claimed = store.claim(agent, task["id"], lease_seconds=args.lease_seconds)
            emit({"skill_path": str(skill_path), "skill": skill_text[:16000],
                  "task": claimed, "claimable_before": task["id"] if task else None})
        if args.command == "status":
            snap = store.snapshot(agent)
            emit({"status": snap["status"], "goal": snap["goal"], "tasks": snap["tasks"],
                  "mine": snap["mine"], "messages": snap["messages"]})
        if args.command == "list":
            snap = store.snapshot(agent)
            tasks = snap["tasks"]
            if not args.all:
                tasks = [t for t in tasks if t["status"] not in {"done", "cancelled"}]
            emit({"goal": snap["goal"], "tasks": tasks, "mine": snap["mine"],
                  "agents": snap["agents"], "capacity": snap["capacity"]})
        if args.command == "get":
            snap = store.snapshot(agent)
            task = next((t for t in snap["tasks"] if t["id"] == args.task), None)
            if task is None:
                raise Conflict("task not found")
            emit(task)
        if args.command == "activate":
            store.activate_skill(agent, args.skill)
            emit({"ok": True, "skill": args.skill})
        if args.command == "create":
            store.activate_skill(agent, args.kind)
            task = store.create_task(agent, key=args.key, title=args.title,
                                     description=args.description,
                                     acceptance=args.acceptance, kind=args.kind)
            emit(task)
        if args.command == "spawn":
            emit(store.spawn(agent, key=args.key, reason=args.reason,
                             brief=args.brief, task_id=args.task,
                             backend=args.backend))
        if args.command == "claim":
            snap = store.snapshot(agent)
            task = next((t for t in snap["tasks"] if t["id"] == args.task), None)
            if task is None:
                raise Conflict("task not found")
            store.activate_skill(agent, task["kind"])
            emit(store.claim(agent, args.task, lease_seconds=args.lease_seconds))
        if args.command == "release":
            emit(store.release(agent, args.task, args.lease, args.reason))
        if args.command == "submit":
            content = read_content(args)
            emit(store.submit(agent, args.task, args.lease, content, args.summary,
                              args.evidence or None))
        if args.command == "goal-submit":
            content = read_content(args)
            emit(store.submit_goal(agent, content, args.summary, args.evidence or None))
        if args.command == "send":
            emit(store.send(agent, args.to, args.text))
        if args.command == "messages":
            snap = store.snapshot(agent)
            emit({"messages": snap["messages"]})
        if args.command == "ack":
            store.ack(agent, args.id)
            emit({"ok": True})
    except Conflict as exc:
        emit({"error": str(exc)}, 1)
    except Exception as exc:  # keep failures readable for the agent
        emit({"error": type(exc).__name__ + ": " + str(exc)}, 1)


if __name__ == "__main__":
    main()
