from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from selforg.coord import Board
from selforg.coord_cli import main
from selforg.store import Conflict, Store

REPO_ROOT = Path(__file__).resolve().parent.parent


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.store.initialize("Build a thing", "tests pass", max_agents=4, organization="hybrid")
        self.store.seed_agents([{"id": "agent-1", "backend_profile": "default"}], max_agents=4,
                              available_backends=["default", "claude"])
        self.board = Board(self.root, "agent-1")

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
        self.assertGreater(len(result["skill"]), 100)
        self.assertEqual(result["task"]["id"], task["id"])
        self.assertIn("lease", result["task"])
        self.assertEqual(result["claimable_before"], task["id"])

    def test_preflight_rejects_path_traversal_mode(self):
        with self.assertRaises(Conflict):
            self.board.preflight(mode="../../cli")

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
        goal = self.board.goal_submit(content="final answer", summary="goal done", evidence=["test"])
        self.assertTrue(goal)
        self.assertEqual(self.store.snapshot()["goal"]["status"], "done")
        with self.assertRaises(Conflict):
            self.board.get_task("task_missing")

    def test_spawn_uses_available_backends_and_budget(self):
        child = self.board.spawn("child-1", "parallel help", "check part", backend="claude")
        self.assertEqual(child["backend_profile"], "claude")
        with self.assertRaises(Conflict):
            self.board.spawn("child-2", "help", "brief", backend="nonexistent")
        strict = Board(self.root, "agent-1", max_tokens=10)
        self.store.record_usage("agent-1", {"input_tokens": 20, "output_tokens": 5})
        with self.assertRaises(Conflict):
            strict.spawn("child-3", "help", "brief")

    def test_skill_and_content_errors_are_conflicts(self):
        with self.assertRaises(Conflict):
            self.board.activate_skill("not-a-skill")
        with self.assertRaises(Conflict):
            self.board.submit("t", 1, summary="s")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        store = Store(self.root)
        store.initialize("Goal", "Accept", max_agents=2, organization="hybrid")
        store.seed_agents([{"id": "agent-1", "backend_profile": "default"}], max_agents=2)
        store.set_status("running")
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

    def test_legacy_root_script_works_from_unrelated_cwd(self):
        other_cwd = self.root / "nested" / "elsewhere"
        other_cwd.mkdir(parents=True)
        env = {**self._old_env, "SELFORG_ROOT": str(self.root), "SELFORG_AGENT_ID": "agent-1"}
        proc = subprocess.run([sys.executable, str(REPO_ROOT / "selforg_agent_cli.py"), "status"],
                              cwd=other_cwd, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["status"], "running")


if __name__ == "__main__":
    unittest.main()
