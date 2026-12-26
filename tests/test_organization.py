from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from selforg.store import Conflict, Store


class OrganizationStoreTests(unittest.TestCase):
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

    def test_invalid_mode_capacity_or_multiple_initial_coordinators_fail_early(self):
        for mode in ('centralized', 'decentralized'):
            with self.assertRaisesRegex(Conflict, 'max_agents >= 2'):
                Store(Path(self.tmp.name) / mode).initialize('g', 'a', max_agents=1, organization=mode)
        store = self.store('centralized')
        with self.assertRaisesRegex(Conflict, 'exactly one initial agent'):
            store.seed_agents([{'id': name, 'backend_profile': 'default'} for name in ('a', 'b')])


if __name__ == '__main__':
    unittest.main()
