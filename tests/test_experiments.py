from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from evals.harbor.experiments import (
    build_child_env,
    read_env_file,
    resolve_verifier_mode,
    run_experiments,
    subharness_defaults,
)
from evals.harbor.tasks_commit0 import build_task


class ExperimentsHelperTests(unittest.TestCase):
    def test_env_file_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / ".env"
            f.write_text('# comment\nexport DEEPSEEK_API_KEY="sk-test-123"\nOTHER=abc\n\n', encoding="utf-8")
            env = read_env_file(f)
            self.assertEqual(env["DEEPSEEK_API_KEY"], "sk-test-123")
            self.assertEqual(env["OTHER"], "abc")

    def test_deepseek_env_mapping_and_no_secret_in_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            env_file = base / "secret.env"
            env_file.write_text("OPENAI_API_KEY=sk-super-secret-value-999\n", encoding="utf-8")
            child = build_child_env({"PATH": "/usr/bin"}, env_file, "deepseek/deepseek-flash", "deepseek-flash")
            self.assertEqual(child["DEEPSEEK_API_KEY"], "sk-super-secret-value-999")
            self.assertEqual(child["ANTHROPIC_AUTH_TOKEN"], "sk-super-secret-value-999")
            self.assertEqual(child["ANTHROPIC_BASE_URL"], "https://api.deepseek.com/anthropic")

            summary = run_experiments(
                task_paths=[str(base / "commit0-duo")], subharnesses=["pi", "claude"],
                modes=["single", "hybrid"], jobs_dir=base / "jobs", prefix="unit",
                dry_run=True, env_file=env_file,
            )
            self.assertEqual(len(summary["jobs"]), 4)
            for cfg_file in (base / "jobs" / "_experiment_configs").glob("*.json"):
                text = cfg_file.read_text(encoding="utf-8")
                self.assertNotIn("sk-super-secret-value-999", text)
            self.assertEqual(resolve_verifier_mode("auto", [str(base / "commit0-duo")]), "commit0")
            self.assertEqual(resolve_verifier_mode("auto", [str(base / "polyglot-c-py")]), "task")

    def test_workspace_matrix_and_pi_status_are_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for live in (False, True):
                summary = run_experiments(
                    task_paths=[str(base / "commit0-duo")], subharnesses=["pi", "claude"],
                    modes=["single", "centralized", "decentralized", "hybrid"],
                    jobs_dir=base / "jobs", dry_run=True, grade_workspace=live,
                )
                for job in summary["jobs"]:
                    cfg = json.loads(Path(job["config"]).read_text())
                    kw = cfg["agents"][0]["kwargs"]
                    single = kw["organization"] == "single"
                    self.assertEqual(kw["max_agents"], 1 if single else 5)
                    expected = kw["subharness"] == "pi" and kw["organization"] == "hybrid"
                    self.assertEqual(kw.get("backend_options", {}).get("hybrid_status", False), expected)
                    self.assertEqual(cfg["verifier"]["env"]["GRADING_SOURCE"],
                                     "live" if live or single else "submitted")
            with self.assertRaises(ValueError):
                run_experiments(task_paths=["task"], subharnesses=["pi"], modes=["hybrid"],
                                verifier_mode="task", dry_run=True, grade_workspace=True)

    def test_runtime_bundle_image_mounts_in_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            summary = run_experiments(
                task_paths=[str(base / "task1")], subharnesses=["pi"], modes=["hybrid"],
                jobs_dir=base / "jobs", prefix="mt", dry_run=True,
                runtime_bundle_image="myreg/runtime-bundle:v1",
            )
            cfg_path = Path(summary["jobs"][0]["config"])
            cfg = json.loads(cfg_path.read_text())
            self.assertEqual(cfg["environment"]["mounts"][0]["source"], "myreg/runtime-bundle:v1")
            self.assertEqual(cfg["environment"]["mounts"][0]["image"]["subpath"], "opt/selforg-runtime")
            self.assertEqual(cfg["agents"][0]["kwargs"]["runtime_mount_dir"], "/opt/selforg-runtime")
            self.assertFalse(cfg["agents"][0]["kwargs"]["install_subharness"])

    def test_subharness_defaults(self):
        pi = subharness_defaults("pi", install_subharness=False)
        self.assertEqual(pi["model"], "deepseek/deepseek-flash")
        self.assertFalse(pi["install_subharness"])
        cl = subharness_defaults("claude", install_subharness=True)
        self.assertIn("--effort", cl["subharness_options"]["extra_args"])
        self.assertTrue(cl["install_subharness"])

    def test_task_generator_custom_base_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "src" / "sqlparse"
            (repo / "sqlparse").mkdir(parents=True)
            (repo / "sqlparse" / "__init__.py").write_text("pass\n")
            (repo / "tests").mkdir()
            (repo / "tests" / "test_x.py").write_text("def test_x(): pass\n")
            tdir = build_task("sqlparse", base / "src", base / "out",
                              base_image="registry.example.com/selforg/runtime-base:v1")
            env_df = (tdir / "environment" / "Dockerfile").read_text()
            ver_df = (tdir / "tests" / "Dockerfile").read_text()
            self.assertIn("FROM registry.example.com/selforg/runtime-base:v1", env_df)
            self.assertIn("FROM registry.example.com/selforg/runtime-base:v1", ver_df)


if __name__ == "__main__":
    unittest.main()
