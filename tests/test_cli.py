from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from selforg.cli import DEFAULT_CONFIG, load_config, main
from selforg.store import Conflict


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write_toml(self, text, name="cfg.toml"):
        p = self.base / name
        p.write_text(text, encoding="utf-8")
        return p

    def call_main(self, argv):
        return main(argv)

    def test_default_and_custom_config(self):
        default_cfg = load_config(self.write_toml(DEFAULT_CONFIG))
        self.assertEqual(default_cfg["organization"], "hybrid")
        self.assertEqual(default_cfg["subharness"], "pi")
        self.assertTrue(default_cfg["shared_workspace"])

        cfg = load_config(self.write_toml(
            '[run]\norganization = "single"\nsubharness = "codex"\nmodel = "gpt-x"\n'
            'max_seconds = 60\nsubharness_options = { bypass_sandbox = true }\n[backend]\n'
        ))
        self.assertEqual(cfg["subharness"], "codex")
        self.assertEqual(cfg["max_agents"], 1)
        self.assertEqual(cfg["model"], "gpt-x")
        self.assertEqual(cfg["subharness_options"], {"bypass_sandbox": True})

    def test_invalid_config_fields_rejected(self):
        bad_cases = [
            '[run]\norganization = "team"\n',
            '[run]\nsubharness = "unknown"\n',
            '[run]\nlegacy_tool = true\n',
            '[run]\nnative_command = ["x"]\n',
            '[tools]\nallow_commands = true\n',
            '[run]\nmax_seconds = -1\n',
            '[run]\norganization = "centralized"\nmax_agents = 1\n',
        ]
        for i, text in enumerate(bad_cases):
            with self.assertRaises(Conflict, msg=text):
                load_config(self.write_toml(text, f"bad{i}.toml"))

    def test_init_and_status_and_protected_input(self):
        input_file = self.base / "task.json"
        input_file.write_text('{"question": "2+2?"}', encoding="utf-8")
        run_dir = self.base / "run-ok"
        rc = self.call_main(["init", str(run_dir), "--goal", "Solve", "--acceptance", "Correct",
                             "--input", str(input_file)])
        self.assertEqual(rc, 0)
        self.assertTrue((run_dir / "config.toml").is_file())
        self.assertTrue((run_dir / "input" / "task.json").is_file())
        self.assertEqual(load_config(run_dir / "config.toml")["subharness"], "pi")
        self.assertEqual(self.call_main(["status", str(run_dir)]), 0)
        # Re-init into non-empty dir fails with exit code 1
        with self.assertRaises(SystemExit) as ctx:
            self.call_main(["init", str(run_dir), "--goal", "Other", "--acceptance", "X"])
        self.assertEqual(ctx.exception.code, 1)

        protected_cfg = self.write_toml(
            '[run]\nprotect_hidden_answers = true\nsubharness = "claude"\n', "protected.toml")
        bad_input = self.base / "bad_input.json"
        bad_input.write_text('{"question": "q", "answer": "secret"}', encoding="utf-8")
        protected_run = self.base / "protected-run"
        with self.assertRaises(SystemExit) as ctx2:
            self.call_main(["init", str(protected_run), "--goal", "g", "--acceptance", "a",
                            "--input", str(bad_input), "--config", str(protected_cfg)])
        self.assertEqual(ctx2.exception.code, 1)
        self.assertFalse((protected_run / "state.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
