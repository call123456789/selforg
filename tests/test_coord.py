from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from selforg.coord import Board
from selforg.coord_cli import main
from selforg.state_port import InMemoryStateBackend, SQLiteStateBackend, StateBackend
from selforg.store import Conflict

REPO_ROOT = Path(__file__).resolve().parent.parent


class BoardContractMixin:
    backend_factory = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.backend = self.backend_factory()
        self.assertIsInstance(self.backend, StateBackend)
        self.backend.initialize("Build a thing", "tests pass", max_agents=4, organization="hybrid")
        self.backend.seed_agents([{"id": "agent-1", "backend_profile": "default"}], max_agents=4,
                                available_backends=["default", "claude"])
        self.board = Board(self.backend, "agent-1")

    def tearDown(self):
        self.tmp.cleanup()

    def test_preflight_reads_package_skill_and_claims(self):
        task = self.board.create_task("k1", "do part", "desc", "ok", kind="execute")
        result = self.board.preflight()
        self.assertEqual(result["mode"], "hybrid")
        self.assertIn("hybrid", Path(result["skill_path"]).parts)
        self.assertTrue(result["skill_path"].startswith(str(REPO_ROOT)))
        self.assertIn("Hybrid runbook", result["skill"])
        self.assertIn("selforg.coord_cli", result["skill"])
        self.assertNotIn("/opt/selforg", result["skill"])
        self.assertEqual(result["task"]["id"], task["id"])
        self.assertIn("lease", result["task"])

    def test_preflight_rejects_path_traversal_mode(self):
        with self.assertRaises(Conflict):
            self.board.preflight(mode="../../cli")

    def test_direct_invitation_does_not_claim_unrelated_task(self):
        entry = self.board.create_task("root", "integrate", "shared", "ok")
        peer = self.board.spawn("parallel", "own an output", "check a separate component")
        invited = Board(self.backend, peer["id"])
        result = invited.preflight()
        self.assertEqual(Path(result["skill_path"]).name, "peer.md")
        self.assertIn("invited peer", result["skill"])
        self.assertIsNone(result["task"])
        self.assertIsNone(result["claimable_before"])
        self.assertTrue(self.board.get_task(entry["id"])["claimable"])
        # Explicit choice is still available to a peer.
        self.assertEqual(invited.claim(entry["id"])["owner"], peer["id"])

    def test_invitee_claims_assigned_task_only_and_can_reread_guide(self):
        other = self.board.create_task("first", "other", "not assigned", "ok")
        own = self.board.create_task("second", "mine", "assigned", "ok")
        peer = self.board.spawn("parallel", "scope", "own second", task_id=own["id"])
        invited = Board(self.backend, peer["id"])
        self.assertEqual(invited.preflight()["task"]["id"], own["id"])
        self.assertIsNone(invited.preflight()["task"])
        self.assertTrue(self.board.get_task(other["id"])["claimable"])
        self.assertEqual(self.board.preflight()["task"]["id"], other["id"])

    def test_brief_view_is_read_only_and_preserves_unread_messages(self):
        entry = self.board.create_task("root", "integrate", "private details", "ok")
        self.board.claim(entry["id"])
        peer = self.board.spawn("parallel", "own an output", "x" * 220)
        Board(self.backend, peer["id"]).send("agent-1", "check this")
        with patch.dict(os.environ, SELFORG_TEAM_DEADLINE=str(time.monotonic() - 1)):
            brief = self.board.list_tasks(brief=True)
        self.assertEqual(brief["seconds_remaining"], 0)
        self.assertEqual(brief["unread"], 1)
        self.assertEqual(brief["mine"], [entry["id"]])
        self.assertEqual(brief["tasks"][0]["owner"], "agent-1")
        self.assertNotIn("description", brief["tasks"][0])
        self.assertLess(len(brief["agents"][1]["brief"]), 220)
        self.assertEqual(len(self.board.messages()["messages"]), 1)
        self.assertEqual(self.board.list_tasks()["tasks"][0]["description"], "private details")

    def test_task_lifecycle_and_goal_delivery(self):
        task = self.board.create_task("t1", "title", "desc", "accept", kind="execute")
        claimed = self.board.claim(task["id"], lease_seconds=300)
        self.assertEqual(claimed["status"], "claimed")
        extra = self.board.create_task("t2", "title2", "desc", "accept", kind="execute")
        with self.assertRaises(Conflict):
            self.board.claim(extra["id"])
        submitted = self.board.submit(task["id"], claimed["lease"], content="deliverable body",
                                      summary="done", evidence=["checked"])
        self.assertTrue(submitted)
        with self.assertRaises(Conflict):
            self.board.goal_submit(content="early", summary="should fail")
        extra_claimed = self.board.claim(extra["id"])
        self.board.submit(extra["id"], extra_claimed["lease"], content="extra body", summary="extra done")
        self.board.goal_submit(content="final answer", summary="goal done", evidence=["test"])
        self.assertEqual(self.backend.snapshot()["goal"]["status"], "done")
        with self.assertRaises(Conflict):
            self.board.get_task("task_missing")

    def test_spawn_uses_available_backends_and_budget(self):
        child = self.board.spawn("child-1", "parallel help", "check part", backend="claude")
        self.assertEqual(child["backend_profile"], "claude")
        with self.assertRaises(Conflict):
            self.board.spawn("child-2", "help", "brief", backend="nonexistent")
        strict = Board(self.backend, "agent-1", max_tokens=10)
        self.backend.record_usage("agent-1", {"input_tokens": 20, "output_tokens": 5})
        with self.assertRaises(Conflict):
            strict.spawn("child-3", "help", "brief")

    def test_skill_and_content_errors_are_conflicts(self):
        with self.assertRaises(Conflict):
            self.board.activate_skill("not-a-skill")
        with self.assertRaises(Conflict):
            self.board.submit("t", 1, summary="s")

    def test_message_request_respond_and_broadcast(self):
        task = self.board.create_task("req-task", "module work", "desc", "accept")
        self.board.spawn("p1", "peer", "peer brief")
        peer_id = next(a["id"] for a in self.backend.snapshot()["agents"] if a["id"] != "agent-1")
        sent = self.board.send(peer_id, "review my module?", task_id=task["id"], request=True)
        self.assertTrue(sent["message_ids"])
        self.board.send("*", "broadcast notice")
        peer_board = Board(self.backend, peer_id)
        msgs = peer_board.messages()["messages"]
        self.assertTrue(any(m["text"] == "review my module?" for m in msgs))
        req = next(m for m in msgs if m.get("request"))
        out = peer_board.respond(req["id"], True, "accepted")
        self.assertTrue(out)
        self.assertEqual(peer_board.ack([req["id"]])["ok"], True)

    def test_wait_wakes_on_new_activity(self):
        peer_board = Board(self.backend, "agent-1")
        start_id = self.backend.latest_event_id()
        t0 = time.monotonic()
        thread = threading.Timer(0.2, lambda: self.backend.log("test", "ping", {}))
        thread.start()
        result = self.board.wait(after_event_id=start_id, timeout=5.0)
        thread.join()
        self.assertTrue(result["changed"])
        self.assertGreater(result["latest_event_id"], start_id)
        self.assertLess(time.monotonic() - t0, 3.0)

    def test_wait_times_out_quietly_when_no_activity(self):
        result = self.board.wait(timeout=0.3)
        self.assertFalse(result["changed"])


class SQLiteBoardContractTests(BoardContractMixin, unittest.TestCase):
    def backend_factory(self):
        return SQLiteStateBackend(self.base / "sqlite")


class InMemoryBoardContractTests(BoardContractMixin, unittest.TestCase):
    def backend_factory(self):
        return InMemoryStateBackend()


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        backend = SQLiteStateBackend(self.root)
        backend.initialize("Goal", "Accept", max_agents=2, organization="hybrid")
        backend.seed_agents([{"id": "agent-1", "backend_profile": "default"}], max_agents=2)
        backend.set_status("running")
        self._old_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._old_env)
        self.tmp.cleanup()

    def call_main(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                main(argv)
            except SystemExit as exc:
                code = exc.code
            else:
                code = 0
        return code, json.loads(buf.getvalue())

    def test_env_identity_and_mismatch_guard(self):
        os.environ["SELFORG_ROOT"] = str(self.root)
        os.environ["SELFORG_AGENT_ID"] = "agent-1"
        code, out = self.call_main(["list"])
        self.assertEqual(code, 0)
        self.assertEqual(out["goal"]["status"], "ready")
        code, out = self.call_main(["--agent", "agent-2", "list"])
        self.assertEqual(code, 1)
        self.assertIn("SELFORG_AGENT_ID", out["error"])
        code, out = self.call_main(["--root", "/tmp", "list"])
        self.assertEqual(code, 1)
        self.assertIn("SELFORG_ROOT", out["error"])

    def test_module_coord_cli_works_from_unrelated_cwd(self):
        other_cwd = self.root / "nested" / "elsewhere"
        other_cwd.mkdir(parents=True)
        env = {**self._old_env, "PYTHONPATH": str(REPO_ROOT),
               "SELFORG_ROOT": str(self.root), "SELFORG_AGENT_ID": "agent-1"}
        proc = subprocess.run([sys.executable, "-m", "selforg.coord_cli", "status"],
                              cwd=other_cwd, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["status"], "running")


if __name__ == "__main__":
    unittest.main()
