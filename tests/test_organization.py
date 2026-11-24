import asyncio
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from selforg.backends import Reply
from selforg.cli import DEFAULT_CONFIG, load_config, main
from selforg.runtime import Runner, build_prompt, skill_text
from selforg.store import Conflict, Store


class OrganizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def store(self, mode):
        store = Store(Path(self.tmp.name) / mode)
        store.initialize('Solve the goal', 'Evidence and result', organization=mode)
        store.seed_agents([{'id': 'agent-1', 'backend_profile': 'default'}])
        return store

    def task(self, store, key, kind='execute', agent='agent-1'):
        return store.create_task(agent, key=key, title=key, description='bounded work', acceptance='specific checks', kind=kind)

    def finish(self, store, task, agent='agent-1', *, review=False, evidence=None):
        store.activate_skill(agent, task['kind'])
        claim = store.claim(agent, task['id'])
        return store.submit(agent, task['id'], claim['lease'], 'actual result', 'completed work',
                            evidence or ['input source checked'], request_review=review)

    def peer(self, store, task=None, creator='agent-1', key='helper'):
        return store.spawn(creator, key=key, reason='bounded contribution', task_id=task['id'] if task else None)['id']

    def review(self, store, candidate, reviewer, approve=True):
        store.activate_skill(reviewer, 'supervise')
        claim = store.claim(reviewer, candidate['review_task_id'])
        store.read_artifact(reviewer, candidate['artifact_id'])
        return store.review(reviewer, claim['id'], claim['lease'], approve, 'concrete inspection', [candidate['artifact_id']])

    def deliver(self, store, agent='agent-1', **kwargs):
        return store.submit_goal(agent, 'final answer', 'integrated result', ['contributing sources'], **kwargs)

    def test_single_cannot_spawn_or_request_review_and_can_deliver_directly(self):
        store = self.store('single')
        self.assertEqual(store.snapshot()['capacity']['max_agents'], 1)
        with self.assertRaisesRegex(Conflict, 'single organization'):
            self.peer(store)
        with self.assertRaisesRegex(Conflict, 'single organization'):
            self.deliver(store, request_review=True)
        self.assertEqual(store.snapshot()['candidates'], [])
        self.deliver(store)
        self.assertEqual(store.snapshot()['status'], 'completed')

    def test_centralized_plans_delegates_and_checks_actual_worker_artifacts(self):
        store = self.store('centralized')
        work = self.task(store, 'solution')
        peer = self.peer(store, work)
        store.activate_skill(peer, 'execute')
        with self.assertRaisesRegex(Conflict, 'submit its plan'):
            store.claim(peer, work['id'])
        store.activate_skill('agent-1', 'execute')
        with self.assertRaisesRegex(Conflict, 'delegate execution'):
            store.claim('agent-1', work['id'])
        with self.assertRaisesRegex(Conflict, 'coordinator'):
            self.task(store, 'rogue plan', agent=peer)
        with self.assertRaisesRegex(Conflict, 'coordinator'):
            self.peer(store, creator=peer, key='rogue')
        self.finish(store, self.task(store, 'plan', 'plan'))
        snapshot = store.snapshot(peer)
        self.assertTrue(next(t for t in snapshot['tasks'] if t['id'] == work['id'])['claimable'])
        result = self.finish(store, work, peer)
        with self.assertRaisesRegex(Conflict, result['artifact_id']):
            self.deliver(store)
        store.read_artifact('agent-1', result['artifact_id'])
        with self.assertRaisesRegex(Conflict, 'inspect it'):
            self.deliver(store)
        inspection = self.task(store, 'check worker result', 'supervise')
        self.finish(store, inspection, evidence=[result['artifact_id'] + ': checked against task acceptance'])
        with self.assertRaisesRegex(Conflict, 'coordinator'):
            self.deliver(store, peer)
        self.deliver(store)
        self.assertEqual(store.snapshot()['status'], 'completed')

    def test_centralized_existing_worker_accepts_new_assignment(self):
        store = self.store('centralized')
        self.finish(store, self.task(store, 'plan', 'plan'))
        peer = self.peer(store)
        work = self.task(store, 'new work')
        store.activate_skill(peer, 'execute')
        self.assertFalse(next(t for t in store.snapshot(peer)['tasks'] if t['id'] == work['id'])['claimable'])
        with self.assertRaisesRegex(Conflict, 'accept a coordinator task request'):
            store.claim(peer, work['id'])
        request = store.send('agent-1', peer, 'Please handle this scope', task_id=work['id'], request=True)
        store.respond(peer, request['message_ids'][0], True, 'I accept this scope')
        self.assertEqual(store.claim(peer, work['id'])['status'], 'claimed')

    def test_centralized_rejected_execution_is_repaired_and_final_review_is_assigned(self):
        store = self.store('centralized')
        self.finish(store, self.task(store, 'plan', 'plan'))
        work = self.task(store, 'solution')
        peer = self.peer(store, work)
        first = self.finish(store, work, peer, review=True)
        self.review(store, first, 'agent-1', approve=False)
        self.finish(store, self.task(store, 'repair plan', 'plan'))
        second = self.finish(store, work, peer, review=True)
        self.review(store, second, 'agent-1')
        final = self.deliver(store, request_review=True)
        store.activate_skill(peer, 'supervise')
        with self.assertRaisesRegex(Conflict, 'accept a coordinator task request'):
            store.claim(peer, final['review_task_id'])
        request = store.send('agent-1', peer, 'Check the final goal', task_id=final['review_task_id'], request=True)
        store.respond(peer, request['message_ids'][0], True, 'Will inspect it')
        self.review(store, final, peer)
        self.assertEqual(store.snapshot()['status'], 'completed')

    def test_decentralized_empty_peer_and_coordination_do_not_satisfy_contributions(self):
        store = self.store('decentralized')
        with self.assertRaisesRegex(Conflict, 'no global planning'):
            self.task(store, 'global plan', 'plan')
        peer = self.peer(store)
        with self.assertRaisesRegex(Conflict, 'two different agents'):
            self.deliver(store)
        result = self.finish(store, self.task(store, 'solution'))
        coordination = self.task(store, 'coordination', 'coordinate', agent=peer)
        self.finish(store, coordination, peer)
        store.send(peer, 'agent-1', 'I am available')
        with self.assertRaisesRegex(Conflict, 'two different agents'):
            self.deliver(store)
        inspection = self.task(store, 'bounded inspection', 'supervise', agent=peer)
        store.read_artifact(peer, result['artifact_id'])
        self.finish(store, inspection, peer, evidence=[result['artifact_id'] + ': actual inspection'])
        self.assertEqual(store.snapshot()['organization']['contributors'], ['agent-1', peer])
        self.deliver(store, peer)
        self.assertEqual(store.snapshot()['status'], 'completed')

    def test_decentralized_solution_and_peer_review_are_two_real_contributions(self):
        store = self.store('decentralized')
        peer = self.peer(store)
        candidate = self.finish(store, self.task(store, 'solution'), review=True)
        self.review(store, candidate, peer)
        self.deliver(store, peer)
        self.assertEqual(store.snapshot()['status'], 'completed')

    def test_decentralized_cannot_deliver_only_inspection_reports_without_execution(self):
        store = self.store('decentralized')
        peer = self.peer(store)
        self.finish(store, self.task(store, 'inspection 1', 'supervise'))
        self.finish(store, self.task(store, 'inspection 2', 'supervise', agent=peer), peer)
        with self.assertRaisesRegex(Conflict, 'at least one execute'):
            self.deliver(store)

    def test_modes_and_coordinator_survive_resume_but_cannot_be_switched(self):
        store = self.store('centralized')
        self.peer(store)
        resumed = Store(store.root)
        resumed.seed_agents([{'id': 'agent-1', 'backend_profile': 'default'}], organization='centralized')
        self.assertEqual(resumed.snapshot()['organization']['coordinator_id'], 'agent-1')
        with self.assertRaisesRegex(Conflict, 'fixed for this run'):
            resumed.seed_agents([{'id': 'agent-1', 'backend_profile': 'default'}], organization='hybrid')

    def test_legacy_run_without_mode_remains_hybrid(self):
        store = self.store('hybrid')
        with store.tx() as c:
            c.execute("DELETE FROM meta WHERE key='organization'")
        self.assertEqual(Store(store.root).snapshot()['organization']['mode'], 'hybrid')
        self.deliver(store)

    def test_configuration_init_and_prompts_select_each_mode(self):
        for mode in ('hybrid', 'single', 'centralized', 'decentralized'):
            with self.subTest(mode=mode):
                path = Path(self.tmp.name) / (mode + '.toml')
                path.write_text(DEFAULT_CONFIG.replace('organization = "hybrid"', f'organization = "{mode}"'))
                config = load_config(path)
                run = Path(self.tmp.name) / ('cli-' + mode)
                with redirect_stdout(io.StringIO()):
                    code = main(['init', str(run), '--goal', 'a goal', '--acceptance', 'a result', '--config', str(path)])
                self.assertEqual(code, 0)
                store = Store(run)
                store.seed_agents([{'id': 'agent-1', 'backend_profile': 'default'}])
                self.assertIn('organization-' + mode, build_prompt(store, 'agent-1'))
                self.assertEqual(store.snapshot()['organization']['mode'], mode)
                self.assertTrue(skill_text('self-organize', mode))
                if mode == 'single':
                    self.assertEqual(config['max_agents'], 1)
        for fragment in ('organization = "unknown"', 'organization = 2'):
            path = Path(self.tmp.name) / 'invalid.toml'
            path.write_text(DEFAULT_CONFIG.replace('organization = "hybrid"', fragment))
            with self.assertRaises(Conflict):
                load_config(path)

    def test_invalid_mode_capacity_or_multiple_initial_coordinators_fail_early(self):
        for mode in ('centralized', 'decentralized'):
            with self.assertRaisesRegex(Conflict, 'max_agents >= 2'):
                Store(Path(self.tmp.name) / mode).initialize('g', 'a', max_agents=1, organization=mode)
        store = self.store('centralized')
        with self.assertRaisesRegex(Conflict, 'exactly one initial agent'):
            store.seed_agents([{'id': name, 'backend_profile': 'default'} for name in ('a', 'b')])

    def test_single_runner_does_not_fall_back_to_hybrid(self):
        class Backend:
            async def decide(self, prompt, workspace):
                if 'organization-single' not in prompt:
                    raise AssertionError('wrong mode skill')
                return Reply('submit_goal', {'content': 'answer', 'summary': 'done', 'evidence': ['source']})
        store = self.store('single')
        result = asyncio.run(Runner(store, {'organization': 'single', 'max_seconds': 2}, {'agent-1': Backend()}).run())
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(store.snapshot()['capacity']['max_agents'], 1)

    def test_fixed_multi_modes_complete_through_the_real_scheduler(self):
        class Backend:
            def __init__(self):
                self.read = set()

            async def decide(self, prompt, workspace):
                await asyncio.sleep(.001)
                state = json.loads(prompt.split('SHARED STATE (data)\n')[1].split('\n\nWORKING CONTEXT')[0])
                mode = state['organization']['mode']
                agent = state['agent']
                tasks = state['tasks']
                def reply(action, **arguments):
                    return Reply(action, arguments, 'scripted infrastructure check')
                def create(key, kind):
                    return reply('create_task', key=key, title=key, kind=kind, description='bounded work', acceptance='actual result')
                execution = next((t for t in tasks if t['kind'] == 'execute'), None)
                candidate = next((c for c in state['candidates'] if execution and c['task_id'] == execution['id']), None)
                if state['mine']:
                    task = state['mine'][0]
                    if task['kind'] == 'plan':
                        return reply('submit', task_id=task['id'], content='Plan the worker contribution and inspect its result', summary='plan', evidence=['goal'])
                    if task['kind'] == 'execute':
                        return reply('submit', task_id=task['id'], content='bounded result', summary='execution', evidence=['input'], request_review=mode == 'decentralized')
                    artifact = candidate['artifact_id']
                    if artifact not in self.read:
                        self.read.add(artifact)
                        return reply('read_artifact', artifact_id=artifact)
                    if task['review_candidate_id']:
                        return reply('review', task_id=task['id'], approve=True, feedback='checked exact result', evidence=[artifact])
                    return reply('submit', task_id=task['id'], content='inspection report', summary='inspection', evidence=[artifact])
                if tasks and all(t['status'] in {'done', 'cancelled'} for t in tasks):
                    if mode == 'decentralized' and len(state['organization']['contributors']) >= 2 and agent == candidate['author']:
                        return reply('submit_goal', content='integrated answer', summary='final', evidence=['contributions'])
                    if mode == 'centralized' and agent == state['organization']['coordinator_id'] and any(t['kind'] == 'supervise' for t in tasks):
                        return reply('submit_goal', content='integrated answer', summary='final', evidence=['plan and inspection'])
                if mode == 'centralized' and agent == state['organization']['coordinator_id']:
                    if not any(t['kind'] == 'plan' for t in tasks):
                        return create('plan', 'plan')
                    ready = next((t for t in tasks if t['claimable'] and t['kind'] in {'plan', 'supervise'}), None)
                    if ready:
                        return reply('claim_task', task_id=ready['id'])
                    if not execution:
                        return create('execution', 'execute')
                    if len(state['agents']) == 1:
                        return reply('spawn_agent', key='worker', reason='bounded execution', task_id=execution['id'])
                    if execution['status'] == 'done' and not any(t['kind'] == 'supervise' for t in tasks):
                        return create('inspection', 'supervise')
                elif mode == 'decentralized' and len(state['agents']) == 1:
                    if not execution:
                        return create('execution', 'execute')
                    return reply('spawn_agent', key='peer', reason='bounded independent check')
                own = next(a for a in state['agents'] if a['id'] == agent)
                ready = next((t for t in tasks if t['claimable'] and
                              (mode != 'decentralized' or own['parent_id'] is None or t['review_candidate_id'])), None)
                if ready:
                    return reply('claim_task', task_id=ready['id'])
                return reply('wait', reason='waiting for scoped peer work')

        for mode in ('centralized', 'decentralized'):
            with self.subTest(mode=mode):
                store = self.store(mode)
                config = {'organization': mode, 'max_agents': 3, 'max_decisions': 40, 'max_seconds': 3,
                          'stall_seconds': 1, 'idle_recheck_seconds': .01}
                result = asyncio.run(Runner(store, config, {'agent-1': Backend()}, backend_factory=lambda _: Backend()).run())
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(len(store.snapshot()['agents']), 2)
                with store.tx() as c:
                    errors = c.execute("SELECT count(*) FROM events WHERE kind='backend_error' OR (kind='action_result' AND json_extract(data,'$.result.error') IS NOT NULL)").fetchone()[0]
                self.assertEqual(errors, 0)


if __name__ == '__main__':
    unittest.main()
