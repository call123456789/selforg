import asyncio
from pathlib import Path
import tempfile
import unittest

from selforg.backends import Reply
from selforg.runtime import Runner
from selforg.store import Store


class AutoReviewV4Tests(unittest.TestCase):
    def test_forced_review_rejects_then_reuses_waiting_peer_for_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "run")
            store.initialize("Deliver both parts", "Both parts must exist")
            class Parent:
                async def decide(self, prompt, workspace):
                    snap = store.snapshot("agent-1")
                    if snap["goal"]["status"] == "review":
                        return Reply("wait", {"reason": "Independent verification"})
                    if snap["candidates"]:
                        await asyncio.sleep(.02)
                    content = "complete: both parts" if snap["candidates"] else "first part only"
                    return Reply("submit_goal", {"content": content, "summary": "delivery",
                        "evidence": ["public requirements"], "request_review": False})
            class Reviewer:
                seen = set()
                async def decide(self, prompt, workspace):
                    snap = store.snapshot()
                    aid = next(a["id"] for a in snap["agents"] if a.get("parent_id"))
                    mine = store.snapshot(aid)["mine"]
                    if not mine:
                        return Reply("wait", {"reason": "Ready for next exact candidate"})
                    task = mine[0]
                    cand = next(c for c in snap["candidates"] if c["id"] == task["review_candidate_id"])
                    if cand["id"] not in self.seen:
                        self.seen.add(cand["id"])
                        return Reply("read_artifact", {"artifact_id": cand["artifact_id"]})
                    body = store.read_artifact(aid, cand["artifact_id"])["content"]
                    return Reply("review", {"task_id": task["id"], "approve": body.startswith("complete:"),
                        "feedback": "Verified both parts" if body.startswith("complete:") else "Second part is missing; repair it",
                        "evidence": [cand["artifact_id"]]})
            result = asyncio.run(Runner(store, {"require_peer_review": True, "max_agents": 2,
                "max_decisions": 30, "max_seconds": 5, "shared_workspace": True},
                {"agent-1": Parent()}, backend_factory=lambda _: Reviewer()).run())
            self.assertEqual(result["status"], "completed")
            self.assertEqual(len(store.snapshot()["agents"]), 2)
            with store.tx() as c:
                kinds = [r[0] for r in c.execute("SELECT kind FROM events")]
                reused = c.execute("SELECT count(*) FROM events WHERE kind='review_assigned' AND json_extract(data,'$.reused')=1").fetchone()[0]
            self.assertEqual(kinds.count("review_rejected"), 1)
            self.assertEqual(kinds.count("review_approved"), 1)
            self.assertEqual(reused, 1)


if __name__ == "__main__":
    unittest.main()
