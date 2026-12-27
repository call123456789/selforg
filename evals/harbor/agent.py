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

from .spec import as_bool, as_dict, build_bootstrap_spec, normalize_subharness_model, pi_deepseek_models_json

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
        self.runtime_mount_dir = (kwargs.pop("runtime_mount_dir", "") or "").rstrip("/")
        self._pi_config_dir = ""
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

        if self.install_subharness and self.subharness in _CLI_INSTALL and not self.subharness_executable and not self.runtime_mount_dir:
            bin_name, _ = _CLI_INSTALL[self.subharness]
            node_bootstrap = (
                "set -eo pipefail; "
                "if ! command -v python3 >/dev/null 2>&1 || ! command -v curl >/dev/null 2>&1; then "
                "sed -i 's|archive.ubuntu.com|mirrors.pku.edu.cn|g; s|security.ubuntu.com|mirrors.pku.edu.cn|g; "
                "s|ports.ubuntu.com|mirrors.pku.edu.cn|g; s|deb.debian.org|mirrors.pku.edu.cn|g; s|security.debian.org|mirrors.pku.edu.cn|g' "
                "/etc/apt/sources.list /etc/apt/sources.list.d/*.sources 2>/dev/null || true; "
                "apt-get update -qq -o Acquire::http::Timeout=15 && "
                "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends python3 curl ca-certificates >/dev/null; fi; "
                "if ! command -v node >/dev/null 2>&1 || [ \"$(node -v 2>/dev/null | sed 's/v//; s/\\..*//')\" -lt 20 ] 2>/dev/null; then "
                "ARCH=$(uname -m); case $ARCH in x86_64) NA=x64;; aarch64) NA=arm64;; *) NA=$ARCH;; esac; "
                "curl -fsSL \"https://cdn.npmmirror.com/binaries/node/v22.14.0/node-v22.14.0-linux-${NA}.tar.gz\" "
                "| tar -xz -C /usr/local --strip-components=1; fi; "
                "hash -r; command -v npm >/dev/null && node --version && python3 --version"
            )
            await self.exec_as_root(environment, command=node_bootstrap, timeout_sec=300)
            if self.subharness in ("claude", "claude-code"):
                pkg = "@anthropic-ai/claude-code"
            elif self.subharness == "pi":
                pkg = "@mariozechner/pi-coding-agent@0.73.1"
            elif self.subharness == "codex":
                pkg = "@openai/codex"
            else:
                pkg = "@moonshot-ai/kimi-code"
            install_cmd = (
                "command -v " + bin_name + " >/dev/null 2>&1 || "
                f"npm install -g --registry=https://registry.npmmirror.com {pkg} && npm cache clean --force"
            )
            await self.exec_as_root(environment, command=install_cmd, timeout_sec=600)

        self._pi_config_dir = ""
        if self._is_deepseek_pi:
            model_str = str(self.custom_model or self.model_name or "deepseek/deepseek-flash")
            model_id = model_str.split("/", 1)[1] if "/" in model_str else model_str
            models_cfg = pi_deepseek_models_json(model_id)
            cfg_dir = f"{REMOTE_SRC}/pi-config"
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
                json.dump({"providers": {"deepseek": {**models_cfg["providers"]["deepseek"], "models": [{**models_cfg["providers"]["deepseek"]["models"][0], "id": model_id}]}}}, fh)
                tmp_cfg = fh.name
            try:
                await self.exec_as_root(environment, command=f"mkdir -p {cfg_dir}")
                await environment.upload_file(tmp_cfg, f"{cfg_dir}/models.json")
            finally:
                os.unlink(tmp_cfg)
            await self.exec_as_root(environment, command=f"chmod -R a+rwX {cfg_dir}")
            self._pi_config_dir = cfg_dir

    @property
    def _is_deepseek_pi(self) -> bool:
        return self.subharness == "pi" and (
            "deepseek" in str(self.custom_model or self.model_name or "").lower() or bool(os.environ.get("DEEPSEEK_API_KEY"))
        )

    async def run(self, instruction: str, environment, context: AgentContext) -> None:
        spec = build_bootstrap_spec(
            instruction=instruction,
            model_name=normalize_subharness_model(self.subharness, self.custom_model or self.model_name or ""),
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
        if self.runtime_mount_dir:
            env["PATH"] = f"{self.runtime_mount_dir}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        if self.subharness in ("claude", "claude-code"):
            env["IS_SANDBOX"] = "1"
        if self._pi_config_dir:
            env["PI_CODING_AGENT_DIR"] = self._pi_config_dir
            env["PI_SKIP_VERSION_CHECK"] = "1"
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
