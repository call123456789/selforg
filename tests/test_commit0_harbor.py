from __future__ import annotations

import json
from pathlib import Path
import tempfile
import tomllib
import unittest

from evals.harbor.commit0_grader import (
    package_layout,
    parse_junit,
    evaluate_tree,
    run_from_env,
)
from evals.harbor.runner import build_job_config
from evals.harbor.tasks_commit0 import build_task


class GraderTests(unittest.TestCase):
    def test_parse_junit_counts_real_outcomes(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "r.xml"
            xml.write_text(
                '<?xml version="1.0"?><testsuites><testsuite tests="5">'
                '<testcase name="a"/><testcase name="b"><failure message="x"/></testcase>'
                '<testcase name="c"><error message="e"/></testcase>'
                '<testcase name="d"><skipped/></testcase><testcase name="e"/>'
                '</testsuite></testsuites>',
                encoding="utf-8",
            )
            st = parse_junit(xml)
            self.assertEqual(st, {"passed": 2, "failed": 2, "skipped": 1, "collected": 5})
            self.assertEqual(parse_junit(Path(tmp) / "missing.xml")["passed"], 0)

    def test_evaluate_restores_pristine_tests_and_sums(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "src"
            (src / "tests").mkdir(parents=True)
            (src / "pkg.py").write_text("def f(): return 2\n", encoding="utf-8")
            (src / "tests" / "test_cheat.py").write_text("assert True  # agent tampered test\n", encoding="utf-8")
            pristine = base / "pristine" / "p1" / "tests"
            pristine.mkdir(parents=True)
            (pristine / "test_real.py").write_text("assert False  # original official test\n", encoding="utf-8")

            cfg = {"denominator": 10, "per_pkg_timeout_sec": 5,
                   "packages": [{"name": "p1", "dir": ".", "src": ".", "denominator": 10}]}

            def fake_runner(pkg_dir, src_dir, junit_path, timeout_sec, log_path):
                # Verifier must have restored official test filename over agent's tampered file.
                assert (pkg_dir / "tests" / "test_real.py").is_file()
                assert not (pkg_dir / "tests" / "test_cheat.py").exists()
                junit_path.write_text('<testsuite><testcase name="t1"/><testcase name="t2"/></testsuite>',
                                      encoding="utf-8")
                return {"passed": 2, "failed": 0, "skipped": 0, "collected": 2, "timed_out": 0, "exit_code": 0}

            rewards = evaluate_tree(src, base / "pristine", cfg, base / "logs", runner=fake_runner)
            self.assertEqual(rewards["reward"], 0.2)
            self.assertEqual(rewards["passed"], 2)
            self.assertEqual(rewards["passed_p1"], 2)

    def test_run_from_env_requires_ready_for_submitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "artifacts" / "workspace").mkdir(parents=True)
            cfg_file = base / "config.json"
            cfg_file.write_text(json.dumps({
                "denominator": 100, "packages": [],
            }), encoding="utf-8")
            env = {"COMMIT0_CONFIG": str(cfg_file), "GRADING_SOURCE": "submitted",
                   "ARTIFACTS_ROOT": str(base / "artifacts"), "VERIFIER_LOGS": str(base / "logs")}
            out = run_from_env(env)
            self.assertEqual(out["reward"], 0.0)
            self.assertEqual(out["submitted"], 0)

    def test_package_layout_matches_doc_test_totals(self):
        for task, expected in [("flask", 477), ("sqlparse", 460), ("duo", 675), ("trio", 1152)]:
            pkgs = package_layout(task)
            self.assertEqual(sum(p["denominator"] for p in pkgs), expected)


class GeneratorTests(unittest.TestCase):
    def test_build_task_strips_git_and_bakes_pristine_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src_dir = base / "repos"
            repo = src_dir / "sqlparse"
            (repo / "sqlparse").mkdir(parents=True)
            (repo / ".git").mkdir()
            (repo / ".git" / "config").write_text("x")
            (repo / "sqlparse" / "__init__.py").write_text("pass\n")
            (repo / "tests").mkdir()
            (repo / "tests" / "test_x.py").write_text("def test_x(): pass\n")
            out_dir = base / "tasks"
            tdir = build_task("sqlparse", src_dir, out_dir)
            self.assertFalse((tdir / "environment" / "repo" / "sqlparse" / ".git").exists())
            self.assertTrue((tdir / "tests" / "pristine" / "sqlparse" / "tests" / "test_x.py").is_file())
            toml_data = tomllib.loads((tdir / "task.toml").read_text())
            self.assertEqual(toml_data["verifier"]["environment_mode"], "separate")
            self.assertEqual(toml_data["verifier"]["environment_mode"], "separate")
            self.assertEqual(toml_data["environment"]["network_mode"], "public")
            cfg = json.loads((tdir / "tests" / "config.json").read_text())
            self.assertEqual(cfg["denominator"], 460)
            self.assertTrue((tdir / "tests" / "commit0_grader.py").is_file())

    def test_runner_config_includes_verifier_env(self):
        cfg = build_job_config(paths=["/tmp/t"], agents=[{"name": "nop"}], environment="docker",
                               n_concurrent=1, job_name="j", jobs_dir="/tmp/jobs",
                               verifier_env={"GRADING_SOURCE": "live"})
        self.assertEqual(cfg["verifier"]["env"]["GRADING_SOURCE"], "live")


if __name__ == "__main__":
    unittest.main()
