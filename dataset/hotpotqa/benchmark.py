#!/usr/bin/env python3
"""Run real self-organizing peers, then score the completed final artifact.

Only prepare.py's public field projection is placed in the run input. No tasks,
roles, child agents or predictions are pre-created by this benchmark driver.
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dataset.hotpotqa.evaluate import DEFAULT_GOLD, evaluate
from dataset.hotpotqa.validate import check, cases_from_input
from dataset.runner import main_for


def score(predictions_path, *, task_ids):
    return evaluate(DEFAULT_GOLD, predictions_path, task_ids=task_ids)


GOAL = (
    'Answer the single HotpotQA question in input/manifest.json using only its supplied contexts. '
    'Follow the configured organization mode. Submit actual predictions. '
    'The final goal artifact must contain answer and sp maps for the requested task_id. '
    'Use concise answers (yes/no, names, numbers as strings); cite sentence indices within each named title. '
    'Never access hidden gold labels.'
)
ACCEPTANCE = (
    'Return exactly answer and sp dictionaries, each covering the requested task_id. '
    'Answer values are strings; sp values are arrays of [exact context title, zero-based sentence index within that title]. '
    'Never access hidden gold labels.'
)


def main():
    return main_for('hotpotqa', check, cases_from_input, score,
                    prediction_fields=('answer', 'sp'), goal=GOAL, acceptance=ACCEPTANCE)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print('Paused; resume using the same --run-dir.', file=sys.stderr)
        raise SystemExit(130)
