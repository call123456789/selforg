"""Validate MATH prediction structure using public problems only."""
from __future__ import annotations

import json
from pathlib import Path
import sys


def cases_from_input(root):
    root = Path(root).resolve()
    manifest_path = root / 'manifest.json'
    if manifest_path.is_symlink():
        raise ValueError('Unsafe manifest path')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    cases = {}
    for entry in manifest['cases']:
        task_id, relative = entry['task_id'], entry['path']
        if task_id in cases:
            raise ValueError(f'Duplicate task ID: {task_id}')
        if 'source' in Path(relative).parts:
            raise ValueError(f'Unsafe case path: {relative}')
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError(f'Unsafe case path: {relative}')
        if not path.is_file():
            raise ValueError(f'Missing case file: {relative}')
        row = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(row, dict) or set(row) != {'task_id', 'problem'}:
            raise ValueError(f'{task_id}: public case must contain only task_id and problem')
        if row['task_id'] != task_id:
            raise ValueError(f'{task_id}: case task_id does not match manifest')
        if not isinstance(row.get('problem'), str) or not row['problem'].strip():
            raise ValueError(f'{task_id}: missing problem')
        cases[task_id] = {'task_id': task_id, 'problem': row['problem']}
    if not cases:
        raise ValueError('No public MATH cases found')
    return cases


def check(content, cases, complete=False):
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError) as exc:
        example = json.dumps({"answer": {next(iter(cases)): "<final answer as a string>"}})
        raise ValueError("Submission content must be a JSON prediction document, for example " + example
                         + "; bare text or LaTeX must be wrapped in this answer map. Use content or content_path for that JSON.") from exc
    if not isinstance(data, dict) or set(data) != {'answer'} or not isinstance(data['answer'], dict) or not data['answer']:
        raise ValueError('Use exactly {"answer": {task_id: "nonempty string"}}')
    answers = data['answer']
    if not set(answers) <= cases.keys():
        raise ValueError('Unknown task IDs')
    for task_id, answer in answers.items():
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError(f'{task_id}: answer must be a nonempty string')
        bad = next((char for char in answer if ord(char) < 32 and char not in '\n\r\t'), None)
        if bad is not None:
            raise ValueError(
                f'{task_id}: answer contains a control character (U+{ord(bad):04X}). This usually means a '
                'JSON escape consumed a LaTeX backslash; double the backslash (for example \\\\boxed{2}) '
                'or use plain mathematical text.')
    if complete and set(answers) != cases.keys():
        missing = sorted(cases.keys() - answers.keys())
        raise ValueError(f'Final artifact must cover all {len(cases)} IDs; missing: {missing}')
    return {'ok': True, 'summary': f'{len(answers)} predictions; structure and task ID coverage checked. Answer correctness is not checked.'}


def main():
    try:
        payload = json.load(sys.stdin)
        result = check(payload['content'], cases_from_input(payload['input_dir']), payload['task']['kind'] == 'goal')
    except (ValueError, KeyError, TypeError, OSError) as exc:
        result = {'ok': False, 'error': str(exc)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
