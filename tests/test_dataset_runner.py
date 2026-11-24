import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataset.math.validate import check, cases_from_input
from dataset.hotpotqa.validate import check as hotpot_check, cases_from_input as hotpot_cases
from dataset.runner import run_individual
from selforg.cli import DEFAULT_CONFIG
from selforg.store import Store


class DatasetRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.config = base / 'config.toml'
        self.config.write_text(DEFAULT_CONFIG.replace('protect_hidden_answers = false', 'protect_hidden_answers = true'))
        self.run = base / 'suite'
        self.calls = []

    def prepare(self, dataset, target, limit):
        public = Path(target) / dataset
        public.mkdir(parents=True)
        cases = [{'task_id': f'q{i}', 'problem': f'question {i}'} for i in range(2)][:limit]
        for i, row in enumerate(cases):
            (public / f'{i}.json').write_text(json.dumps(row))
        (public / 'manifest.json').write_text(json.dumps({'cases': [
            {'task_id': x['task_id'], 'path': f'{i}.json'} for i, x in enumerate(cases)]}))
        (public / 'AGENT.md').write_text('Solve the problem.')

    def team(self, args, paused=False):
        run = Path(args.run_dir)
        cases = cases_from_input(run / 'input')
        self.calls.append(run)
        if paused and len(self.calls) == 1:
            Store(run).set_status('paused')
            return {'status': 'paused'}
        task_id = next(iter(cases))
        store = Store(run)
        store.register('agent-1')
        store.submit_goal('agent-1', json.dumps({'answer': {task_id: '42'}}), 'done', ['public question'])
        store.export()
        return {'status': 'completed'}

    def invoke(self, extra=(), paused=False):
        args = ['--run-dir', str(self.run), '--limit', '2', '--config', str(self.config), *extra]
        with patch('dataset.runner.prepare', side_effect=self.prepare), patch('dataset.runner.run_team', side_effect=lambda x: self.team(x, paused)):
            return run_individual('math', 'solve', 'accept', check, lambda p, **kw: {'count': len(kw['task_ids'])}, args, cases_from_input=cases_from_input)

    def test_prepare_only_and_single_question_inputs(self):
        self.assertEqual(self.invoke(['--prepare-only']), 0)
        self.assertEqual(self.calls, [])
        for i in range(2):
            cases = cases_from_input(self.run / 'cases' / f'{i:05d}' / 'input')
            self.assertEqual(len(cases), 1)
            self.assertEqual(list(cases), [f'q{i}'])

    def test_aggregate_and_completed_resume_skip_model(self):
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(len(self.calls), 2)
        aggregate = json.loads((self.run / 'predictions.json').read_text())
        self.assertEqual(set(aggregate['answer']), {'q0', 'q1'})
        self.calls.clear()
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(self.calls, [])

    def test_paused_case_stops_suite(self):
        self.assertEqual(self.invoke(paused=True), 2)
        self.assertEqual(len(self.calls), 1)

    def test_continue_on_pause_attempts_other_cases_and_preserves_full_score_scope(self):
        self.assertEqual(self.invoke(['--continue-on-pause'], paused=True), 2)
        self.assertEqual(len(self.calls), 2)
        predictions = json.loads((self.run / 'predictions.json').read_text())
        self.assertEqual(set(predictions['answer']), {'q1'})
        status = json.loads((self.run / 'status.json').read_text())
        self.assertEqual(status['status'], 'partial')
        self.assertEqual(status['completed'], 1)
        self.assertEqual(status['paused_cases'], ['q0'])
        self.assertEqual(json.loads((self.run / 'metrics.json').read_text())['count'], 2)

    def test_mutated_public_input_rejected(self):
        self.assertEqual(self.invoke(['--prepare-only']), 0)
        case = self.run / 'input' / '0.json'
        case.write_text(json.dumps({'task_id': 'q0', 'problem': 'changed'}))
        with self.assertRaises(ValueError):
            self.invoke(['--prepare-only'])

    def test_hotpot_runs_each_question_and_aggregates_answer_and_sp(self):
        def prepare_hotpot(dataset, target, limit):
            public = Path(target) / dataset
            public.mkdir(parents=True)
            cases = {
                'q0': {'question': 'first?', 'context': [['T0', ['s0']]]},
                'q1': {'question': 'second?', 'context': [['T1', ['s0']]]},
            }
            for i, (task_id, case) in enumerate(cases.items()):
                (public / f'{i}.json').write_text(json.dumps({'task_id': task_id, **case}))
            (public / 'manifest.json').write_text(json.dumps({'cases': [
                {'task_id': task_id, 'path': f'{i}.json'} for i, task_id in enumerate(cases)]}))
            (public / 'AGENT.md').write_text('Answer using context.')

        seen = []
        def team(args):
            child = Path(args.run_dir)
            single = hotpot_cases(child / 'input')
            task_id, case = next(iter(single.items()))
            seen.append((task_id, case['question']))
            payload = {'answer': {task_id: f'ans-{task_id}'}, 'sp': {task_id: [[case['context'][0][0], 0]]}}
            store = Store(child)
            store.register('agent-1')
            store.submit_goal('agent-1', json.dumps(payload), 'done', ['public context'])
            store.export()
            return {'status': 'completed'}

        with patch('dataset.runner.prepare', side_effect=prepare_hotpot), patch('dataset.runner.run_team', side_effect=team):
            result = run_individual('hotpotqa', 'goal', 'accept', hotpot_check,
                lambda path, **kw: {'count': len(kw['task_ids'])},
                ['--run-dir', str(self.run), '--limit', '2', '--config', str(self.config)],
                cases_from_input=hotpot_cases, prediction_fields=('answer', 'sp'))
            initial_seen = list(seen)
            seen.clear()
            resumed = run_individual('hotpotqa', 'goal', 'accept', hotpot_check,
                lambda path, **kw: {'count': len(kw['task_ids'])},
                ['--run-dir', str(self.run), '--limit', '2', '--config', str(self.config)],
                cases_from_input=hotpot_cases, prediction_fields=('answer', 'sp'))
        self.assertEqual(result, 0)
        self.assertEqual(resumed, 0)
        self.assertEqual(initial_seen, [('q0', 'first?'), ('q1', 'second?')])
        aggregated = json.loads((self.run / 'predictions.json').read_text())
        self.assertEqual(aggregated['answer'], {'q0': 'ans-q0', 'q1': 'ans-q1'})
        self.assertEqual(aggregated['sp'], {'q0': [['T0', 0]], 'q1': [['T1', 0]]})
        self.assertEqual(seen, [])

if __name__ == '__main__':
    unittest.main()
