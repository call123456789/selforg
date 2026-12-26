from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from selforg.store import Conflict, Store


class SpawningStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "run")
        self.store.initialize("goal", "acceptance")
        self.store.seed_agents([{"id": "root", "backend_profile": "default"}],
                               max_agents=4, available_backends=["default", "fast"])

    def tearDown(self):
        self.tmp.cleanup()

    def spawn(self, creator="root", key="child", **kwargs):
        return self.store.spawn(creator, key=key, reason="test worker", **kwargs)

    def test_concurrent_capacity_and_same_key_are_atomic(self):
        self.store.seed_agents([{"id": "root", "backend_profile": "default"}],
                               max_agents=2, available_backends=["default"])
        barrier = threading.Barrier(3)
        results = []
        lock = threading.Lock()

        def create(key):
            barrier.wait()
            try:
                value = self.spawn(key=key)
                outcome = value["id"]
            except Conflict:
                outcome = None
            with lock:
                results.append(outcome)

        threads = [threading.Thread(target=create, args=(k,)) for k in ("one", "two")]
        for thread in threads: thread.start()
        barrier.wait()
        for thread in threads: thread.join()
        self.assertEqual(sum(x is not None for x in results), 1)
        self.assertEqual(self.store.snapshot()["capacity"]["created"], 2)

        # A separately initialized roomy roster proves retries of one key share identity.
        roomy = Store(Path(self.tmp.name) / "roomy")
        roomy.initialize("goal", "acceptance")
        roomy.seed_agents([{"id": "root", "backend_profile": "default"}], max_agents=4,
                          available_backends=["default"])
        barrier = threading.Barrier(3)
        ids = []
        def same_key():
            barrier.wait()
            ids.append(roomy.spawn("root", key="same", reason="one reason")["id"])
        threads = [threading.Thread(target=same_key) for _ in range(2)]
        for thread in threads: thread.start()
        barrier.wait()
        for thread in threads: thread.join()
        self.assertEqual(ids[0], ids[1])

    def test_descendant_spawn_and_roster_lineage(self):
        child = self.spawn()
        grandchild = self.spawn(child["id"], key="grandchild")
        snap = self.store.snapshot()
        self.assertEqual(snap["capacity"]["created"], 3)
        self.assertEqual(snap["capacity"]["remaining"], 1)
        lineage = {a["id"]: a for a in snap["agents"]}
        self.assertEqual(lineage[child["id"]]["parent_id"], "root")
        self.assertEqual(lineage[grandchild["id"]]["parent_id"], child["id"])

    def test_rejects_unknown_parent_profile_closed_task_and_exhausted_budget(self):
        with self.assertRaises(Conflict):
            self.store.spawn("missing", key="x", reason="why")
        with self.assertRaises(Conflict):
            self.spawn(key="bad-profile", backend="unconfigured", allowed_backends=["default"])
        task = self.store.create_task("root", key="close-me", title="x", description="x", acceptance="x")
        with self.store.tx() as c:
            c.execute("UPDATE tasks SET status='done' WHERE id=?", (task["id"],))
        with self.assertRaises(Conflict):
            self.spawn(key="closed", task_id=task["id"])
        with self.assertRaises(Conflict):
            self.store.spawn("root", key="budget", reason="why", max_decisions=0)

    def test_idempotency_requires_same_parameters_and_seed_resume_keeps_descendants(self):
        child = self.spawn(key="stable", brief="brief")
        with self.assertRaises(Conflict):
            self.store.spawn("root", key="stable", reason="test worker", brief="changed")
        resumed = self.store.seed_agents([{"id": "root", "backend_profile": "default"}],
                                        max_agents=4, available_backends=["default", "fast"])
        self.assertEqual({a["id"] for a in resumed}, {"root", child["id"]})

    def test_seed_agents_migrates_legacy_agents_table(self):
        self.store.register("root")
        with self.store.tx() as c:
            c.execute("DROP TABLE agent_specs")
        roster = self.store.seed_agents([{"id": "root", "backend_profile": "default"}],
                                       max_agents=4, available_backends=["default"])
        self.assertTrue(any(a["id"] == "root" for a in roster))
        self.assertEqual(self.store.spawn("root", key="migrated", reason="ok")["parent_id"], "root")

    def test_named_backend_is_inherited_by_descendants(self):
        child = self.spawn(backend="fast", allowed_backends=["default", "fast"])
        grandchild = self.spawn(child["id"], key="grandchild")
        self.assertEqual((child["backend_profile"], grandchild["backend_profile"]), ("fast", "fast"))

    def test_only_author_can_create_peer_after_submitting_and_keep_review_independent(self):
        self.store.activate_skill("root", "execute")
        task = self.store.create_task("root", key="solo", title="solo", description="work", acceptance="check")
        claimed = self.store.claim("root", task["id"])
        candidate = self.store.submit("root", task["id"], claimed["lease"], "result", "summary", ["input checked"], request_review=True)
        self.assertEqual(self.store.snapshot()["capacity"]["created"], 1)
        child = self.spawn(key="reviewer", task_id=candidate["review_task_id"])
        self.store.activate_skill(child["id"], "supervise")
        review = self.store.claim(child["id"], candidate["review_task_id"])
        self.store.read_artifact(child["id"], candidate["artifact_id"])
        self.store.review(child["id"], review["id"], review["lease"], True, "independently checked", ["candidate read"])
        task = next(t for t in self.store.snapshot()["tasks"] if t["id"] == task["id"])
        self.assertEqual(task["status"], "done")


if __name__ == '__main__':
    unittest.main()
