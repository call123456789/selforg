#!/usr/bin/env python3
"""Check prediction structure against public context only; never load gold labels."""
from __future__ import annotations
import json
from pathlib import Path
import sys


def cases_from_input(root):
    cases = {}
    for path in sorted(Path(root).rglob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        rows = data if isinstance(data, list) else (data.get('cases', [data]) if isinstance(data, dict) else [])
        for row in rows:
            if isinstance(row, dict) and {'task_id', 'question', 'context'} <= row.keys():
                cases[row['task_id']] = row
    if not cases:
        raise ValueError('No public HotpotQA cases found')
    return cases


def _describe(value):
    if isinstance(value, dict):
        return f"map with keys {sorted(value)[:3]}"
    if isinstance(value, list):
        return f"array with {len(value)} items"
    return type(value).__name__


def check(content, cases, complete=False):
    expected = next(iter(cases))
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError(
            'Submission content must be a JSON prediction document, for example '
            + json.dumps({"answer": {expected: "yes"}, "sp": {expected: [["<exact context title>", 0]]}})
            + '. Do not submit a bare answer string or a bare sp array.') from exc
    if not isinstance(data, dict) or set(data) != {'answer', 'sp'}:
        received = sorted(data) if isinstance(data, dict) else type(data).__name__
        raise ValueError(
            f'Use exactly answer and sp maps keyed by the requested task_id {expected}; received {received!r}. '
            f'Expected {{"answer": {{"{expected}": "<answer string>"}}, "sp": {{"{expected}": '
            f'[["<exact context title>", 0]]}}}}.')
    answers, facts = data['answer'], data['sp']
    if not isinstance(answers, dict) or not isinstance(facts, dict) or not answers or set(answers) != set(facts):
        example = json.dumps({"answer": {expected: "<answer string>"},
                              "sp": {expected: [["<exact context title>", 0]]}})
        raise ValueError(
            f'answer and sp must be nonempty maps keyed by the requested task_id {expected}; '
            f'received answer={_describe(answers)}, sp={_describe(facts)}. Expected exactly {example}. '
            'Do not use a bare answer string or a bare sp array.')
    if not set(answers) <= cases.keys():
        raise ValueError(f'Unknown task IDs; expected exactly {expected} for this run.')
    if complete and set(answers) != cases.keys():
        raise ValueError(f'Final artifact must cover all {len(cases)} IDs; missing: {sorted(cases.keys() - answers.keys())}')
    for task_id, answer in answers.items():
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError(f'{task_id}: answer must be a nonempty string')
        pairs = facts[task_id]
        context = dict(cases[task_id]['context'])
        if not isinstance(pairs, list) or not pairs:
            raise ValueError(f'{task_id}: sp must be a nonempty array of [title, sentence_index] arrays')
        for pair in pairs:
            if (not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str)
                    or type(pair[1]) is not int or pair[0] not in context
                    or not 0 <= pair[1] < len(context[pair[0]])):
                raise ValueError(f'{task_id}: invalid citation {pair!r}; index sentences within the named title, not paragraphs')
    return {'ok': True, 'summary': f'{len(answers)} predictions; exact JSON shape, matching IDs and citation bounds checked against public input. Answer correctness remains for peer review/evaluation.'}


def main():
    try:
        payload = json.load(sys.stdin)
        result = check(payload['content'], cases_from_input(payload['input_dir']), payload['task']['kind'] == 'goal')
    except (ValueError, KeyError, TypeError, OSError) as exc:
        result = {'ok': False, 'error': str(exc)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
