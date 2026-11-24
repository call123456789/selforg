"""Optional operator-owned acceptance checks, separate from agent tools.

The checker receives one JSON document on stdin and returns JSON on stdout. It
may inspect public input, but never receives credentials or hidden answer keys
from the harness. Agents cannot choose the command or change this policy.
"""
from __future__ import annotations

import json
from pathlib import Path

from .backends import _invoke, BackendError
from .store import Conflict


async def validate(config, root, task, content):
    if not config or task["kind"] not in config.get("kinds", ["execute", "goal"]):
        return None
    payload = json.dumps({"task": task, "content": content, "input_dir": str(Path(root) / "input")}, ensure_ascii=False)
    try:
        raw = await _invoke(config["argv"], payload, root, config.get("timeout_seconds", 30), True)
        result = json.loads(raw)
    except (BackendError, ValueError) as exc:
        raise Conflict(f"Acceptance checker failed: {exc}") from exc
    if not isinstance(result, dict) or type(result.get("ok")) is not bool:
        raise Conflict("Acceptance checker must return an object with ok:boolean")
    if not result["ok"]:
        raise Conflict("Acceptance check: " + str(result.get("error", "artifact rejected"))[:3000])
    return str(result.get("summary", "Acceptance checks passed"))[:2000]
