#!/usr/bin/env python3
"""Score final MATH answers with the original author's normalization matcher.

Reference solutions stay in source/. No symbolic parser, eval(), or model-based
judge is used. Missing/invalid predictions are incorrect, never dropped.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dataset.math.vendor.math_equivalence import is_equiv

DEFAULT_GOLD = Path(__file__).with_name('source') / 'test.jsonl.gz'
SCORER = 'hendrycks/math@985bdc1696e88e8643f081a0ff4719da39f2ae2a:is_equiv'


def boxed_answer(text):
    matches = list(re.finditer(r'\\(?:boxed|fbox)\s*\{', text))
    if not matches:
        return None
    start = matches[-1].end()
    depth = 1
    for index in range(start, len(text)):
        slashes, cursor = 0, index - 1
        while cursor >= 0 and text[cursor] == '\\':
            slashes += 1
            cursor -= 1
        if slashes % 2:
            continue
        if text[index] == '{':
            depth += 1
        elif text[index] == '}':
            depth -= 1
            if depth == 0:
                return text[start:index].strip() or None
    return None


def final_answer(value):
    if not isinstance(value, str) or not value.strip():
        return None
    if re.search(r'\\(?:boxed|fbox)\b', value):
        return boxed_answer(value)
    value = value.strip()
    for left, right in [('$$', '$$'), ('$', '$'), (r'\(', r'\)'), (r'\[', r'\]')]:
        if value.startswith(left) and value.endswith(right):
            value = value[len(left):-len(right)].strip()
            break
    return value or None


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate prediction key: {key}')
        result[key] = value
    return result


def load_gold(path):
    opener = gzip.open if str(path).endswith('.gz') else open
    rows = {}
    with opener(path, 'rt', encoding='utf-8') as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            task_id = row['task_id']
            if task_id in rows:
                raise ValueError(f'Duplicate gold ID: {task_id}')
            if boxed_answer(row['solution']) is None:
                raise ValueError(f'{task_id}: reference has no extractable final box')
            rows[task_id] = row
    if not rows:
        raise ValueError('Empty gold data')
    return rows


def evaluate(predictions_path, *, task_ids=None, gold_path=None):
    gold = load_gold(gold_path or DEFAULT_GOLD)
    ids = list(gold) if task_ids is None else list(task_ids)
    if not ids or len(set(ids)) != len(ids) or not set(ids) <= gold.keys():
        raise ValueError('Evaluation IDs must be a nonempty, unique selection of known test IDs')
    data = json.loads(Path(predictions_path).read_text(encoding='utf-8'), object_pairs_hook=_unique_object)
    if not isinstance(data, dict) or set(data) != {'answer'} or not isinstance(data['answer'], dict):
        raise ValueError('Predictions must have exactly one answer map')
    answers = data['answer']
    if not set(answers) <= set(ids):
        raise ValueError('Predictions contain IDs outside the selected evaluation scope')
    correct = missing = invalid = 0
    subject, level = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0])
    for task_id in ids:
        row = gold[task_id]
        prediction = final_answer(answers.get(task_id))
        if task_id not in answers:
            missing += 1
        elif prediction is None:
            invalid += 1
        match = prediction is not None and is_equiv(prediction, boxed_answer(row['solution']))
        correct += int(match)
        for group, label in [(subject, row['type']), (level, row['level'])]:
            group[label][0] += 1
            group[label][1] += int(match)
    def report(groups):
        return {key: {'count': n, 'correct': k, 'accuracy': k / n} for key, (n, k) in sorted(groups.items())}
    return {'count': len(ids), 'correct': correct, 'accuracy': correct / len(ids),
            'missing_answers': missing, 'invalid_answers': invalid, 'scorer': SCORER,
            'by_subject': report(subject), 'by_level': report(level)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('predictions', type=Path)
    parser.add_argument('--input-dir', type=Path, help='Public suite input directory defines the score denominator; default is the full 5000-case test split')
    parser.add_argument('--gold', type=Path, default=DEFAULT_GOLD)
    args = parser.parse_args(argv)
    ids = None
    if args.input_dir:
        from dataset.math.validate import cases_from_input
        ids = list(cases_from_input(args.input_dir))
    try:
        print(json.dumps(evaluate(args.predictions, task_ids=ids, gold_path=args.gold), indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f'MATH evaluate: {exc}\n')


if __name__ == '__main__':
    main()
