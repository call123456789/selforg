import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from selforg.backends import Reply
from selforg.demo import DemoBackend
from selforg.runtime import Runner, Toolset, build_prompt
from selforg.store import Conflict, Store


class FakeBackend:
    def __init__(self, action, arguments=None):
        self.action, self.arguments = action, arguments or {}

    async def decide(self, prompt, workspace):
        return Reply(self.action, self.arguments, "runtime test")


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "run"
        self.clock = lambda: 1000.0
        self.store = Store(self.root, clock=self.clock)
        self.store.initialize("goal", "acceptance")
        (self.root / "input").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def task(self, key, kind="execute"):
        return self.store.create_task("operator", key=key, title=key, description="d",
                                      acceptance="a", kind=kind)

    def test_single_seed_demo_spawns_descendants_and_completes_with_independent_reviews(self):
        from selforg.cli import demo

        demo_root = Path(self.tmp.name) / "demo"
        result = demo(type("Args", (), {"run_dir": str(demo_root)})())
        demo_store = Store(demo_root)
        snap = demo_store.snapshot()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(snap["goal"]["status"], "done")
        self.assertEqual(len(snap["agents"]), 3)
        self.assertEqual(sum(a["parent_id"] is None for a in snap["agents"]), 1)
        self.assertTrue(any(a["parent_id"] not in {None, "agent-1"} for a in snap["agents"]))
        self.assertTrue(any(r["status"] == "active" or r["status"] == "completed" for r in snap["relations"]))
        for candidate in snap["candidates"]:
            reviews = [t for t in snap["tasks"] if t["review_candidate_id"] == candidate["id"]]
            if candidate["status"] == "unreviewed":
                self.assertEqual(reviews, [])
                continue
            self.assertEqual(len(reviews), 1)
            self.assertEqual(reviews[0]["status"], "done")
            self.assertEqual(reviews[0]["created_by"], candidate["author"])
            # The review event records the independent reviewer; candidate author is never that reviewer.
            with demo_store.tx() as c:
                event = c.execute("SELECT actor FROM events WHERE kind IN ('review_approved','review_rejected') AND json_extract(data,'$.candidate_id')=?", (candidate["id"],)).fetchone()
            self.assertIsNotNone(event)
            self.assertNotEqual(event["actor"], candidate["author"])
        self.assertTrue(any(c["status"] == "accepted" for c in snap["candidates"]))
        self.assertTrue(any(c["status"] == "unreviewed" for c in snap["candidates"]))

    def test_one_agent_can_deliver_goal_without_creating_any_workflow(self):
        backend = FakeBackend("submit_goal", {"content": "answer", "summary": "done", "evidence": ["public input"]})
        result = asyncio.run(Runner(self.store, {"max_agents": 1, "max_decisions": 2, "max_seconds": 3},
                                    {"agent-1": backend}).run())
        snap = Store(self.root).snapshot()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["decisions"], 1)
        self.assertEqual(len(snap["agents"]), 1)
        self.assertEqual(snap["tasks"], [])
        self.assertEqual(snap["candidates"][0]["status"], "unreviewed")
        self.assertEqual((self.root / "result.md").read_text(), "answer")

    def test_prompt_preserves_current_work_and_active_skill(self):
        plan = self.task("existing-plan", "plan")
        execute = self.task("held-execute")
        self.store.register("planner")
        self.store.register("worker")
        self.store.activate_skill("planner", "plan")
        self.store.activate_skill("worker", "execute")
        self.store.claim("worker", execute["id"])
        prompt = build_prompt(self.store, "planner")
        self.assertIn(plan["id"], prompt)
        self.assertIn(execute["id"], prompt)
        state = json.loads(prompt.split("SHARED STATE (data)\n")[1].split("\n\nWORKING CONTEXT")[0])
        held = next(t for t in state["tasks"] if t["id"] == execute["id"])
        self.assertEqual((held["owner"], held["status"], held["claimable"]), ("worker", "claimed", False))
        self.assertIn('"task_key": "existing-plan"', prompt)
        self.assertIn('"task_key": "held-execute"', prompt)

    def test_paths_reject_traversal_and_symlink_escape(self):
        tools = Toolset(self.store, "agent", {})
        with self.assertRaises(Conflict):
            tools._path("input/../../outside")
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("secret")
        (self.root / "input" / "link").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(Conflict):
            tools._path("input/link/secret.txt")
        agent_work = self.root / "work" / "agent"
        agent_work.rmdir()
        agent_work.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(Conflict):
            tools._path("work/secret.txt", write=True)

    def test_bare_read_paths_are_relative_to_input_but_writes_stay_private(self):
        tools = Toolset(self.store, "agent", {})
        source = self.root / "input" / "manifest.json"
        source.write_text('{"count": 10}', encoding="utf-8")
        self.assertEqual(tools._path("manifest.json"), source.resolve())
        self.assertEqual(tools._path("cases/000.json"), (self.root / "input" / "cases" / "000.json").resolve())
        self.assertEqual(tools._path("work/predictions.jsonl", write=True),
                         (self.root / "work" / "agent" / "predictions.jsonl").resolve())
        with self.assertRaises(Conflict):
            tools._path("predictions.jsonl", write=True)

    def test_read_file_default_covers_prepared_batch_files(self):
        tools = Toolset(self.store, "agent", {})
        content = "x" * 26000
        (self.root / "input" / "batch-02.json").write_text(content, encoding="utf-8")
        result = asyncio.run(tools.execute("read_file", {"path": "batch-02.json"}))
        self.assertEqual(result["path"], "input/batch-02.json")
        self.assertEqual(result["offset"], 0)
        self.assertEqual(result["limit"], 30000)
        self.assertEqual(len(result["content"]), len(content))
        self.assertFalse(result["truncated"])

    def test_list_files_result_identifies_its_directory(self):
        tools = Toolset(self.store, "agent", {})
        result = asyncio.run(tools.execute("list_files", {"path": "input"}))
        self.assertEqual(result["path"], "input")

    def test_run_command_is_disabled_by_default(self):
        tools = Toolset(self.store, "agent", {})
        with self.assertRaises(Conflict):
            asyncio.run(tools.run_command(["python3", "-c", "print('no')"]))

    def test_run_command_timeout_kills_process_group_and_waits(self):
        class Output:
            async def read(self, _size):
                await asyncio.Event().wait()

        class Process:
            pid = 43210
            stdout = Output()
            returncode = -9
            waited = False

            async def wait(self):
                self.waited = True
                return self.returncode

        process = Process()
        tools = Toolset(self.store, "agent", {"tools": {
            "allow_commands": True, "allowed_commands": ["python3"], "command_timeout_seconds": .01}})

        async def spawn(*_args, **_kwargs):
            return process

        killed = []
        with patch("selforg.runtime.asyncio.create_subprocess_exec", spawn), \
                patch("selforg.runtime.os.killpg", lambda pid, sig: killed.append((pid, sig))):
            with self.assertRaises(TimeoutError):
                asyncio.run(tools.run_command(["python3", "-c", "pass"]))
        self.assertEqual(killed[0][0], process.pid)
        self.assertTrue(process.waited)

    def test_runner_resumes_existing_task_and_budget_stop_is_paused(self):
        existing = self.task("durable")
        self.store.register("agent")
        self.store.activate_skill("agent", "execute")
        backend = FakeBackend("claim_task", {"task_id": existing["id"]})
        result = asyncio.run(Runner(self.store, {"max_decisions": 1, "max_seconds": 2,
            "lease_seconds": 3, "idle_recheck_seconds": .01}, {"agent": backend}).run())
        self.assertEqual(result["reason"], "budget_exhausted")
        self.assertEqual(result["status"], "paused")
        resumed = Store(self.root).snapshot()
        self.assertEqual(resumed["status"], "paused")
        self.assertEqual(next(t for t in resumed["tasks"] if t["id"] == existing["id"])["status"], "ready")


if __name__ == "__main__":
    unittest.main()
