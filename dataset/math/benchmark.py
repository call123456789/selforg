#!/usr/bin/env python3
"""Run and score isolated per-problem MATH harness runs."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dataset.math.validate import check, cases_from_input
from dataset.math.evaluate import evaluate
from dataset.runner import main_for


if __name__ == '__main__':
    raise SystemExit(main_for('math', check, cases_from_input, evaluate,
        goal='Solve the single MATH problem in input/manifest.json. Follow the configured organization mode and submit the final mathematical answer.',
        acceptance='Return exactly an answer dictionary mapping the requested task_id to a nonempty final answer string. Never access hidden reference solutions.'))
