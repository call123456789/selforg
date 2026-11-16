import json
import tempfile
import unittest
from pathlib import Path

from selforg.context import AgentContext, HISTORY_CHARS, SOURCE_CHARS
from selforg.runtime import Toolset
from selforg.store import Store


class ContextTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "run"
        self.store = Store(self.root)
        self.store.initialize("goal", "acceptance")
        for agent in ("alice", "bob", "operator"):
            self.store.register(agent)

    def tearDown(self):
        self.tmp.cleanup()

    def test_source_survives_more_than_sixteen_turns_and_content_is_deduplicated(self):
        context = AgentContext(self.store, "alice")
        source = {"path": "input/source.txt", "offset": 0, "content": "source body", "total_chars": 11}
        context.record("read_file", {"path": "input/source.txt"}, "read", source)
        context.record("write_file", {"path": "work/draft", "content": "draft body"}, "save", {"path": "work/draft"})
        for i in range(20):
            context.record("progress", {"task_id": str(i)}, "continue", {"ok": True})
        state = json.loads(context.render())
        self.assertGreater(state["omitted_turns"], 0)
        self.assertEqual(state["sources"]["input/source.txt@0"]["content"], "source body")
        serialized = context.render()
        self.assertEqual(serialized.count("draft body"), 1)
        self.assertNotIn('"content":"draft body"', json.dumps(state["turns"], ensure_ascii=False))

    def test_reopen_restores_context(self):
        AgentContext(self.store, "alice").record("read_file", {}, "reason", {"path": "input/a", "content": "persist me", "offset": 0})
        reopened = Store(self.root)
        restored = AgentContext(reopened, "alice")
        self.assertIn("persist me", restored.render())

    def test_working_set_projection_defers_old_inputs_but_keeps_fresh_and_output_sources(self):
        context = AgentContext(self.store, "alice")
        context.record("read_file", {"path": "input/source.txt"}, "read source", {
            "path": "input/source.txt", "offset": 0, "content": "public input body", "total_chars": 17,
        })
        fresh = json.loads(context.render(include_inputs=False))
        self.assertEqual(fresh["sources"]["input/source.txt@0"]["content"], "public input body")
        self.assertEqual(context.render(include_inputs=False).count("public input body"), 1)
        context.record("write_file", {"path": "work/draft.md", "content": "draft output body"}, "save draft", {"path": "work/draft.md"})
        context.record("progress", {"task_id": "task_1"}, "coordinate", {"ok": True})
        projected = json.loads(context.render(include_inputs=False))
        self.assertTrue(projected["sources"]["input/source.txt@0"]["content_deferred"])
        self.assertNotIn("content", projected["sources"]["input/source.txt@0"])
        self.assertEqual(projected["sources"]["work/draft.md@0"]["content"], "draft output body")

        full = json.loads(context.render(include_inputs=True))
        self.assertEqual(full["sources"]["input/source.txt@0"]["content"], "public input body")
        restored = AgentContext(Store(self.root), "alice")
        self.assertEqual(json.loads(restored.render(include_inputs=True))["sources"], full["sources"])

    def test_source_limit_records_omissions(self):
        context = AgentContext(self.store, "alice")
        context.record("read_file", {}, "large", {"path": "input/large", "content": "x" * (SOURCE_CHARS + 1), "total_chars": SOURCE_CHARS + 1})
        state = json.loads(context.render())
        self.assertLessEqual(sum(len(v.get("content", "")) for v in state["sources"].values()), SOURCE_CHARS)
        self.assertTrue(state["omitted_sources"])
        self.assertEqual(state["omitted_sources"][-1]["source"], "input/large@0")

    def test_single_oversize_action_record_is_stored_as_source_and_history_stays_bounded(self):
        context = AgentContext(self.store, "alice")
        context.record("list_tasks", {"offset": 0}, "large listing", {"tasks": [{"description": "x" * (HISTORY_CHARS * 2)}]})
        state = json.loads(context.render())
        self.assertLessEqual(len(json.dumps(state["turns"], ensure_ascii=False)), HISTORY_CHARS)
        turn = state["turns"][0]
        self.assertIn("record_source", turn)
        source = state["sources"][turn["record_source"]]
        self.assertGreater(len(source["content"]), HISTORY_CHARS)

    def test_oversize_new_source_does_not_evict_existing_useful_source(self):
        context = AgentContext(self.store, "alice")
        context.record("read_file", {}, "small input", {"path": "input/small", "content": "keep this", "total_chars": 9})
        context.record("read_file", {}, "oversize input", {
            "path": "input/large", "content": "x" * (SOURCE_CHARS + 1), "total_chars": SOURCE_CHARS + 1,
        })
        state = json.loads(context.render())
        self.assertEqual(state["sources"]["input/small@0"]["content"], "keep this")
        self.assertNotIn("input/large@0", state["sources"])
        self.assertIn({"source": "input/large@0", "total_chars": SOURCE_CHARS + 1}, state["omitted_sources"])

    async def test_private_work_file_can_be_read_then_submitted_without_explicit_lease(self):
        tools = Toolset(self.store, "alice", {"lease_seconds": 120})
        task = self.store.create_task("operator", key="work", title="Work", description="d", acceptance="a", kind="execute")
        await tools.execute("claim_task", {"task_id": task["id"]})
        await tools.execute("write_file", {"path": "work/result.md", "content": "answer from private work"})
        read = await tools.execute("read_file", {"path": "work/result.md"})
        self.assertEqual(read["content"], "answer from private work")
        reread = await tools.execute("read_file", {"path": read["path"]})
        self.assertEqual(reread["content"], read["content"])
        result = await tools.execute("submit", {"task_id": task["id"], "content_path": "work/result.md", "summary": "done", "evidence": ["work/result.md"]})
        self.assertTrue(result["artifact_id"])

    async def test_read_files_sources_are_deduplicated_and_survive_restart_and_history_eviction(self):
        tools = Toolset(self.store, "alice", {})
        (self.root / "input").mkdir()
        (self.root / "input" / "one.txt").write_text("first batch body", encoding="utf-8")
        (self.root / "input" / "two.txt").write_text("second batch body", encoding="utf-8")
        result = await tools.execute("read_files", {"paths": ["input/one.txt", "input/two.txt"]})
        context = AgentContext(self.store, "alice")
        context.record("read_files", {"paths": ["input/one.txt", "input/two.txt"]}, "batch read", result)
        for i in range(20):
            context.record("progress", {"task_id": str(i)}, "continue", {"ok": True})
        state = json.loads(context.render())
        self.assertGreater(state["omitted_turns"], 0)
        self.assertEqual(state["sources"]["input/one.txt@0"]["content"], "first batch body")
        self.assertEqual(state["sources"]["input/two.txt@0"]["content"], "second batch body")
        self.assertEqual(context.render().count("first batch body"), 1)
        self.assertEqual(context.render().count("second batch body"), 1)
        restored = AgentContext(Store(self.root), "alice")
        self.assertIn("first batch body", restored.render())
        self.assertIn("second batch body", restored.render())


if __name__ == "__main__":
    unittest.main()
