import tempfile
import threading
import unittest
from pathlib import Path

from selforg.store import Conflict, Store


class Clock:
    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.store = Store(Path(self.tmp.name) / "run", clock=self.clock)
        self.store.initialize("goal", "acceptance")
        for agent in ("alice", "bob", "carol", "operator"):
            self.store.register(agent)
        self.skill("alice", "execute")
        self.skill("bob", "execute")
        self.skill("carol", "supervise")

    def tearDown(self):
        self.tmp.cleanup()

    def skill(self, agent, skill):
        self.store.activate_skill(agent, skill)

    def task(self, key="work", **kwargs):
        args = dict(key=key, title=key, description="description", acceptance="checks")
        args.update(kwargs)
        return self.store.create_task("operator", **args)

    def candidate(self, task, author="alice"):
        lease = self.store.claim(author, task["id"])["lease"]
        return self.store.submit(author, task["id"], lease, "artifact text", "candidate", ["check:1"], request_review=True)

    def review_task(self, candidate, reviewer="carol", approve=True):
        task = self.store.claim(reviewer, candidate["review_task_id"])
        self.store.read_artifact(reviewer, candidate["artifact_id"])
        return self.store.review(reviewer, task["id"], task["lease"], approve, "checked", ["check:1"])

    def test_only_one_independent_connection_can_claim(self):
        task = self.task()
        barrier = threading.Barrier(3)
        outcomes = []
        lock = threading.Lock()

        def claim(agent):
            barrier.wait()
            try:
                value = self.store.claim(agent, task["id"])
                result = (agent, value["lease"])
            except Conflict:
                result = (agent, None)
            with lock:
                outcomes.append(result)

        threads = [threading.Thread(target=claim, args=(a,)) for a in ("alice", "bob")]
        for t in threads: t.start()
        barrier.wait()
        for t in threads: t.join()
        self.assertEqual(sum(lease is not None for _, lease in outcomes), 1)

    def test_expired_lease_reclaim_fences_old_submit(self):
        task = self.task()
        old = self.store.claim("alice", task["id"], lease_seconds=5)
        self.clock.advance(6)
        fresh = self.store.claim("bob", task["id"])
        self.assertGreater(fresh["lease"], old["lease"])
        with self.assertRaises(Conflict):
            self.store.submit("alice", task["id"], old["lease"], "stale", "stale", ["x"])

    def test_explicit_review_holds_dependency_until_approved(self):
        prerequisite = self.task("pre")
        dependent = self.task("dep", dependencies=[prerequisite["id"]])
        with self.assertRaises(Conflict):
            self.store.claim("alice", dependent["id"])
        cand = self.candidate(prerequisite)
        with self.assertRaises(Conflict):
            self.store.claim("bob", dependent["id"])
        review = next(t for t in self.store.snapshot()["tasks"] if t["id"] == cand["review_task_id"])
        self.assertEqual((review["kind"], review["created_by"]), ("supervise", "alice"))
        self.review_task(cand)
        self.assertEqual(self.store.claim("alice", dependent["id"])["status"], "claimed")

    def test_author_cannot_review_own_candidate(self):
        task = self.task()
        cand = self.candidate(task)
        with self.assertRaises(Conflict):
            self.store.claim("alice", cand["review_task_id"])

    def test_review_requires_reading_exact_artifact(self):
        cand = self.candidate(self.task())
        review = self.store.claim("carol", cand["review_task_id"])
        with self.assertRaises(Conflict):
            self.store.review("carol", review["id"], review["lease"], True, "ok", ["checked"])

    def test_reject_reopens_task_and_old_review_is_stale(self):
        task = self.task()
        first = self.candidate(task)
        self.review_task(first, approve=False)
        second = self.candidate(task)
        self.assertNotEqual(first["candidate_id"], second["candidate_id"])
        with self.assertRaises(Conflict):
            self.store.claim("carol", first["review_task_id"])

    def test_goal_needs_existing_work_closed_but_no_additional_review(self):
        task = self.task()
        with self.assertRaises(Conflict):
            self.store.submit_goal("operator", "result", "summary", ["proof"])
        cand = self.candidate(task)
        with self.assertRaises(Conflict):
            self.store.submit_goal("operator", "result", "summary", ["proof"])
        self.review_task(cand)
        goal_candidate = self.store.submit_goal("operator", "final", "goal result", ["proof"])
        with self.assertRaises(Conflict):
            self.store.submit_goal("operator", "again", "again", ["proof"])
        self.assertNotIn("review_task_id", goal_candidate)
        snap = self.store.snapshot()
        self.assertEqual(snap["status"], "completed")
        self.assertEqual(snap["goal"]["status"], "done")

    def test_submission_without_review_finishes_and_unblocks_dependent(self):
        task = self.task("pre")
        dependent = self.task("dep", dependencies=[task["id"]])
        claim = self.store.claim("alice", task["id"])
        result = self.store.submit("alice", task["id"], claim["lease"], "answer", "done", ["source checked"])
        snap = self.store.snapshot()
        original = next(t for t in snap["tasks"] if t["id"] == task["id"])
        self.assertEqual((original["status"], original["owner"]), ("done", None))
        self.assertEqual(result["status"], "unreviewed")
        self.assertNotIn("review_task_id", result)
        self.assertFalse(any(t["kind"] == "supervise" for t in snap["tasks"]))
        self.assertEqual(self.store.claim("bob", dependent["id"])["status"], "claimed")

    def test_direct_goal_without_subtasks_or_review_exports_final_result(self):
        result = self.store.submit_goal("alice", "simple answer", "done", ["public source"])
        self.assertEqual(result["status"], "unreviewed")
        snap = self.store.export()
        self.assertEqual((snap["status"], snap["goal"]["status"]), ("completed", "done"))
        self.assertEqual(snap["tasks"], [])
        self.assertEqual((self.store.root / "result.md").read_text(), "simple answer")

    def test_direct_goal_review_is_optional_and_rejection_allows_revision(self):
        first = self.store.submit_goal("alice", "draft", "check this", ["public source"], request_review=True)
        self.assertEqual(first["status"], "pending")
        with self.assertRaises(Conflict):
            self.store.submit_goal("alice", "skip pending review", "done", ["source"])
        self.review_task(first, approve=False)
        second = self.store.submit_goal("alice", "revised", "fixed", ["corrected source"])
        snap = self.store.snapshot()
        self.assertEqual(snap["status"], "completed")
        self.assertEqual(snap["goal"]["result_id"], second["candidate_id"])
        self.assertEqual([c["status"] for c in snap["candidates"]], ["rejected", "unreviewed"])

    def test_review_request_validation_and_task_budget_are_atomic(self):
        task = self.task()
        claim = self.store.claim("alice", task["id"])
        with self.assertRaisesRegex(Conflict, "boolean"):
            self.store.submit("alice", task["id"], claim["lease"], "answer", "done", ["source"], request_review="false")
        with self.store.tx() as c:
            self.store._meta(c, "max_tasks", 1)
        with self.assertRaisesRegex(Conflict, "Task budget"):
            self.store.submit("alice", task["id"], claim["lease"], "answer", "done", ["source"], request_review=True)
        snap = self.store.snapshot()
        self.assertEqual(snap["candidates"], [])
        self.assertEqual(snap["tasks"][0]["status"], "claimed")
        self.store.submit("alice", task["id"], claim["lease"], "answer", "done", ["source"])
        self.assertEqual(self.store.snapshot()["tasks"][0]["status"], "done")

    def test_task_key_is_idempotent_but_content_must_match(self):
        one = self.task("stable")
        again = self.task("stable")
        self.assertEqual(one["id"], again["id"])
        with self.assertRaises(Conflict):
            self.task("stable", description="different")

    def test_only_recipient_can_accept_request_and_acceptance_creates_relation(self):
        task = self.task()
        mid = self.store.send("alice", "bob", "help", task["id"], request=True)["message_ids"][0]
        with self.assertRaises(Conflict):
            self.store.respond("carol", mid, True, "yes")
        self.assertEqual(self.store.snapshot("alice")["relations"], [])
        self.store.respond("bob", mid, True, "yes")
        relations = self.store.snapshot("alice")["relations"]
        self.assertEqual(len(relations), 1)
        self.assertEqual((relations[0]["requester"], relations[0]["collaborator"]), ("alice", "bob"))

    def test_decision_budget_reservation_is_atomic(self):
        barrier = threading.Barrier(5)
        results = []
        lock = threading.Lock()

        def reserve():
            barrier.wait()
            result = self.store.reserve_decision(1)
            with lock: results.append(result)

        threads = [threading.Thread(target=reserve) for _ in range(4)]
        for t in threads: t.start()
        barrier.wait()
        for t in threads: t.join()
        self.assertEqual(results.count(True), 1)
        self.assertEqual(self.store.snapshot()["decisions"], 1)


if __name__ == "__main__":
    unittest.main()
