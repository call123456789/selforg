"""Harbor InstalledAgent adapter for selforg (runs the meta-harness inside the task sandbox).

Requires Harbor installed (keep outside selforg core). Usage with Harbor CLI:
  harbor run -p <task> -a evals.harbor.agent:SelforgAgent \
    --ak organization=hybrid --ak subharness=claude -m <model>
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any

from harbor.agents.installed.base import BaseInstalledAgent
from harbor.models.agent.context import AgentContext

from .spec import as_bool, build_bootstrap_spec

REMOTE_SRC = "/opt/selforg-meta"

_CLI_INSTALL = {
    "claude": ("claude", None),  # special official installer below
    "codex": ("codex", "npm install -g @openai/codex"),
    "pi": ("pi", "npm install -g @mariozechner/pi-coding-agent"),
    "kimi": ("kimi", "npm install -g @moonshot-ai/kimi-code"),
    "kimi-code": ("kimi", "npm install -g @moonshot-ai/kimi-code"),
    "claude-code": ("claude", None),
}

_AUTH_ENV_KEYS = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "MOONSHOT_API_KEY", "KIMI_API_KEY",
    "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
)


class SelforgAgent(BaseInstalledAgent):
    def __init__(self, logs_dir, *args, **kwargs):
        self.org = kwargs.pop("organization", "hybrid")
        self.subharness = kwargs.pop("subharness", "claude")
        self.subharness_executable = kwargs.pop("subharness_executable", "") or ""
        self.acceptance = kwargs.pop("acceptance", None)
        self.max_seconds = float(kwargs.pop("max_seconds", 1800))
        self.max_agents = int(kwargs.pop("max_agents", 4))
        self.max_tokens = int(kwargs.pop("max_tokens", 0) or 0)
        self.max_decisions = int(kwargs.pop("max_decisions", 10000))
        self.subharness_retries = int(kwargs.pop("subharness_retries", 1))
        self.subharness_retry_delay = float(kwargs.pop("subharness_retry_delay", 2.0))
        self.workspace_dir = kwargs.pop("workspace_dir", "/app")
        self.logs_root = kwargs.pop("logs_root", "/logs")
        self.subharness_options = kwargs.pop("subharness_options", {})
        self.backend_options = kwargs.pop("backend_options", {})
        self.install_subharness = as_bool(kwargs.pop("install_subharness", True))
        self.thinking = kwargs.pop("thinking", "off")
        self.extra_instructions = kwargs.pop("extra_instructions", "")
        self.custom_model = kwargs.pop("model", None)
        super().__init__(logs_dir, *args, **kwargs)

    @staticmethod
    def name() -> str:
        return "selforg"

    async def install(self, environment) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        pkg_dir = repo_root / "selforg"
        bootstrap_py = Path(__file__).resolve().parent / "bootstrap.py"
        if not pkg_dir.is_dir() or not bootstrap_py.is_file():
            raise RuntimeError(f"selforg package/bootstrap not found under {repo_root}")
        await self.exec_as_root(environment, command=f"mkdir -p {REMOTE_SRC}")
        await environment.upload_dir(pkg_dir, f"{REMOTE_SRC}/selforg")
        await environment.upload_file(bootstrap_py, f"{REMOTE_SRC}/bootstrap.py")
        await self.exec_as_root(environment, command=f"chmod -R a+rX {REMOTE_SRC}")

        if self.install_subharness and self.subharness in _CLI_INSTALL and not self.subharness_executable:
            bin_name, npm_cmd = _CLI_INSTALL[self.subharness]
            if npm_cmd:
                await self.exec_as_root(
                    environment,
                    command=f"command -v {bin_name} || (command -v npm || (apt-get update && apt-get install -y nodejs npm)); "
                            f"command -v {bin_name} || {npm_cmd}",
                    timeout_sec=600,
                )
            else:
                await self.exec_as_agent(
                    environment,
                    command='export PATH="$HOME/.local/bin:$PATH"; command -v claude || '
                            "curl -fsSL https://downloads.claude.ai/claude-code-releases/bootstrap.sh | bash",
                    timeout_sec=600,
                )

    async def run(self, instruction: str, environment, context: AgentContext) -> None:
        spec = build_bootstrap_spec(
            instruction=instruction,
            model_name=self.custom_model or self.model_name,
            kwargs={
                "organization": self.org,
                "subharness": self.subharness,
                "subharness_executable": self.subharness_executable,
                "acceptance": self.acceptance,
                "max_seconds": self.max_seconds,
                "max_agents": self.max_agents,
                "max_tokens": self.max_tokens,
                "max_decisions": self.max_decisions,
                "subharness_retries": self.subharness_retries,
                "subharness_retry_delay": self.subharness_retry_delay,
                "workspace_dir": self.workspace_dir,
                "logs_root": self.logs_root,
                "subharness_options": self.subharness_options,
                "backend_options": self.backend_options,
                "thinking": self.thinking,
                "extra_instructions": self.extra_instructions,
            },
        )
        spec_path = f"{REMOTE_SRC}/spec.json"
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
            json.dump(spec, fh)
            tmp_name = fh.name
        try:
            await environment.upload_file(tmp_name, spec_path)
        finally:
            os.unlink(tmp_name)

        env: dict[str, str] = {
            **self._extra_env,
            "PYTHONPATH": REMOTE_SRC,
        }
        for key, val in (getattr(self, "_resolved_env_vars", {}) or {}).items():
            if isinstance(val, str):
                env[key] = val
        for key in _AUTH_ENV_KEYS:
            if key not in env and os.environ.get(key):
                env[key] = os.environ[key]

        command = (
            'export PATH="$HOME/.local/bin:$PATH"; '
            "mkdir -p /logs/agent /logs/artifacts; "
            f"python3 {REMOTE_SRC}/bootstrap.py {spec_path} > /logs/agent/selforg-run.log 2>&1; "
            "code=$?; tail -n 30 /logs/agent/selforg-run.log; exit $code"
        )
        await self.exec_as_agent(environment, command=command, env=env,
                                 timeout_sec=int(self.max_seconds + 240))

    def populate_context_post_run(self, context: AgentContext) -> None:
        path = self.logs_dir / "selforg_result.json"
        if not path.is_file():
            context.metadata = {**(context.metadata or {}), "selforg_result_missing": True}
            return
        summary = json.loads(path.read_text(encoding="utf-8"))
        usage = summary.get("usage") or {}
        context.n_input_tokens = int(usage.get("input_tokens") or 0)
        context.n_output_tokens = int(usage.get("output_tokens") or 0)
        if summary.get("cost_usd") is not None:
            context.cost_usd = float(summary["cost_usd"])
        context.metadata = {
            **(context.metadata or {}),
            "selforg_reason": summary.get("reason"),
            "selforg_status": summary.get("status"),
            "selforg_agents_started": summary.get("agents_started"),
            "selforg_organization": summary.get("organization", self.org),
            "selforg_subharness": summary.get("subharness", self.subharness),
            "selforg_published_submitted": summary.get("published_submitted"),
        }
