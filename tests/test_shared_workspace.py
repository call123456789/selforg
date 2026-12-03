import tempfile
import unittest
from pathlib import Path

from selforg.cli import load_config
from selforg.runtime import Toolset
from selforg.store import Store


class SharedWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "run"
        self.store = Store(self.root)
        self.store.initialize("goal", "acceptance")

    def tearDown(self):
        self.tmp.cleanup()

    def test_shared_workspace_gives_every_agent_the_same_directory(self):
        config = {"shared_workspace": True, "tools": {"allow_commands": False}}
        first = Toolset(self.store, "agent-1", config)
        second = Toolset(self.store, "agent-2", config)
        self.assertEqual(first.workspace, second.workspace)
        self.assertEqual(first.workspace, (self.root / "work" / "shared").resolve())
        # Both agents can act on the same file through their ordinary work path.
        path = first._path("work/report.md", write=True)
        path.write_text("shared", encoding="utf-8")
        self.assertEqual(second._path("work/report.md").read_text(encoding="utf-8"), "shared")

    def test_workspaces_stay_private_by_default(self):
        config = {"tools": {"allow_commands": False}}
        first = Toolset(self.store, "agent-1", config)._path("work/x.txt", write=True)
        second = Toolset(self.store, "agent-2", config)._path("work/x.txt", write=True)
        self.assertNotEqual(first, second)

    def test_shared_workspace_conflicts_with_answer_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text('[run]\nshared_workspace = true\nprotect_hidden_answers = true\n', encoding="utf-8")
            with self.assertRaises(Exception):
                load_config(config)

    def test_shared_workspace_must_be_boolean(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text('[run]\nshared_workspace = "yes"\n', encoding="utf-8")
            with self.assertRaises(Exception):
                load_config(config)


if __name__ == "__main__":
    unittest.main()
