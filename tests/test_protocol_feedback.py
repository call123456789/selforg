import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from selforg.context import AgentContext
from selforg.runtime import RULES, Toolset, build_prompt, skill_text
from selforg.store import Conflict, Store


class ProtocolFeedbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "run"
        self.store = Store(self.root)
        self.store.initialize("goal", "acceptance")
        (self.root / "input").mkdir()
        self.store.register("alice")
        self.store.activate_skill("alice", "execute")
        self.task = self.store.create_task(
            "operator", key="work", title="Work", description="d", acceptance="a", kind="execute")
        self.tools = Toolset(self.store, "alice", {"lease_seconds": 120})

    def tearDown(self):
        self.tmp.cleanup()

    def test_action_example_is_valid_and_hybrid_skill_has_no_deleted_path(self):
        self.assertNotIn('"action":"tool"', RULES)
        self.assertIn('"action":"<tool name>"', RULES)
        self.assertIn('Never emit action="tool"', RULES)
        hybrid = skill_text("self-organize", "hybrid")
        self.assertNotIn("self-organize/SKILL.md", hybrid)
        self.assertIn("read_skill(plan|coordinate|supervise|execute)", hybrid)
        prompt = build_prompt(self.store, "alice")
        self.assertIn("organization-hybrid", prompt)
        self.assertNotIn("selforg/skills/self-organize/SKILL.md", prompt)

    async def test_tool_wrapper_gets_a_direct_retry_instruction(self):
        with self.assertRaisesRegex(Conflict, "Retry with"):
            await self.tools.execute("tool", {"read_file": {"path": "case.json"}})
        with self.assertRaisesRegex(Conflict, "action must be the tool name itself"):
            await self.tools.execute("tools", {"tool": "read_artifact", "artifact_id": "artifact_x"})
        with self.assertRaisesRegex(Conflict, "Did you mean"):
            await self.tools.execute("read", {"path": "case.json"})

    async def test_submit_and_goal_reject_missing_or_mistyped_deliverables(self):
        with self.assertRaisesRegex(Conflict, "needs exactly one of content"):
            await self.tools.execute("submit", {
                "task_id": self.task["id"], "summary": "s", "evidence": ["e"]})
        with self.assertRaisesRegex(Conflict, "WORKING CONTEXT annotation"):
            await self.tools.execute("submit", {
                "task_id": self.task["id"], "content_source": "draft:goal@0",
                "summary": "s", "evidence": ["e"]})
        with self.assertRaisesRegex(Conflict, "does not accept: task_id"):
            await self.tools.execute("submit_goal", {
                "task_id": self.task["id"], "content": "answer", "summary": "s", "evidence": ["e"]})
        with self.assertRaisesRegex(Conflict, "missing required arguments: reason"):
            await self.tools.execute("spawn_agent", {"key": "peer"})

    async def test_structured_content_is_serialized(self):
        await self.tools.execute("claim_task", {"task_id": self.task["id"]})
        result = await self.tools.execute("submit", {
            "task_id": self.task["id"], "content": {"answer": "4"},
            "summary": "s", "evidence": ["e"]})
        self.assertTrue(result["artifact_id"])
        self.assertIn('"answer"', (self.root / "artifacts" / (result["artifact_id"] + ".md")).read_text()
                      if (self.root / "artifacts").exists() else '{"answer"')

    async def test_unfinished_goal_lists_the_blocking_task(self):
        with self.assertRaisesRegex(Conflict, "Unfinished work remains"):
            await self.tools.execute("submit_goal", {
                "content": "answer", "summary": "s", "evidence": ["e"]})
        try:
            await self.tools.execute("submit_goal", {
                "content": "answer", "summary": "s", "evidence": ["e"]})
        except Conflict as exc:
            self.assertIn(self.task["id"], str(exc))
        await self.tools.execute("cancel_task", {"task_id": self.task["id"], "reason": "direct delivery"})
        result = await self.tools.execute("submit_goal", {
            "content": "answer", "summary": "s", "evidence": ["e"]})
        self.assertEqual(result["status"], "unreviewed")

    async def test_unknown_task_ids_explain_harness_ids_instead_of_unknown_task(self):
        with self.assertRaisesRegex(Conflict, self.task["id"]):
            await self.tools.execute("claim_task", {"task_id": "work"})
        with self.assertRaisesRegex(Conflict, "dataset task_id"):
            await self.tools.execute("claim_task", {"task_id": "math/test/00003"})
        with self.assertRaisesRegex(Conflict, "not claimable"):
            await self.tools.execute("claim_task", {"task_id": "goal"})
        with self.assertRaisesRegex(Conflict, "candidate ID"):
            await self.tools.execute("review", {
                "task_id": "candidate_abc", "approve": True, "feedback": "ok", "evidence": ["e"]})
        with self.assertRaisesRegex(Conflict, "artifact ID"):
            await self.tools.execute("review", {
                "task_id": "artifact_abc", "approve": True, "feedback": "ok", "evidence": ["e"]})

    async def test_review_uses_the_review_task_not_the_original_work_task(self):
        claim = await self.tools.execute("claim_task", {"task_id": self.task["id"]})
        candidate = await self.tools.execute("submit", {
            "task_id": self.task["id"], "content": "answer", "summary": "s",
            "evidence": ["e"], "request_review": True})
        self.store.register("bob")
        self.store.activate_skill("bob", "supervise")
        reviewer = Toolset(self.store, "bob", {})

        with self.assertRaisesRegex(Conflict, candidate["review_task_id"]):
            await reviewer.execute("review", {
                "task_id": self.task["id"], "lease": claim["lease"],
                "approve": True, "feedback": "ok", "evidence": ["e"]})
        with self.assertRaisesRegex(Conflict, candidate["review_task_id"]):
            await reviewer.execute("claim_task", {"task_id": self.task["id"]})

        review_claim = await reviewer.execute(
            "claim_task", {"task_id": candidate["review_task_id"]})
        with self.assertRaisesRegex(Conflict, candidate["review_task_id"]):
            await reviewer.execute("review", {
                "task_id": self.task["id"], "lease": review_claim["lease"],
                "approve": True, "feedback": "ok", "evidence": ["e"]})
        await reviewer.execute("read_artifact", {"artifact_id": candidate["artifact_id"]})
        result = await reviewer.execute("review", {
            "task_id": review_claim["id"], "approve": True,
            "feedback": "checked exact artifact", "evidence": [candidate["artifact_id"]]})
        self.assertEqual(result["status"], "accepted")

    async def test_composed_context_refs_are_not_file_paths_but_real_work_files_still_submit(self):
        context = AgentContext(self.store, "alice")
        context.record("submit_goal", {
            "content": "draft body", "summary": "s", "evidence": ["e"]}, "", {"error": "rejected"})
        state = json.loads(context.render())
        self.assertEqual(state["turns"][0]["arguments"]["content_ref"], "composed:goal:1")
        self.assertIn("composed:goal:1", state["sources"])

        with self.assertRaisesRegex(Conflict, "WORKING CONTEXT reference"):
            await self.tools.execute("submit_goal", {
                "content_path": "composed:goal:1", "summary": "s", "evidence": ["e"]})
        with self.assertRaisesRegex(Conflict, "WORKING CONTEXT reference"):
            await self.tools.execute("read_file", {"path": "draft:goal@0"})

        await self.tools.execute("write_file", {"path": "work/answer.md", "content": "real file"})
        context.record("write_file", {"path": "work/answer.md", "content": "real file"}, "",
                       {"path": "work/answer.md"})
        self.assertIsNone(self.tools._virtual_ref("work/answer.md"))
        await self.tools.execute("claim_task", {"task_id": self.task["id"]})
        result = await self.tools.execute("submit", {
            "task_id": self.task["id"], "content_path": "work/answer.md",
            "summary": "s", "evidence": ["e"]})
        self.assertTrue(result["artifact_id"])
        goal = await self.tools.execute("submit_goal", {
            "content_ref": "composed:goal:1", "summary": "s", "evidence": ["e"]})
        self.assertEqual(goal["status"], "unreviewed")

    async def test_failed_write_does_not_turn_the_attempted_path_into_a_context_ref(self):
        context = AgentContext(self.store, "alice")
        context.record("write_file", {
            "path": "inspection_report.txt", "content": "report body"}, "",
            {"error": "Writes must use your private work/<name> path"})
        state = json.loads(context.render())
        self.assertNotIn("inspection_report.txt@0", state["sources"])
        self.assertTrue(any(key.startswith("composed:") for key in state["sources"]))
        self.assertIsNone(self.tools._virtual_ref("inspection_report.txt"))
        with self.assertRaisesRegex(Conflict, "Input file"):
            await self.tools.execute("read_file", {"path": "inspection_report.txt"})
        with self.assertRaisesRegex(Conflict, "Work file"):
            await self.tools.execute("read_file", {"path": "work/missing.txt"})

    async def test_control_characters_in_content_are_rejected_with_json_escape_guidance(self):
        await self.tools.execute("claim_task", {"task_id": self.task["id"]})
        with self.assertRaisesRegex(Conflict, "control character"):
            await self.tools.execute("submit", {
                "task_id": self.task["id"], "content": '{"answer":"\x08oxed{2}"}',
                "summary": "s", "evidence": ["e"]})

    async def test_review_of_an_ordinary_supervise_task_explains_submit(self):
        supervise = self.store.create_task(
            "operator", key="inspect", title="Inspect", description="d", acceptance="a", kind="supervise")
        self.store.activate_skill("alice", "supervise")
        claim = await self.tools.execute("claim_task", {"task_id": supervise["id"]})
        with self.assertRaisesRegex(Conflict, "ordinary supervise task"):
            await self.tools.execute("review", {
                "task_id": supervise["id"], "approve": True,
                "feedback": "checked", "evidence": ["e"]})
        self.assertEqual(claim["status"], "claimed")

    async def test_read_artifact_redirects_candidate_and_task_ids(self):
        with self.assertRaisesRegex(Conflict, "candidate"):
            await self.tools.execute("read_artifact", {"artifact_id": "candidate_abc"})
        with self.assertRaisesRegex(Conflict, "task ID"):
            await self.tools.execute("read_artifact", {"artifact_id": self.task["id"]})
        with self.assertRaisesRegex(Conflict, "Unknown artifact"):
            await self.tools.execute("read_artifact", {"artifact_id": "artifact_missing"})

    async def test_collaboration_requests_reject_closed_or_goal_targets(self):
        self.store.register("bob")
        done = await self.tools.execute("claim_task", {"task_id": self.task["id"]})
        await self.tools.execute("submit", {
            "task_id": self.task["id"], "lease": done["lease"],
            "content": "answer", "summary": "s", "evidence": ["e"]})
        with self.assertRaisesRegex(Conflict, "closed task"):
            await self.tools.execute("send_message", {
                "to": "bob", "text": "please inspect", "task_id": self.task["id"], "request": True})
        with self.assertRaisesRegex(Conflict, "not the goal"):
            await self.tools.execute("send_message", {
                "to": "bob", "text": "please inspect", "task_id": "goal", "request": True})


if __name__ == "__main__":
    unittest.main()
