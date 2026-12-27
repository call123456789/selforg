"""Pure-stdlib spec building for the Harbor Selforg agent bootstrap (no harbor import)."""
from __future__ import annotations

from typing import Any


def as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off", ""}:
            return False
    raise ValueError(f"invalid boolean value: {value!r}")


def as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        import json
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"expected dict or JSON object string, got {type(value).__name__}")


def build_bootstrap_spec(*, instruction: str, model_name: str | None, kwargs: dict[str, Any]) -> dict[str, Any]:
    organization = kwargs.get("organization", "hybrid")
    if organization not in {"hybrid", "single", "centralized", "decentralized"}:
        raise ValueError(f"invalid organization {organization!r}")
    subharness = kwargs.get("subharness", "claude")
    return {
        "goal": instruction,
        "acceptance": kwargs.get("acceptance") or "Satisfy the task instruction and acceptance criteria.",
        "organization": organization,
        "subharness": subharness,
        "subharness_executable": kwargs.get("subharness_executable") or "",
        "model": kwargs.get("model") or model_name or "",
        "thinking": kwargs.get("thinking", "off"),
        "workspace_dir": kwargs.get("workspace_dir", "/app"),
        "logs_root": kwargs.get("logs_root") or "/logs",
        "max_seconds": float(kwargs.get("max_seconds", 1800)),
        "max_agents": int(kwargs.get("max_agents", 4)),
        "max_tokens": int(kwargs.get("max_tokens", 0) or 0),
        "max_decisions": int(kwargs.get("max_decisions", 10000)),
        "subharness_retries": int(kwargs.get("subharness_retries", 1)),
        "subharness_retry_delay": float(kwargs.get("subharness_retry_delay", 2.0)),
        "subharness_options": as_dict(kwargs.get("subharness_options")),
        "backend_options": as_dict(kwargs.get("backend_options")),
        "extra_instructions": kwargs.get("extra_instructions") or "",
    }


def pi_deepseek_models_json(model_id: str = "deepseek-flash") -> dict:
    return {
        "providers": {
            "deepseek": {
                "baseUrl": "https://api.deepseek.com/v1",
                "api": "openai-completions",
                "apiKey": "DEEPSEEK_API_KEY",
                "models": [
                    {
                        "id": model_id,
                        "name": model_id,
                        "reasoning": True,
                        "input": ["text"],
                        "contextWindow": 1048576,
                        "maxTokens": 65536,
                        "thinkingLevelMap": {
                            "minimal": "low", "low": "low", "medium": "high",
                            "high": "high", "xhigh": "max",
                        },
                        "cost": {"input": 0.3, "output": 1.1, "cacheRead": 0.03, "cacheWrite": 0},
                    }
                ],
            }
        }
    }


def normalize_subharness_model(subharness: str, model: str) -> str:
    if subharness == "pi" and model in {"deepseek-flash", "deepseek"}:
        return f"deepseek/{model}" if model == "deepseek-flash" else "deepseek/deepseek-flash"
    return model
