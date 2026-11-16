"""Run independent benchmark questions through the ordinary selforg harness."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace

from dataset.prepare import prepare
from selforg.cli import assert_answer_free_input, initialize, load_config, run_team
from selforg.store import Store


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def protected_config(path):
    config = load_config(path)
    if not config['protect_hidden_answers']:
        raise ValueError('Benchmark runs require protect_hidden_answers=true')
    return config


def prepare_suite(root, dataset, limit, config_path, goal, acceptance, cases_from_input):
    if root.exists() and any(root.iterdir()):
        raise ValueError('Choose an empty run directory or resume a suite with manifest.json')
    if root.is_relative_to(Path(__file__).resolve().parent):
        raise ValueError('Keep benchmark runs outside dataset/')
    if protected_config(config_path).get('validation'):
        raise ValueError('The benchmark supplies its public-input validator; omit validation from the template')
    checker = Path(__file__).resolve().parent / dataset / 'validate.py'
    config_text = Path(config_path).read_text(encoding='utf-8')
    # Decomposed work may be reasoning, evidence or a partial calculation. Only
    # the operator's final deliverable must match the benchmark prediction schema.
    config_text += '\n[validation]\nkinds = ["goal"]\nargv = ' + json.dumps([sys.executable, str(checker)]) + '\n'
    root.parent.mkdir(parents=True, exist_ok=True)
    # Publish setup atomically: an interrupted setup cannot masquerade as a suite.
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.benchmark-') as td:
        staging = Path(td)
        prepare(dataset, staging / 'public', limit)
        public = staging / 'public' / dataset
        cases = cases_from_input(public)
        if len(cases) != limit:
            raise ValueError('Requested limit exceeds the available dataset scope')
        built = staging / 'suite'
        built.mkdir()
        shutil.copytree(public, built / 'input')
        config_file = staging / 'config.toml'
        config_file.write_text(config_text, encoding='utf-8')
        entries = []
        guide = (public / 'AGENT.md').read_text(encoding='utf-8')
        for index, (task_id, case) in enumerate(cases.items()):
            single = staging / 'single'
            single.mkdir(exist_ok=True)
            write_json(single / 'case.json', case)
            write_json(single / 'manifest.json', {'dataset': dataset, 'count': 1,
                'cases': [{'task_id': task_id, 'path': 'case.json'}]})
            (single / 'AGENT.md').write_text(guide, encoding='utf-8')
            relative = f'cases/{index:05d}'
            initialize(SimpleNamespace(run_dir=str(built / relative), config=str(config_file),
                input=str(single), goal_file=None,
                goal=goal + f' The only requested task_id is {task_id}.', acceptance=acceptance))
            fingerprint = hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
            entries.append({'task_id': task_id, 'run': relative, 'problem_sha256': fingerprint})
        write_json(built / 'manifest.json', {'dataset': dataset, 'count': limit, 'mode': 'individual', 'cases': entries})
        if root.exists():
            root.rmdir()
        built.rename(root)


def run_individual(dataset, goal, acceptance, check, score, argv=None, *, cases_from_input, prediction_fields=('answer',)):
    parser = argparse.ArgumentParser(description='Each question runs in an independent self-organizing harness.')
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=10)
    parser.add_argument('--config', type=Path, default=Path(__file__).parent / dataset / 'benchmark.toml')
    parser.add_argument('--prepare-only', action='store_true', help='Initialize question directories without model calls')
    parser.add_argument('--continue-on-pause', action='store_true', help='Attempt remaining questions and score missing answers as wrong')
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error('--limit must be positive')
    root = args.run_dir.resolve()
    if not (root / 'manifest.json').is_file():
        prepare_suite(root, dataset, args.limit, args.config, goal, acceptance, cases_from_input)
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    cases = cases_from_input(root / 'input')
    if (manifest.get('dataset') != dataset or manifest.get('mode') != 'individual'
            or manifest.get('count') != args.limit or len(cases) != args.limit
            or [e['task_id'] for e in manifest['cases']] != list(cases)):
        raise ValueError('Existing suite scope differs; resume with its original dataset and limit')
    assert_answer_free_input(root / 'input')
    children = []
    for index, entry in enumerate(manifest['cases']):
        if entry['run'] != f'cases/{index:05d}':
            raise ValueError('Invalid child run path')
        child = root / entry['run']
        if child.is_symlink() or not child.resolve().is_relative_to(root):
            raise ValueError('Child run leaves suite')
        protected_config(child / 'config.toml')
        assert_answer_free_input(child / 'input')
        single = cases_from_input(child / 'input')
        task_id = entry['task_id']
        fingerprint = hashlib.sha256(json.dumps(cases[task_id], sort_keys=True).encode()).hexdigest()
        if single != {task_id: cases[task_id]} or fingerprint != entry['problem_sha256']:
            raise ValueError('Child input changed or contains another question')
        children.append((task_id, child, single))
    if args.prepare_only:
        print(json.dumps({'status': 'ready', 'questions': len(cases), 'run_dir': str(root), 'model_calls': 0}))
        return 0
    if not prediction_fields or any(not isinstance(field, str) or not field for field in prediction_fields):
        raise ValueError('prediction_fields must contain nonempty field names')
    predictions = {field: {} for field in prediction_fields}
    paused_cases = []
    for task_id, child, single in children:
        store = Store(child)
        result = {'status': 'completed'} if store.snapshot()['status'] == 'completed' else run_team(SimpleNamespace(run_dir=str(child), config=None))
        if result['status'] != 'completed':
            paused_cases.append(task_id)
            write_json(root / 'partial_predictions.json', predictions)
            completed = len(predictions[prediction_fields[0]])
            write_json(root / 'status.json', {'status': 'paused', 'completed': completed, 'count': len(cases), 'paused_case': task_id})
            print(json.dumps({'status': 'paused', 'case': task_id, 'completed': completed, 'count': len(cases)}))
            if not args.continue_on_pause:
                return 2
            continue
        content = (child / 'result.md').read_text(encoding='utf-8')
        check(content, single, complete=True)
        prediction = json.loads(content)
        for field in prediction_fields:
            if field not in prediction or not isinstance(prediction[field], dict):
                raise ValueError(f'Prediction must contain a {field} mapping')
            predictions[field].update(prediction[field])
        write_json(child / 'predictions.json', prediction)
        write_json(root / 'partial_predictions.json', predictions)
    predictions_path = root / 'predictions.json'
    write_json(predictions_path, predictions)
    metrics = score(predictions_path, task_ids=list(cases))
    write_json(root / 'metrics.json', metrics)
    status = {'status': 'partial' if paused_cases else 'completed',
              'completed': len(predictions[prediction_fields[0]]), 'count': len(cases), 'paused_cases': paused_cases}
    write_json(root / 'status.json', status)
    print(json.dumps({**status, 'metrics': metrics, 'run_dir': str(root)}, ensure_ascii=False))
    return 2 if paused_cases else 0


def main_for(dataset, check, cases_from_input, evaluate, argv=None, *, goal, acceptance, prediction_fields=('answer',)):
    try:
        return run_individual(dataset,
            goal, acceptance, check, evaluate, argv, cases_from_input=cases_from_input,
            prediction_fields=prediction_fields)
    except KeyboardInterrupt:
        print('Paused; resume with the same --run-dir and --limit.', file=sys.stderr)
        return 130
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'Benchmark: {exc}', file=sys.stderr)
        return 1
