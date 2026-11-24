"""Durable working context: action history plus deduplicated source material.

The backend can be replaced or restarted without losing what an agent has read,
written, or decided. Limits evict whole records and expose omissions explicitly.
"""
from __future__ import annotations

import json

SOURCE_CHARS = 96000
HISTORY_CHARS = 16000
HISTORY_TURNS = 16


class AgentContext:
    def __init__(self, store, agent):
        self.store, self.agent = store, agent
        self.state = store.context(agent)
        if not self.state:
            self.state = {"turns": [], "sources": {}, "omitted_sources": [], "omitted_turns": 0}
            # Old runs already persisted tool results, but not action arguments.
            for item in store.memory(agent):
                self._record(item["action"], {}, "", item["result"])

    def record(self, action, arguments, reason, result):
        self._record(action, arguments, reason, result)
        self.store.context(self.agent, self.state)

    def _source(self, key, result):
        sources = self.state["sources"]
        sources.pop(key, None)
        if len(result.get("content", "")) > SOURCE_CHARS:
            self.state["omitted_sources"].append({"source": key, "total_chars": result.get("total_chars")})
            self.state["omitted_sources"] = self.state["omitted_sources"][-20:]
            return key
        sources[key] = result
        while sum(len(v.get("content", "")) for v in sources.values()) > SOURCE_CHARS:
            removed, value = next(iter(sources.items()))
            del sources[removed]
            self.state["omitted_sources"].append({"source": removed, "total_chars": value.get("total_chars")})
        self.state["omitted_sources"] = self.state["omitted_sources"][-20:]
        return key

    def _record(self, action, arguments, reason, result):
        args, outcome = dict(arguments), dict(result)
        turns = self.state["turns"]
        if action == "read_files" and isinstance(outcome.get("files"), list):
            indexed = []
            for item in outcome["files"]:
                key = f'{item["path"]}@{item.get("offset", 0)}'
                self._source(key, item)
                indexed.append({**{k: v for k, v in item.items() if k != "content"}, "content_source": key})
            outcome["files"] = indexed
        if action in {"read_file", "read_artifact"} and isinstance(outcome.get("content"), str):
            location = outcome.get("path") or outcome.get("id") or args.get("path") or args.get("artifact_id")
            key = f'{location}@{outcome.get("offset", 0)}'
            self._source(key, dict(outcome))
            outcome.pop("content")
            outcome["content_source"] = key
        if isinstance(args.get("content"), (dict, list)):
            args["content"] = json.dumps(args["content"], ensure_ascii=False)
        if isinstance(args.get("content"), str):
            content = args.pop("content")
            # Only a successful write/submit yields a path-like source key. A
            # failed attempt stays a composed reference so the attempted path
            # can never be mistaken for a real file later.
            artifact_id = outcome.get("artifact_id")
            written = outcome.get("path") if action == "write_file" else None
            location = artifact_id or written
            key = f"{location}@0" if location else f"composed:{args.get('task_id', 'goal')}:{len(turns) + 1}"
            self._source(key, {"path": location or key, "content": content,
                               "total_chars": len(content), "truncated": False})
            args["content_ref"] = key
        turn = {"action": action, "arguments": args, "reason": reason[:1000], "result": outcome}
        serialized = json.dumps(turn, ensure_ascii=False)
        if len(serialized) > HISTORY_CHARS:
            key = f'action-record:{self.state["omitted_turns"] + len(turns) + 1}'
            self._source(key, {"content": serialized, "total_chars": len(serialized), "truncated": False})
            turn = {"action": action, "record_source": key,
                    "result": {"record_source": key, "instruction": "Full action/result is in sources; if omitted, request a smaller page or extract."}}
        turns.append(turn)
        while len(turns) > HISTORY_TURNS or (len(turns) > 1 and len(json.dumps(turns, ensure_ascii=False)) > HISTORY_CHARS):
            turns.pop(0)
            self.state["omitted_turns"] += 1

    def render(self, *, include_inputs=True):
        # Keep input bodies in durable storage, but do not resend them during
        # idle coordination. A fresh read is delivered once even before a claim;
        # claiming work restores all cached inputs without another file read.
        state = self.state
        if not include_inputs:
            fresh = set()
            if state["turns"]:
                last = state["turns"][-1]
                result = last["result"]
                if last["action"] == "read_file":
                    fresh.add(result.get("content_source"))
                elif last["action"] == "read_files":
                    fresh.update(item.get("content_source") for item in result.get("files", []))
            sources = {}
            for key, value in state["sources"].items():
                if key.startswith("input/") and key not in fresh:
                    sources[key] = {**{k: v for k, v in value.items() if k != "content"}, "content_deferred": True}
                else:
                    sources[key] = value
            state = {**state, "sources": sources}
        return json.dumps(state, ensure_ascii=False, separators=(",", ":"))
