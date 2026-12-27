from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from evals.harbor.runner import (
    default_uv_mirror_env,
    build_job_config,
    main as runner_main,
    parse_agent_spec,
    summarize_job,
)
from evals.harbor.spec import as_bool, as_dict, build_bootstrap_spec, normalize_subharness_model, pi_deepseek_models_json
from selforg.meta import MetaRunner
from selforg.state_port import InMemoryStateBackend

REPO_ROOT = Path(__file__).resolve().parent.parent


class SpecTests(unittest.TestCase):
    def test_pi_deepseek_models_config_and_normalize(self):
        cfg = pi_deepseek_models_json("deepseek-flash")
        prov = cfg["providers"]["deepseek"]
        self.assertEqual(prov["apiKey"], "DEEPSEEK_API_KEY")
        self.assertEqual(prov["models"][0]["id"], "deepseek-flash")
        self.assertEqual(prov["models"][0]["thinkingLevelMap"]["xhigh"], "max")
        self.assertEqual(normalize_subharness_model("pi", "deepseek-flash"), "deepseek/deepseek-flash")
        self.assertEqual(normalize_subharness_model("claude", "deepseek-flash"), "deepseek-flash")
    def test_bool_and_dict_helpers(self):
        self.assertTrue(as_bool("true"))
        self.assertFalse(as_bool("false"))
        self.assertTrue(as_bool(True))
        self.assertEqual(as_dict('{"a": 1}'), {"a": 1})
        self.assertEqual(as_dict(None), {})

    def test_bootstrap_spec_validation(self):
        spec = build_bootstrap_spec(instruction="solve", model_name="m1",
                                    kwargs={"organization": "single", "subharness": "codex"})
        self.assertEqual(spec["organization"], "single")
        self.assertEqual(spec["subharness"], "codex")
        self.assertEqual(spec["model"], "m1")
        self.assertEqual(spec["workspace_dir"], "/app")
        self.assertEqual(spec["subharness_retries"], 1)
        with self.assertRaises(ValueError):
            build_bootstrap_spec(instruction="x", model_name=None, kwargs={"organization": "bogus"})


class RunnerHelperTests(unittest.TestCase):
    def test_uv_mirror_env_urls(self):
        env = default_uv_mirror_env()
        self.assertIn("gh-proxy.com", env["UV_INSTALLER_GITHUB_BASE_URL"])
        self.assertIn("python-build-standalone", env["UV_PYTHON_INSTALL_MIRROR"])
        self.assertIn("pku.edu.cn", env["UV_DEFAULT_INDEX"])
    def test_parse_agent_spec_kwargs_and_nesting(self):
        a = parse_agent_spec('selforg:organization=hybrid,max_seconds=120,subharness_options={"bypass_sandbox":true,"tag":"a,b"}', model="m-x")
        self.assertEqual(a["import_path"], "evals.harbor.agent:SelforgAgent")
        self.assertEqual(a["model_name"], "m-x")
        self.assertEqual(a["kwargs"]["max_seconds"], 120)
        self.assertEqual(a["kwargs"]["subharness_options"]["tag"], "a,b")
        b = parse_agent_spec("claude-code", model="claude-sonnet")
        self.assertEqual(b["name"], "claude-code")
        self.assertNotIn("import_path", b)

    def test_build_and_summarize(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job1"
            (job_dir / "trialA").mkdir(parents=True)
            trial = {
                "trial_name": "trialA", "task_name": "bench/t1",
                "agent_info": {"name": "selforg"},
                "config": {"agent": {"name": None, "model_name": "m1"}},
                "agent_result": {"n_input_tokens": 100, "n_output_tokens": 20, "cost_usd": None,
                                 "metadata": {"selforg_reason": "completed", "selforg_agents_started": 1}},
                "verifier_result": {"rewards": {"reward": 1.0, "passed": 5}},
                "exception_info": None,
            }
            (job_dir / "trialA" / "result.json").write_text(json.dumps(trial), encoding="utf-8")
            rows = summarize_job(job_dir)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["reward"], 1.0)
            self.assertEqual(rows[0]["selforg_reason"], "completed")
            self.assertEqual(runner_main(["--summarize", str(job_dir)]), 0)
            self.assertTrue((job_dir / "summary.csv").is_file())


class WorkspaceOverrideAndBootstrapTests(unittest.IsolatedAsyncioTestCase):
    async def test_workspace_dir_override_snapshot(self):
        custom_ws = Path(self._tmpdir())

        class H:
            capabilities = frozenset()
            kind = "fake"
            def build_argv(self, spec):
                return []
            async def run(self, spec, on_event=None):
                assert spec.workspace == custom_ws
                (spec.workspace / "out.txt").write_text("ok", encoding="utf-8")
                from selforg.subharness import SubAgentResult
                return SubAgentResult("completed", 0)

        backend = InMemoryStateBackend()
        runner = MetaRunner(Path(self._tmpdir()) / "rundir", backend, {
            "goal": "g", "acceptance": "a", "organization": "single", "subharness": "fake",
            "workspace_dir": str(custom_ws), "max_seconds": 5,
        }, subharness_factory=lambda kind: H())
        s = await runner.run()
        self.assertEqual(s["reason"], "completed")
        self.assertTrue((custom_ws / "out.txt").is_file())

    def _tmpdir(self):
        if not hasattr(self, "_td"):
            self._td = tempfile.TemporaryDirectory()
            self.addCleanup(self._td.cleanup)
        return self._td.name


class BootstrapLocalTests(unittest.TestCase):
    def test_bootstrap_publishes_only_submitted_for_hybrid(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ws = base / "ws"
            ws.mkdir()
            logs_root = base / "logs"
            fake = base / "fake_pi.py"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "sys.stdin.read()\n"
                "Path('work.txt').write_text('work-done', encoding='utf-8')\n"
                "print(json.dumps({'type':'result','is_error':False,'result':'done',"
                "'usage':{'input_tokens':10,'output_tokens':3}}), flush=True)\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            spec = {
                "goal": "g", "acceptance": "a", "organization": "hybrid", "subharness": "pi",
                "subharness_executable": str(fake), "workspace_dir": str(ws),
                "max_seconds": 10, "max_agents": 2, "logs_root": str(logs_root),
            }
            spec_file = base / "spec.json"
            spec_file.write_text(json.dumps(spec), encoding="utf-8")
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
            proc = subprocess.run([sys.executable, str(REPO_ROOT / "evals/harbor/bootstrap.py"), str(spec_file)],
                                  cwd=base, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            # Agent did NOT submit goal, so no published/submitted snapshot.
            self.assertFalse((logs_root / "artifacts" / "submitted").exists())
            summary = json.loads((logs_root / "agent" / "selforg_result.json").read_text())
            self.assertFalse(summary["published_submitted"])
            self.assertTrue((logs_root / "artifacts" / "workspace" / "work.txt").is_file())


if __name__ == "__main__":
    unittest.main()
