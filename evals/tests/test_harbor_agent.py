from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
import subprocess
import tempfile
import types
import unittest

from harbor.agents.installed.base import BaseInstalledAgent
from harbor.models.agent.context import AgentContext
from harbor.models.job.config import JobConfig

from evals.harbor.agent import SelforgAgent
from evals.harbor.runner import build_job_config, main as runner_main

REPO_ROOT = Path(__file__).resolve().parents[2]
HARBOR_BIN = Path(sys.prefix) / "bin" / "harbor"

FAKE_SUB = r'''#!/usr/bin/env python3
import json, subprocess, sys
from pathlib import Path

Path("/app/answer.txt").write_text("selforg-harbor-ok", encoding="utf-8")
preflight = subprocess.run([sys.executable, "-m", "selforg.coord_cli", "preflight"],
                           capture_output=True, text=True, timeout=30)
data = json.loads(preflight.stdout)
task = data.get("task")
if task is None:
    print("preflight failed:", preflight.stdout, preflight.stderr)
    sys.exit(2)
sub = subprocess.run([sys.executable, "-m", "selforg.coord_cli", "submit",
                      "--task", task["id"], "--lease", str(task["lease"]),
                      "--content", "answer.txt written", "--summary", "part done"],
                     capture_output=True, text=True, timeout=30)
if sub.returncode != 0:
    print("submit failed:", sub.stdout, sub.stderr)
    sys.exit(3)
goal = subprocess.run([sys.executable, "-m", "selforg.coord_cli", "goal-submit",
                       "--content", "completed answer.txt", "--summary", "goal done"],
                      capture_output=True, text=True, timeout=30)
if goal.returncode != 0:
    print("goal-submit failed:", goal.stdout, goal.stderr)
    sys.exit(4)
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s-e2e"}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "delivered",
                  "usage": {"input_tokens": 88, "output_tokens": 13}}), flush=True)
'''


class FakeEnvironment:
    def __init__(self):
        self.uploads = []
        self.exec_calls = []

    async def exec(self, command, user=None, env=None, cwd=None, timeout_sec=None):
        self.exec_calls.append((command, env))
        return types.SimpleNamespace(return_code=0, stdout="", stderr="")

    async def upload_dir(self, src, dst):
        self.uploads.append(("dir", str(src), dst))

    async def upload_file(self, src, dst):
        self.uploads.append(("file", str(src), dst))


class SelforgAgentTests(unittest.IsolatedAsyncioTestCase):
    def test_subclass_and_job_config_schema(self):
        self.assertTrue(issubclass(SelforgAgent, BaseInstalledAgent))
        self.assertEqual(SelforgAgent.name(), "selforg")
        cfg = build_job_config(
            paths=["/tmp/task-a"], datasets=["terminal-bench@2.0"],
            agents=[{"import_path": "evals.harbor.agent:SelforgAgent",
                     "kwargs": {"organization": "hybrid"}}],
            environment="docker", n_concurrent=2, job_name="t", jobs_dir="/tmp/jobs",
            override_memory_mb=2048,
        )
        parsed = JobConfig.model_validate(cfg)
        self.assertEqual(parsed.n_concurrent_trials, 2)
        self.assertEqual(len(parsed.tasks), 1)

    async def test_install_run_and_context_population_with_fake_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp) / "agent_logs"
            logs.mkdir()
            agent = SelforgAgent(
                logs_dir=logs, organization="hybrid", subharness="claude",
                install_subharness=False, max_seconds=30, workspace_dir="/app",
                subharness_options='{"strict_mcp": true}',
            )
            env = FakeEnvironment()
            await agent.install(env)
            self.assertTrue(any(u[0] == "dir" and u[2].endswith("/selforg") for u in env.uploads))
            self.assertFalse(any("npm install" in c[0] for c in env.exec_calls))
            ctx = AgentContext()
            await agent.run("Write answer", env, ctx)
            self.assertTrue(ctx.is_empty())  # populated after Harbor syncs logs

            (logs / "selforg_result.json").write_text(json.dumps({
                "status": "completed", "reason": "completed",
                "usage": {"input_tokens": 321, "output_tokens": 45},
                "agents_started": 2, "organization": "hybrid", "subharness": "claude",
                "published_submitted": True,
            }), encoding="utf-8")
            agent.populate_context_post_run(ctx)
            self.assertEqual(ctx.n_input_tokens, 321)
            self.assertEqual(ctx.n_output_tokens, 45)
            self.assertEqual(ctx.metadata["selforg_reason"], "completed")
            self.assertEqual(ctx.metadata["selforg_agents_started"], 2)


class InstallBranchTests(unittest.IsolatedAsyncioTestCase):
    async def test_install_subharness_true_generates_valid_bash(self):
        import subprocess as sp
        for sub in ("pi", "claude"):
            with tempfile.TemporaryDirectory() as tmp:
                agent = SelforgAgent(
                    logs_dir=Path(tmp), subharness=sub, install_subharness=True,
                    model="deepseek-flash" if sub == "pi" else "deepseek-flash",
                    subharness_options={"skip_permissions": True},
                )
                env = FakeEnvironment()
                await agent.install(env)
                cmds = [c[0] for c in env.exec_calls]
                node_cmds = [c for c in cmds if "npmmirror.com/binaries/node" in c]
                self.assertTrue(node_cmds, f"no node bootstrap command for {sub}: {cmds}")
                self.assertIn("${NA}", node_cmds[0])
                self.assertIn("mirrors.pku.edu.cn", node_cmds[0])
                self.assertNotIn("install -y npm", node_cmds[0])
                for c in cmds:
                    chk = sp.run(["bash", "-n"], input=c, text=True, capture_output=True)
                    self.assertEqual(chk.returncode, 0, f"bash syntax error for {c}:\n{chk.stderr}")
                if sub == "pi":
                    self.assertTrue(any(u[2].endswith("models.json") for u in env.uploads))
                    agent.logs_dir.mkdir(parents=True, exist_ok=True)
                    ctx = AgentContext()
                    await agent.run("solve task", env, ctx)
                    exec_envs = [e for _, e in env.exec_calls if e and "PI_CODING_AGENT_DIR" in e]
                    self.assertTrue(exec_envs)
                    self.assertEqual(exec_envs[-1].get("IS_SANDBOX") if sub == "claude" else "1", "1")


class RuntimeMountTests(unittest.IsolatedAsyncioTestCase):
    async def test_runtime_mount_skips_install_and_sets_path(self):
        from harbor.models.job.config import JobConfig
        from evals.harbor.runner import build_job_config
        cfg = build_job_config(
            paths=["/tmp/t"], agents=[{"name": "nop"}], environment="docker", n_concurrent=1,
            job_name="m", jobs_dir="/tmp/j",
            environment_mounts=[{
                "type": "image", "source": "myreg/runtime-bundle:v1",
                "target": "/opt/selforg-runtime", "read_only": True,
                "image": {"subpath": "opt/selforg-runtime"},
            }],
        )
        parsed = JobConfig.model_validate(cfg)
        self.assertEqual(parsed.environment.mounts[0]["target"], "/opt/selforg-runtime")

        for sub in ("pi", "claude"):
            with tempfile.TemporaryDirectory() as tmp:
                agent = SelforgAgent(
                    logs_dir=Path(tmp), subharness=sub, install_subharness=False,
                    runtime_mount_dir="/opt/selforg-runtime", model="deepseek-flash",
                )
                env = FakeEnvironment()
                await agent.install(env)
                self.assertFalse(any("npm install" in c[0] for c in env.exec_calls), env.exec_calls)
                ctx = AgentContext()
                await agent.run("solve", env, ctx)
                envs = [e for _, e in env.exec_calls if e and "PATH" in e]
                self.assertTrue(envs)
                self.assertTrue(envs[-1]["PATH"].startswith("/opt/selforg-runtime/bin:"))


class HarborDockerSelforgE2ETests(unittest.TestCase):
    def _write_task(self, base: Path, fake_code: str) -> Path:
        task = base / "task"
        (task / "environment").mkdir(parents=True)
        (task / "tests").mkdir(parents=True)
        (task / "instruction.md").write_text("Create the requested deliverable and submit the goal.\n",
                                            encoding="utf-8")
        (task / "environment" / "Dockerfile").write_text(
            "FROM ubuntu:24.04\n"
            "RUN apt-get update && apt-get install -y python3 && rm -rf /var/lib/apt/lists/*\n"
            "COPY fake_sub.py /usr/local/bin/fake_sub\n"
            "RUN chmod 755 /usr/local/bin/fake_sub\n"
            "WORKDIR /app\n",
            encoding="utf-8",
        )
        (task / "environment" / "fake_sub.py").write_text(fake_code, encoding="utf-8")
        (task / "tests" / "Dockerfile").write_text(
            "FROM ubuntu:24.04\n"
            "WORKDIR /app\n"
            "COPY . /tests/\n",
            encoding="utf-8",
        )
        (task / "tests" / "test.sh").write_text(
            "#!/bin/bash\n"
            "mkdir -p /logs/verifier\n"
            "if [ -f /logs/artifacts/submitted/READY ] && "
            "[ \"$(cat /logs/artifacts/submitted/work/shared/answer.txt 2>/dev/null)\" = \"selforg-harbor-ok\" ]; then\n"
            "  printf '{\"reward\": 1.0, \"submitted_ok\": 1}\\n' > /logs/verifier/reward.json\n"
            "else\n"
            "  printf '{\"reward\": 0.0, \"submitted_ok\": 0}\\n' > /logs/verifier/reward.json\n"
            "fi\n",
            encoding="utf-8",
        )
        (task / "tests" / "test.sh").chmod(0o755)
        (task / "task.toml").write_text(
            'schema_version = "1.4"\n'
            '[task]\nname = "selforg-e2e/submit-test"\n'
            '[verifier]\nenvironment_mode = "separate"\ntimeout_sec = 120.0\n'
            '[agent]\ntimeout_sec = 240.0\n'
            '[environment]\ncpus = 1\nmemory_mb = 1024\n',
            encoding="utf-8",
        )
        return task

    def _run_harbor(self, task: Path, jobs: Path, job_name: str):
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
        cmd = [
            str(HARBOR_BIN), "run", "-p", str(task), "-a", "evals.harbor.agent:SelforgAgent",
            "--ak", "organization=hybrid", "--ak", "subharness=claude",
            "--ak", "subharness_executable=/usr/local/bin/fake_sub",
            "--ak", "install_subharness=false", "--ak", "workspace_dir=/app",
            "--ak", "max_seconds=90", "-e", "docker", "-n", "1", "-y",
            "-o", str(jobs), "--job-name", job_name,
        ]
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), env=env,
                              capture_output=True, text=True, timeout=420)
        job_dir = jobs / job_name
        trial_files = list(job_dir.glob("*/result.json")) if job_dir.is_dir() else []
        self.assertTrue(trial_files, f"no trial result. stdout={proc.stdout[-2000:]} stderr={proc.stderr[-2000:]}")
        return trial_files[0], proc

    def test_harbor_run_selforg_submits_snapshot_and_grades_in_separate_verifier(self):
        if not HARBOR_BIN.exists():
            self.skipTest("harbor CLI not next to interpreter")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task = self._write_task(base, FAKE_SUB)
            trial_file, proc = self._run_harbor(task, base / "jobs", "selforg-e2e")
            job_dir = trial_file.parent.parent
            trial_data = json.loads(trial_file.read_text(encoding="utf-8"))
            if trial_data.get("exception_info") or not trial_data.get("verifier_result"):
                agent_log = trial_file.parent / "agent" / "selforg-run.log"
                log_tail = agent_log.read_text()[-3000:] if agent_log.is_file() else "no agent log"
                self.fail(f"harbor trial error: {trial_data.get('exception_info')}\nstdout={proc.stdout[-1500:]}\nagent_log={log_tail}")
            self.assertEqual(trial_data["verifier_result"]["rewards"]["reward"], 1.0,
                             json.dumps(trial_data)[:1500])
            agent_res = trial_data["agent_result"]
            self.assertEqual(agent_res["n_input_tokens"], 88)
            self.assertEqual(agent_res["n_output_tokens"], 13)
            self.assertEqual(agent_res["metadata"]["selforg_reason"], "completed")
            self.assertTrue(agent_res["metadata"]["selforg_published_submitted"])

            self.assertEqual(runner_main(["--summarize", str(job_dir)]), 0)
            csv_text = (job_dir / "summary.csv").read_text(encoding="utf-8")
            self.assertIn("completed", csv_text)

    def test_harbor_selforg_live_workspace_without_goal_submit_scores_zero(self):
        if not HARBOR_BIN.exists():
            self.skipTest("harbor CLI not next to interpreter")
        nosubmit = r'''#!/usr/bin/env python3
import json
from pathlib import Path
Path("/app/answer.txt").write_text("selforg-harbor-ok", encoding="utf-8")
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "no goal submit",
                  "usage": {"input_tokens": 5, "output_tokens": 2}}), flush=True)
'''
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task = self._write_task(base, nosubmit)
            trial_file, proc = self._run_harbor(task, base / "jobs", "selforg-nosubmit")
            trial_data = json.loads(trial_file.read_text(encoding="utf-8"))
            self.assertIsNone(trial_data.get("exception_info"), str(trial_data.get("exception_info")))
            self.assertEqual(trial_data["verifier_result"]["rewards"]["reward"], 0.0, json.dumps(trial_data)[:1200])
            self.assertEqual(trial_data["agent_result"]["metadata"]["selforg_published_submitted"], False)
            self.assertFalse(trial_data["agent_result"]["metadata"].get("selforg_published_submitted", True))


if __name__ == "__main__":
    unittest.main()
