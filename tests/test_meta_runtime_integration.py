from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from selforg.cli import load_config
from selforg.runtime import Runner
from selforg.store import Conflict, Store

FAKE_CLAUDE = '''#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path

prompt = sys.stdin.read()
mode = os.environ.get("FAKE_SINGLE", "0")
if mode != "1":
    proc = subprocess.run([sys.executable, "-m", "selforg.coord_cli", "list"],
                          capture_output=True, text=True, timeout=10)
    if proc.returncode != 0:
        print(json.dumps({"type": "result", "is_error": True, "result": proc.stdout + proc.stderr}))
        sys.exit(2)
    Path("coord-list-ok.txt").write_text(proc.stdout, encoding="utf-8")

Path("agent-proof.txt").write_text("agent_id=" + os.environ["SELFORG_AGENT_ID"], encoding="utf-8")
print(json.dumps({"type": "system", "subtype": "init", "session_id": "sess-e2e"}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "result": "done len=" + str(len(prompt)), "session_id": "sess-e2e",
                  "usage": {"input_tokens": 42, "output_tokens": 7}}), flush=True)
'''


class MetaRuntimeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.fake = self.base / "fake_claude.py"
        self.fake.write_text(FAKE_CLAUDE, encoding="utf-8")
        self.fake.chmod(0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def load_toml(self, text):
        path = self.base / "cfg.toml"
        path.write_text(text, encoding="utf-8")
        return load_config(path)

    def test_config_validation(self):
        cfg = self.load_toml('[run]\nnative_runtime = true\nsubharness = "claude"\n[backend]\ntype = "codex"\n')
        self.assertEqual(cfg["subharness"], "claude")
        with self.assertRaises(Conflict):
            self.load_toml('[run]\nsubharness = "bogus"\n')
        with self.assertRaises(Conflict):
            self.load_toml('[run]\nsubharness_options = "not-a-table"\n')
        with self.assertRaises(Conflict):
            self.load_toml('[run]\nsubharness_extra_args = [1, 2]\n')

    def test_runner_native_single_uses_meta_and_real_subprocess(self):
        run_dir = self.base / "single-run"
        store = Store(run_dir)
        store.initialize("Write a file", "file exists", organization="single", max_agents=1)
        runner = Runner(store, {
            "organization": "single", "native_runtime": True, "subharness": "claude",
            "subharness_executable": str(self.fake),
            "subharness_options": {}, "subharness_extra_args": [],
            "max_agents": 1, "max_seconds": 15,
            "backend": {"type": "codex"},
        }, {"agent-1": object()})
        # Inject FAKE_SINGLE via config environment on runner process briefly.
        import os
        old = os.environ.get("FAKE_SINGLE")
        os.environ["FAKE_SINGLE"] = "1"
        try:
            summary = asyncio.run(runner.run())
        finally:
            if old is None:
                os.environ.pop("FAKE_SINGLE", None)
            else:
                os.environ["FAKE_SINGLE"] = old
        self.assertEqual(summary["reason"], "completed")
        self.assertTrue((run_dir / "work" / "shared" / "agent-proof.txt").is_file())
        self.assertIn("agent-1", (run_dir / "work" / "shared" / "agent-proof.txt").read_text())
        self.assertTrue((run_dir / "subharness-agent-1.jsonl").is_file())

    def test_runner_hybrid_subprocess_calls_coord_cli_with_env_identity(self):
        run_dir = self.base / "hyb-run"
        store = Store(run_dir)
        store.initialize("Coordinate", "coord-list-ok exists", organization="hybrid", max_agents=2)
        runner = Runner(store, {
            "organization": "hybrid", "native_runtime": True, "subharness": "claude",
            "subharness_executable": str(self.fake),
            "subharness_options": {}, "subharness_extra_args": [],
            "max_agents": 2, "max_seconds": 15,
            "backend": {"type": "codex"},
        }, {"agent-1": object()})
        import os
        old = os.environ.get("FAKE_SINGLE")
        os.environ["FAKE_SINGLE"] = "0"
        try:
            summary = asyncio.run(runner.run())
        finally:
            if old is None:
                os.environ.pop("FAKE_SINGLE", None)
            else:
                os.environ["FAKE_SINGLE"] = old
        # Sub-agent called coord_cli list successfully, proving env identity and PYTHONPATH wiring.
        self.assertTrue((run_dir / "work" / "shared" / "coord-list-ok.txt").is_file(),
                        f"summary={summary}")
        self.assertEqual(summary["usage"]["input_tokens"], 42)


if __name__ == "__main__":
    unittest.main()
