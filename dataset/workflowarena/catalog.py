"""Task catalog for the WorkflowArena host adapter (OPS / FIN / LAW subset)."""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = Path(__file__).resolve().parent

DOMAINS = ("OPS", "FIN", "LAW")
EXPECTED = {"OPS": 18, "FIN": 16, "LAW": 22}

# Scoring forms accepted by WorkflowArena's normalize_score.py. The host adapter
# does not re-implement them; it runs the released scripts (see grade.py).
FORMS = {
    "OPS-GOV", "OPS-XSYS", "OPS-COORD",
    "FIN-ANA", "FIN-ACCT",
    "LAW-TXN", "LAW-ADJ",
}


def data_dir() -> Path:
    """Where downloaded task packages live (gitignored, outside iCloud on macOS)."""
    override = os.environ.get("WORKFLOWARENA_DATA")
    return Path(override).expanduser().resolve() if override else PACKAGE / "tasks"


def task_dir(task_id: str, root: Path | None = None) -> Path:
    return (root or data_dir()) / task_id


def load_case(task_id: str, root: Path | None = None) -> dict:
    path = task_dir(task_id, root) / "case.json"
    if not path.is_file():
        raise ValueError(f"{task_id}: missing case.json; run dataset.workflowarena.download first")
    return json.loads(path.read_text(encoding="utf-8"))


def catalog(root: Path | None = None) -> dict[str, dict]:
    """Read every downloaded case.json, keyed by task id, validated against the domain counts."""
    base = root or data_dir()
    if not base.is_dir():
        raise ValueError(f"No WorkflowArena task data at {base}; run dataset.workflowarena.download")
    found: dict[str, dict] = {}
    for child in sorted(base.iterdir()):
        if not (child / "case.json").is_file():
            continue
        case = json.loads((child / "case.json").read_text(encoding="utf-8"))
        task_id = case["task_id"]
        if case["domain"] not in DOMAINS:
            continue
        if case["form"] not in FORMS:
            raise ValueError(f"{task_id}: unsupported scoring form {case['form']!r}")
        if task_id in found:
            raise ValueError(f"duplicate task {task_id}")
        found[task_id] = case
    if not found:
        raise ValueError(f"No WorkflowArena cases under {base}; run dataset.workflowarena.download")
    return found
