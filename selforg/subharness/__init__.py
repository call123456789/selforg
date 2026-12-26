"""Pluggable sub-agent harness adapters for selforg's meta-harness."""
from __future__ import annotations

from .base import SubAgentEvent, SubAgentResult, SubAgentSpec, SubHarness
from .claude import ClaudeCodeSubHarness
from .codex import CodexSubHarness
from .kimi import KimiCodeSubHarness
from .pi import PiSubHarness

SUBHARNESS_CLASSES: dict[str, type[SubHarness]] = {
    "pi": PiSubHarness,
    "claude": ClaudeCodeSubHarness,
    "claude-code": ClaudeCodeSubHarness,
    "codex": CodexSubHarness,
    "kimi": KimiCodeSubHarness,
    "kimi-code": KimiCodeSubHarness,
}


def create_subharness(kind: str, **kwargs) -> SubHarness:
    key = (kind or "").strip().lower()
    if key not in SUBHARNESS_CLASSES:
        raise ValueError(f"unknown subharness kind {kind!r}; available: {sorted(set(SUBHARNESS_CLASSES))}")
    return SUBHARNESS_CLASSES[key](**kwargs)


__all__ = [
    "SubAgentSpec", "SubAgentEvent", "SubAgentResult", "SubHarness",
    "PiSubHarness", "ClaudeCodeSubHarness", "CodexSubHarness", "KimiCodeSubHarness",
    "SUBHARNESS_CLASSES", "create_subharness",
]
