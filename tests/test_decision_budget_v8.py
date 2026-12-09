import asyncio
import tempfile
import unittest
from pathlib import Path

from selforg.backends import Reply, ReplyParseError
from selforg.runtime import Runner
from selforg.store import Store


class DecisionBudgetV8Tests(unittest.TestCase):
    def test_format_error_does_not_consume_the_last_decision(self):
        class Flaky:
            calls = 0

            async def decide(self, prompt, workspace):
                self.calls += 1
                if self.calls == 1:
                    raise ReplyParseError("not one JSON action")
                return Reply("submit_goal", {
                    "content": "answer", "summary": "done", "evidence": ["public requirements"]})

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "run")
            store.initialize("Deliver", "Check", max_agents=1, organization="single")
            store.seed_agents([{"id": "agent-1", "backend_profile": "default"}],
                              max_agents=1, organization="single")
            result = asyncio.run(Runner(store, {
                "organization": "single", "max_agents": 1, "max_decisions": 1,
                "max_seconds": 5, "charge_format_errors": False,
            }, {"agent-1": Flaky()}).run())
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["decisions"], 1)
            self.assertEqual(result["format_errors"], 1)


if __name__ == "__main__":
    unittest.main()
