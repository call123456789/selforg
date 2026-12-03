import asyncio
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from selforg.backends import NativeBackend, Reply, ReplyParseError
from selforg.runtime import Runner, Toolset
from selforg.store import Conflict, Store


class CollaborationV2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "run")
        self.store.initialize("Improve a public program", "Check the actual output")
        self.store.seed_agents([{"id": "agent-1", "backend_profile": "default"}],
                               max_agents=2, available_backends=["default"])
        self.tools = Toolset(self.store, "agent-1", {"shared_workspace": True})

    def tearDown(self):
        self.tmp.cleanup()

    def test_large_file_submission_is_immutable_and_does_not_inline_content(self):
        content = b"a" * 1500000
        (self.tools.workspace / "candidate.bin").write_bytes(content)
        result = asyncio.run(self.tools.execute("submit_goal", {
            "content_path": "work/candidate.bin", "summary": "Candidate", "evidence": ["tested"]}))
        artifact = self.store.read_artifact("agent-1", result["artifact_id"])["content"]
        self.assertLess(len(artifact), 1000)
        self.assertIn(hashlib.sha256(content).hexdigest(), artifact)
        (self.tools.workspace / "candidate.bin").write_bytes(b"changed")
        snapshot = self.store.root / "artifacts/files" / hashlib.sha256(content).hexdigest()
        self.assertEqual(snapshot.read_bytes(), content)

    def test_files_reject_input_and_traversal(self):
        for path in ["input/secret", "work/../../outside"]:
            with self.assertRaises(Conflict):
                asyncio.run(self.tools.execute("submit_goal", {
                    "files": [path], "summary": "bad", "evidence": []}))

    def test_run_python_uses_same_overridable_command_boundary(self):
        captured = []
        async def sandbox(argv):
            captured.append(argv)
            return {"exit_code": 0, "output": "ok"}
        self.tools.run_command = sandbox
        result = asyncio.run(self.tools.execute("run_python", {"code": "print('hello')"}))
        self.assertEqual(captured, [["python3", "-c", "print('hello')"]])
        self.assertEqual(result["output"], "ok")

    def test_truncated_reply_retains_usage_and_stop_reason(self):
        raw = json.dumps({"type": "message_end", "message": {"role": "assistant",
            "content": [], "stopReason": "length", "usage": {"input": 20, "output": 4096}}})
        async def invoke(*args, **kwargs):
            return raw
        with patch("selforg.backends._invoke", invoke):
            with self.assertRaises(ReplyParseError) as raised:
                asyncio.run(NativeBackend("pi").decide("prompt", self.tools.workspace))
        self.assertEqual(raised.exception.usage["output_tokens"], 4096)
        self.assertEqual(raised.exception.stop_reason, "length")

    def test_delegate_runs_child_with_claim_then_parent_delivers(self):
        store = self.store
        delegated = []
        class Parent:
            replayed = False
            async def decide(self, prompt, workspace):
                snap = store.snapshot("agent-1")
                if not snap["tasks"] or (snap["tasks"][0]["status"] == "done" and not self.replayed):
                    self.replayed = bool(snap["tasks"])
                    return Reply("delegate_task", {"key": "critic", "title": "Check baseline",
                        "description": "Inspect the public baseline", "acceptance": "A concrete finding",
                        "kind": "supervise"})
                if snap["tasks"][0]["status"] != "done":
                    return Reply("wait", {"reason": "Peer is checking"})
                return Reply("submit_goal", {"content": "Integrated peer finding", "summary": "done",
                                             "evidence": ["peer report"]})
        class Child:
            async def decide(self, prompt, workspace):
                snap = store.snapshot()
                child = next(a for a in snap["agents"] if a["parent_id"])
                mine = store.snapshot(child["id"])["mine"]
                delegated.append(mine[0]["id"])
                return Reply("submit", {"task_id": mine[0]["id"], "content": "Actual public baseline finding",
                                         "summary": "checked", "evidence": ["visible input"]})
        result = asyncio.run(Runner(store, {"max_agents": 2, "max_decisions": 12, "max_seconds": 5,
            "shared_workspace": True}, {"agent-1": Parent()}, backend_factory=lambda profile: Child()).run())
        with store.tx() as c:
            debug = [tuple(r) for r in c.execute("SELECT kind,data FROM events")]
        self.assertEqual(result["status"], "completed", str(result) + str(debug))
        self.assertEqual(len(delegated), 1)
        self.assertEqual(len(store.snapshot()["agents"]), 2)
        self.assertEqual(len(store.snapshot()["tasks"]), 1)


if __name__ == "__main__":
    unittest.main()
