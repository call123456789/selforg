import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from selforg.runtime import Toolset
from selforg.store import Conflict, Store


CHECKER_PATH = Path(__file__).parents[1] / "dataset" / "hotpotqa" / "validate.py"
SPEC = importlib.util.spec_from_file_location("hotpotqa_validate", CHECKER_PATH)
hotpotqa_validate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hotpotqa_validate)
EVALUATOR_PATH = Path(__file__).parents[1] / "dataset" / "hotpotqa" / "evaluate.py"
EVALUATOR_SPEC = importlib.util.spec_from_file_location("hotpotqa_evaluate", EVALUATOR_PATH)
hotpotqa_evaluate = importlib.util.module_from_spec(EVALUATOR_SPEC)
EVALUATOR_SPEC.loader.exec_module(hotpotqa_evaluate)


class HotpotValidationTests(unittest.TestCase):
    def setUp(self):
        self.cases = {
            "a": {"question": "q", "context": [["Title A", ["s0", "s1"]], ["Title B", ["s0"]]]},
            "b": {"question": "q2", "context": [["Title C", ["s0"]]]},
        }

    def content(self, answers=None, sp=None):
        return json.dumps({"answer": answers or {"a": "answer"}, "sp": sp or {"a": [["Title A", 0]]}})

    def test_sentence_local_index_zero_is_not_paragraph_position(self):
        result = hotpotqa_validate.check(self.content(sp={"a": [["Title B", 0]]}), self.cases)
        self.assertTrue(result["ok"])

    def test_rejects_bad_shape_numeric_answers_missing_final_ids_and_bad_bounds(self):
        malformed = json.loads(self.content())
        malformed["sp_maps"] = {}
        with self.assertRaises(ValueError):
            hotpotqa_validate.check(json.dumps(malformed), self.cases)
        with self.assertRaises(ValueError):
            hotpotqa_validate.check(self.content(answers={"a": 42}), self.cases)
        with self.assertRaisesRegex(ValueError, "missing"):
            hotpotqa_validate.check(self.content(), self.cases, complete=True)
        for citation in ([["Unknown", 0]], [["Title A", 2]], [["Title A", True]]):
            with self.subTest(citation=citation), self.assertRaises(ValueError):
                hotpotqa_validate.check(self.content(sp={"a": citation}), self.cases)

    def test_evaluator_task_id_subset_requires_unique_existing_ids(self):
        with tempfile.TemporaryDirectory() as td:
            gold = Path(td) / 'gold.json'
            pred = Path(td) / 'pred.json'
            gold.write_text(json.dumps([
                {'_id': 'a', 'answer': 'one', 'supporting_facts': [['Title A', 0]]},
                {'_id': 'b', 'answer': 'two', 'supporting_facts': [['Title C', 0]]},
            ]))
            pred.write_text(json.dumps({'answer': {'a': 'one'}, 'sp': {'a': [['Title A', 0]]}}))
            result = hotpotqa_evaluate.evaluate(gold, pred, task_ids=['a'])
            self.assertEqual(result['count'], 1)
            self.assertEqual(result['em'], 1.0)
            for ids in ([], ['a', 'a'], ['missing']):
                with self.subTest(ids=ids), self.assertRaises(ValueError):
                    hotpotqa_evaluate.evaluate(gold, pred, task_ids=ids)

    def test_transposed_answer_sp_feedback_names_the_requested_task_id(self):
        content = json.dumps({"answer": "yes", "sp": [["Title A", 0]]})
        with self.assertRaisesRegex(ValueError, "requested task_id a"):
            hotpotqa_validate.check(content, self.cases)


class RuntimeValidationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "run"
        self.store = Store(self.root)
        self.store.initialize("goal", "acceptance")
        for agent in ("alice", "bob", "operator"):
            self.store.register(agent)
        self.task = self.store.create_task("operator", key="answer", title="Answer", description="d", acceptance="a", kind="execute")
        self.tools = Toolset(self.store, "alice", {})

    def tearDown(self):
        self.tmp.cleanup()

    async def test_failed_check_does_not_create_candidate(self):
        await self.tools.execute("claim_task", {"task_id": self.task["id"]})
        with patch("selforg.runtime.validate", new=AsyncMock(side_effect=Conflict("rejected"))):
            with self.assertRaises(Conflict):
                await self.tools.execute("submit", {"task_id": self.task["id"], "content": "bad", "summary": "bad", "evidence": []})
        self.assertEqual(self.store.snapshot()["candidates"], [])

    async def test_successful_check_summary_is_recorded_in_evidence(self):
        await self.tools.execute("claim_task", {"task_id": self.task["id"]})
        summary = "checker verified the public-context citation bounds"
        with patch("selforg.runtime.validate", new=AsyncMock(return_value=summary)):
            result = await self.tools.execute("submit", {"task_id": self.task["id"], "content": "valid", "summary": "done", "evidence": ["manual source"]})
        candidate = self.store.snapshot()["candidates"][0]
        self.assertIn("Operator acceptance check: " + summary, candidate["evidence"])
        self.assertEqual(result["validation"], summary)

    async def test_direct_goal_still_requires_operator_acceptance_check(self):
        self.store.cancel("alice", self.task["id"], "This problem needs no subtask")
        arguments = {"content": "answer", "summary": "done", "evidence": ["public input"]}
        with patch("selforg.runtime.validate", new=AsyncMock(side_effect=Conflict("invalid format"))):
            with self.assertRaisesRegex(Conflict, "invalid format"):
                await self.tools.execute("submit_goal", arguments)
        self.assertEqual(self.store.snapshot()["candidates"], [])
        with patch("selforg.runtime.validate", new=AsyncMock(return_value="format checked")) as checker:
            result = await self.tools.execute("submit_goal", arguments)
        self.assertEqual(checker.call_args.args[2]["id"], "goal")
        self.assertEqual(result["status"], "unreviewed")
        self.assertEqual(self.store.snapshot()["status"], "completed")


if __name__ == "__main__":
    unittest.main()
