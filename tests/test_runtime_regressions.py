import asyncio
import tempfile
import unittest
from pathlib import Path

from selforg.backends import Reply, ReplyParseError
from selforg.runtime import Runner, Toolset
from selforg.store import Conflict, Store


class GatedBackend:
    def __init__(self, gate, ready):
        self.gate, self.ready = gate, ready

    async def decide(self, prompt, workspace):
        self.ready.set()
        await self.gate.wait()
        return Reply("write_note", {"type": "observation", "summary": "in-flight reply recorded"}, "finish current reply")


class RuntimeRegressionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "run"
        self.store = Store(self.root)
        self.store.initialize("goal", "acceptance")
        (self.root / "input").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    async def test_budget_stop_drains_another_inflight_reply(self):
        self.store.register("one")
        self.store.register("two")
        gate = asyncio.Event()
        ready = [asyncio.Event(), asyncio.Event()]
        runner = Runner(self.store, {"max_decisions": 2, "max_seconds": 5, "lease_seconds": 2}, {
            "one": GatedBackend(gate, ready[0]), "two": GatedBackend(gate, ready[1]),
        })
        runner.prepare_roster()
        tasks = [asyncio.create_task(runner.worker(agent, runner.backends[agent])) for agent in runner.backends]
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in ready)), timeout=2)
        gate.set()
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=2)
        notes = self.store.snapshot()["notes"]
        self.assertGreaterEqual(sum(n["summary"] == "in-flight reply recorded" for n in notes), 2)

    async def test_explicit_stale_lease_is_not_replaced_by_automatic_lease(self):
        now = [1000.0]
        store = Store(self.root, clock=lambda: now[0])
        for agent in ("alice", "bob", "operator"):
            store.register(agent)
        store.activate_skill("alice", "execute")
        store.activate_skill("bob", "execute")
        task = store.create_task("operator", key="fence", title="Fence", description="d", acceptance="a", kind="execute")
        old = store.claim("alice", task["id"], lease_seconds=1)
        now[0] += 2
        store.claim("bob", task["id"])
        tools = Toolset(store, "alice", {})
        with self.assertRaises(Conflict):
            await tools.execute("submit", {"task_id": task["id"], "lease": old["lease"], "content": "stale", "summary": "stale", "evidence": []})
        self.assertEqual(store.snapshot()["candidates"], [])


if __name__ == "__main__":
    unittest.main()


class InvalidReplyRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "run"
        self.store = Store(self.root)
        self.store.initialize("goal", "acceptance")
        (self.root / "input").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    async def test_invalid_action_reply_is_retried_without_becoming_backend_outage(self):
        class BadThenGood:
            calls = 0

            async def decide(self, prompt, workspace):
                self.calls += 1
                if self.calls == 1:
                    raise ReplyParseError("backend JSON must contain action:string and arguments:object")
                return Reply("submit_goal", {"content": "answer", "summary": "done",
                                             "evidence": ["public input"]})

        backend = BadThenGood()
        result = await Runner(self.store, {
            "max_agents": 1, "max_decisions": 3, "max_seconds": 5,
            "max_backend_failures": 1, "idle_recheck_seconds": .01,
        }, {"agent-1": backend}).run()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(backend.calls, 2)
        with self.store.tx() as c:
            kinds = [r[0] for r in c.execute("SELECT kind FROM events")]
        self.assertIn("format_error", kinds)
        self.assertNotIn("backend_error", kinds)
