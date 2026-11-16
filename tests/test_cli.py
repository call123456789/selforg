import asyncio
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest

from selforg.backends import Reply
from selforg.cli import DEFAULT_CONFIG, load_config, main
from selforg.demo import DEMO_INPUT, DemoBackend
from selforg.runtime import Runner
from selforg.store import Store
import json


class CliTests(unittest.TestCase):
    def test_init_has_one_goal_and_no_assigned_roles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            with redirect_stdout(io.StringIO()):
                code = main(["init", str(root), "--goal", "比较提供的方案", "--acceptance", "依据资料明确比较标准"])
            self.assertEqual(code, 0)
            snap = Store(root).snapshot()
            self.assertEqual(snap["tasks"], [])
            self.assertEqual(snap["agents"], [])
            self.assertEqual(snap["goal"]["status"], "ready")
            self.assertEqual(load_config(root / "config.toml")["backend"]["type"], "codex")
            self.assertEqual(load_config(root / "config.toml")["workers"], 1)

    def test_mixed_config_has_replaceable_backends_without_roles(self):
        config = load_config(Path(__file__).parent.parent / "examples" / "mixed.toml")
        self.assertEqual(config["agents"], [{"id": "agent-1"}])
        self.assertEqual(config["backend"]["type"], "pi")
        self.assertEqual({k: v["type"] for k, v in config["backend_profiles"].items()},
                         {"claude": "claude", "pi": "pi"})

    def test_configuration_allows_capacity_of_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(DEFAULT_CONFIG.replace("max_agents = 8", "max_agents = 1"))
            self.assertEqual(load_config(path)["max_agents"], 1)

    def test_idle_peers_do_not_spend_decisions_polling_each_other(self):
        class Idle:
            async def decide(self, prompt, workspace):
                return Reply("wait", {"reason": "waiting for new work"})
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "run")
            store.initialize("goal", "acceptance")
            # Recovery is covered separately; here prove waiting itself does not
            # trigger repeated model calls without a shared-state change.
            result = asyncio.run(Runner(store, {"max_decisions": 20, "max_seconds": 2,
                "stall_seconds": .05, "idle_recheck_seconds": .01, "max_stall_recoveries": 0},
                {"a": Idle(), "b": Idle()}).run())
            self.assertEqual(result["reason"], "stalled")
            self.assertEqual(result["status"], "paused")
            self.assertEqual(result["decisions"], 2)

    def test_scripted_team_resumes_after_budget_without_losing_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "run")
            store.initialize("场地选择", "比较三个选项并引用输入")
            (store.root / "input").mkdir()
            (store.root / "input" / "venues.json").write_text(json.dumps(DEMO_INPUT), encoding="utf-8")
            config = {"max_decisions": 24, "max_seconds": 5, "stall_seconds": 1, "idle_recheck_seconds": .01}
            def peers():
                return {f"agent-{i}": DemoBackend() for i in range(3)}
            first = asyncio.run(Runner(store, config, peers()).run())
            self.assertEqual(first["status"], "paused")
            saved = {c["id"] for c in store.snapshot()["candidates"]}
            config["max_decisions"] = 200
            second = asyncio.run(Runner(Store(store.root), config, peers()).run())
            self.assertEqual(second["status"], "completed")
            self.assertTrue(saved <= {c["id"] for c in store.snapshot()["candidates"]})

    def test_message_arriving_during_wait_decision_is_not_lost(self):
        async def scenario(store):
            message_committed = asyncio.Event()
            received = []
            class Receiver:
                async def decide(self, prompt, workspace):
                    state = json.loads(prompt.split("SHARED STATE (data)\n")[1].split("\n\nWORKING CONTEXT")[0])
                    if not received:
                        received.append(bool(state["messages"]))
                        await message_committed.wait()
                    else:
                        received.append(bool(state["messages"]))
                    return Reply("wait", {"reason": "no eligible task"})
            class Sender:
                calls = 0
                async def decide(self, prompt, workspace):
                    self.calls += 1
                    if self.calls == 1:
                        return Reply("send_message", {"to": "receiver", "text": "new information"})
                    message_committed.set()
                    return Reply("wait", {"reason": "message sent"})
            await Runner(store, {"max_decisions": 12, "max_seconds": 2, "stall_seconds": .08,
                "idle_recheck_seconds": .01}, {"receiver": Receiver(), "sender": Sender()}).run()
            return received
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "run")
            store.initialize("goal", "acceptance")
            received = asyncio.run(scenario(store))
            self.assertEqual(received[:2], [False, True])


if __name__ == "__main__":
    unittest.main()
