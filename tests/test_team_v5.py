import tempfile
import unittest
from pathlib import Path

from selforg.cli import DEFAULT_CONFIG, load_config
from selforg.store import Conflict, Store


class TeamV5Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def store(self):
        store = Store(Path(self.tmp.name) / "run")
        store.initialize("Deliver the result", "Check the exact artifact", organization="team",
                         max_agents=5, min_contributors=4)
        store.seed_agents([{"id": "agent-1", "backend_profile": "default"}])
        return store

    def peer_task(self, store, key, kind):
        task = store.create_task("agent-1", key=key, title=key, description="bounded work",
                                 acceptance="concrete checks", kind=kind)
        peer = store.spawn("agent-1", key="spawn-" + key, reason="bounded contribution",
                           task_id=task["id"])["id"]
        store.activate_skill(peer, kind)
        lease = store.claim(peer, task["id"])["lease"]
        store.submit(peer, task["id"], lease, "actual result for " + key,
                     "completed " + key, ["public input checked"])
        return peer

    def test_team_delivery_needs_four_contributors_and_two_execute_authors(self):
        store = self.store()
        with self.assertRaisesRegex(Conflict, "team organization"):
            store.submit_goal("agent-1", "final", "integrated result", ["public requirements"])
        one = self.peer_task(store, "execute-1", "execute")
        two = self.peer_task(store, "execute-2", "execute")
        three = self.peer_task(store, "inspect-1", "supervise")
        self.assertEqual(store.snapshot()["organization"]["contributors"], sorted([one, two, three]))
        store.submit_goal("agent-1", "final", "integrated result", ["public requirements"])
        self.assertEqual(store.snapshot()["status"], "completed")
        self.assertEqual(store.snapshot()["organization"]["contributors"],
                         sorted(["agent-1", one, two, three]))

    def test_team_rejects_reports_with_only_one_execute_author(self):
        store = self.store()
        one = self.peer_task(store, "execute-1", "execute")
        two = self.peer_task(store, "inspect-1", "supervise")
        three = self.peer_task(store, "inspect-2", "supervise")
        self.assertEqual(len(store.snapshot()["organization"]["contributors"]), 3)
        with self.assertRaisesRegex(Conflict, "two distinct execute-task authors"):
            store.submit_goal("agent-1", "final", "integrated result", ["public requirements"])

    def test_team_config_requires_three_contributors_at_most_capacity(self):
        path = Path(self.tmp.name) / "team.toml"
        path.write_text(DEFAULT_CONFIG.replace('organization = "hybrid"', 'organization = "team"')
                        .replace("min_contributors = 0", "min_contributors = 4")
                        .replace("max_agents = 8", "max_agents = 5"))
        config = load_config(path)
        self.assertEqual(config["organization"], "team")
        self.assertEqual(config["min_contributors"], 4)
        for fragment in ("min_contributors = 2", "min_contributors = 6"):
            path.write_text(DEFAULT_CONFIG.replace('organization = "hybrid"', 'organization = "team"')
                            .replace("min_contributors = 0", fragment)
                            .replace("max_agents = 8", "max_agents = 5"))
            with self.assertRaises(Conflict):
                load_config(path)


if __name__ == "__main__":
    unittest.main()
