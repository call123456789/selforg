import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from selforg.backends import Reply
from selforg.cli import DEFAULT_CONFIG, load_config
from selforg.runtime import Runner, recovery_hint
from selforg.store import Conflict, Store


def shared_state(prompt):
    return json.loads(prompt.split("SHARED STATE (data)\n")[1].split("\n\nWORKING CONTEXT")[0])


class WaitingBackend:
    def __init__(self, deliver):
        self.deliver = deliver
        self.seen_recovery = []

    async def decide(self, prompt, workspace):
        state = shared_state(prompt)
        self.seen_recovery.append(state.get("recovery"))
        if self.deliver and state.get("recovery"):
            if state["mine"]:
                return Reply("submit", {"task_id": state["mine"][0]["id"], "content": "answer",
                                        "summary": "done", "evidence": ["input"]}, "recover held work")
            return Reply("submit_goal", {"content": "final", "summary": "done",
                                         "evidence": ["task"]}, "recover delivery")
        return Reply("wait", {"reason": "waiting"}, "wait")


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "run"
        self.store = Store(self.root)
        self.store.initialize("goal", "acceptance")
        (self.root / "input").mkdir()
        self.store.seed_agents([{"id": "agent-1", "backend_profile": "default"}])
        self.task = self.store.create_task(
            "operator", key="work", title="Work", description="d", acceptance="a", kind="execute")
        self.store.activate_skill("agent-1", "execute")
        self.store.claim("agent-1", self.task["id"])

    def tearDown(self):
        self.tmp.cleanup()

    def config(self, *, recoveries=2):
        return {"max_decisions": 40, "max_seconds": 3, "lease_seconds": 2, "stall_seconds": .05,
                "idle_recheck_seconds": .01, "max_stall_recoveries": recoveries}

    async def test_waiting_holder_is_nudged_then_finishes_the_handoff(self):
        backend = WaitingBackend(deliver=True)
        result = await Runner(self.store, self.config(), {"agent-1": backend}).run()
        self.assertEqual((result["status"], result["reason"]), ("completed", "completed"))
        self.assertGreaterEqual(result["recoveries"], 1)
        self.assertTrue(any(state and "Claimed work" in state["message"] for state in backend.seen_recovery))
        self.assertIsNone(self.store.recovery())

    async def test_recovery_is_bounded_when_the_agent_keeps_waiting(self):
        backend = WaitingBackend(deliver=False)
        result = await Runner(self.store, self.config(recoveries=2), {"agent-1": backend}).run()
        self.assertEqual((result["status"], result["reason"]), ("paused", "stalled"))
        self.assertEqual(result["recoveries"], 2)
        self.assertEqual(sum(bool(state) for state in backend.seen_recovery), 2)

    async def test_pure_idle_gets_bounded_recovery_before_stalling(self):
        clean = Store(Path(self.tmp.name) / "idle")
        clean.initialize("goal", "acceptance")
        backend = WaitingBackend(deliver=False)
        result = await Runner(clean, self.config(recoveries=2), {"agent-1": backend}).run()
        self.assertEqual((result["status"], result["reason"]), ("paused", "stalled"))
        self.assertEqual(result["recoveries"], 2)
        self.assertLessEqual(result["decisions"], 4)
        self.assertTrue(any(state and "submit_goal" in state["message"] for state in backend.seen_recovery))

    async def test_recovery_hint_names_review_and_delivery_handoffs(self):
        hint = recovery_hint(self.store.snapshot())
        self.assertIn("Claimed work", hint)
        self.assertIn(self.task["id"], hint)

        self.store.submit("agent-1", self.task["id"], self.store.snapshot("agent-1")["mine"][0]["lease"],
                          "answer", "done", ["input"], request_review=True)
        snapshot = self.store.snapshot()
        review = next(t for t in snapshot["tasks"] if t["review_candidate_id"])
        hint = recovery_hint(snapshot)
        self.assertIn(review["id"], hint)
        self.assertIn("Review task", hint)

        # Close the pending review, then the goal itself becomes the handoff.
        self.store.register("agent-2")
        self.store.activate_skill("agent-2", "supervise")
        claimed = self.store.claim("agent-2", review["id"])
        candidate = next(c for c in snapshot["candidates"] if c["id"] == review["review_candidate_id"])
        self.store.read_artifact("agent-2", candidate["artifact_id"])
        self.store.review("agent-2", claimed["id"], claimed["lease"], True,
                          "checked exact artifact", [candidate["artifact_id"]])
        hint = recovery_hint(self.store.snapshot())
        self.assertIn("submit_goal", hint)

    def test_centralized_recovery_points_to_plan_then_assignment(self):
        store = Store(Path(self.tmp.name) / "central")
        store.initialize("goal", "acceptance", organization="centralized")
        (store.root / "input").mkdir()
        store.seed_agents([{"id": "agent-1", "backend_profile": "default"}], max_agents=3,
                          organization="centralized")
        execute = store.create_task(
            "agent-1", key="exec", title="Exec", description="d", acceptance="a", kind="execute")
        hint = recovery_hint(store.snapshot())
        self.assertIn("plan", hint)
        plan = store.create_task(
            "agent-1", key="plan", title="Plan", description="d", acceptance="a", kind="plan")
        store.activate_skill("agent-1", "plan")
        claim = store.claim("agent-1", plan["id"])
        store.submit("agent-1", plan["id"], claim["lease"], "plan text", "plan", ["input"])
        hint = recovery_hint(store.snapshot())
        self.assertIn(execute["id"], hint)
        self.assertIn("spawn a worker", hint.lower())

    def test_config_accepts_disabling_and_rejects_negative_recovery(self):
        path = Path(self.tmp.name) / "config.toml"
        path.write_text(DEFAULT_CONFIG.replace("max_stall_recoveries = 2", "max_stall_recoveries = 0"))
        self.assertEqual(load_config(path)["max_stall_recoveries"], 0)
        path.write_text(DEFAULT_CONFIG.replace("max_stall_recoveries = 2", "max_stall_recoveries = -1"))
        with self.assertRaises(Conflict):
            load_config(path)


if __name__ == "__main__":
    unittest.main()
