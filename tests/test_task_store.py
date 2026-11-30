import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from scripts import task_store as module
from scripts.architect_config import capture_config
from scripts.judge_store import JudgeStore


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'task_store.py'


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'tasks'
        self.store = module.Store(self.root)

    def create(self, title='Fix customer search'):
        return self.store.create(title, 'Original request\n', 'Complete prompt v1\n')

    def test_creation_retrieval_and_timestamps(self):
        record = self.create()
        self.assertRegex(record['id'], r'^TASK-[0-9a-f]{32}$')
        task = self.store.show(record['id'])
        self.assertEqual(task['request'], 'Original request\n')
        self.assertEqual(task['prompt'], f"Complete prompt v1\n\nTask ID: {record['id']}\nTask revision: v1\n")
        self.assertEqual(task['metadata']['status'], 'ready')
        self.assertIsNone(task['metadata']['rating'])
        self.assertIsNone(task['metadata']['target_repository'])
        self.assertRegex(record['created_at'], r'^\d{4}-\d\d-\d\dT.*Z$')
        self.assertIn(record['id'], (self.root / 'index.md').read_text())
        self.assertEqual(self.store.check(), [])

    def test_revision_preserves_request_and_old_prompt(self):
        first = self.create()
        folder = self.root / first['id']
        originals = [(folder / p).read_bytes() for p in ['request.md', 'revisions/v1.md']]
        revised = self.store.revise(first['id'], 'Complete prompt v2\n', 'Cover retry behavior', 1)
        self.assertEqual(revised['latest_revision'], 2)
        self.assertEqual(revised['status'], 'ready')
        self.assertEqual(originals, [(folder / p).read_bytes() for p in ['request.md', 'revisions/v1.md']])
        self.assertEqual(self.store.show(first['id'], 1)['prompt'].encode(), originals[1])
        self.assertEqual(revised['revisions'][1]['based_on_revision'], 1)
        self.assertTrue(revised['revisions'][1]['created_at'])
        self.assertEqual(self.store.check(), [])

    def test_feedback_append_only_and_rating_not_inferred(self):
        task = self.create()['id']
        self.store.feedback(task, {'rating': 5, 'executed_revision': 1, 'outcome': 'succeeded', 'successful_aspects': ['Worked first time'], 'additional_iterations': 0})
        path = self.root / task / 'feedback.md'
        original = path.read_bytes()
        self.store.feedback(task, {'comments': 'Also liked the acceptance criteria'})
        self.assertTrue(path.read_bytes().startswith(original))
        record = self.store.show(task)
        self.assertEqual(record['metadata']['rating'], 5)
        self.assertEqual(record['metadata']['status'], 'feedback_received')
        self.assertIsNone(record['feedback'][1]['rating'])
        self.assertIsNone(record['feedback'][1]['executed_revision'])
        self.assertEqual(record['feedback'][1]['root_causes'], [])
        self.assertEqual(len(record['feedback']), 2)
        self.assertEqual(self.store.check(), [])

    def test_copied_marker_retry_and_revision_provenance(self):
        origin = '12345678-0000-4000-8000-000000000001'
        with patch.dict('os.environ', CODEX_THREAD_ID=origin):
            record = self.store.create('Retry', 'request', 'Verify retries.', model='fixture')
        task = record['id']
        revision = record['revisions'][0]
        self.assertEqual(record['origin_thread_id'], origin)
        self.assertEqual(revision['origin_thread_id'], origin)
        self.assertEqual(revision['architect_config']['model'], 'fixture')
        self.assertIsNone(revision['architect_config']['reasoning_effort'])
        self.assertRegex(revision['architect_config']['prompt_template_version'], r'^[a-f0-9]{64}$')
        first = self.store.show(task)['prompt']
        amended = first.replace('Verify retries.', 'Also verify interrupted delivery.')
        self.store.revise(task, amended, 'Add interrupted delivery', 1)
        second = self.store.show(task)['prompt']
        self.assertEqual(second, amended.replace('revision: v1', 'revision: v2'))
        self.assertEqual(self.store.revise(task, second, 'retry', 1)['latest_revision'], 2)
        with self.assertRaises(module.StoreError):
            self.store.revise(task, first.replace(task, 'TASK-0001'), 'wrong identity', 1)
        with self.assertRaises(module.StoreError):
            self.store.create('Retry', 'request', first)
        self.assertEqual(self.store.show(task, 1)['prompt'], first)

    def test_revising_a_legacy_prompt_keeps_the_original_bytes(self):
        task = self.create()['id']
        folder = self.root / task
        path = folder / 'metadata.yaml'
        legacy = json.loads(path.read_text())
        revision = legacy['revisions'][0]
        del legacy['origin_thread_id'], revision['origin_thread_id'], revision['architect_config']
        revision['sha256'] = module.digest('Legacy prompt.')
        path.write_text(module.encoded(legacy))
        (folder / 'revisions/v1.md').write_text('Legacy prompt.')
        self.assertEqual(self.store.revise(task, 'Legacy prompt.', 'same', 1), legacy)
        self.store.revise(task, 'Revised prompt.', 'a change', 1)
        old = self.store.show(task, 1)
        self.assertEqual(old['prompt'], 'Legacy prompt.')
        self.assertEqual(old['handoff_prompt'], f'Legacy prompt.\n\nTask ID: {task}\nTask revision: v1\n')
        self.assertTrue(self.store.show(task)['prompt'].endswith(f'Task ID: {task}\nTask revision: v2\n'))

    def test_negative_feedback_and_filters(self):
        task = self.create('Concurrent document updates')['id']
        self.store.feedback(task, {'rating': 2, 'executed_revision': 1, 'outcome': 'partial', 'problems': ['Incorrect transactions'], 'additional_iterations': 3, 'root_causes': [{'category': 'unknown', 'evidence': 'No implementation supplied', 'certainty': 'unknown'}]})
        other = self.create('PostgreSQL migration')['id']
        self.assertEqual([r['id'] for r in self.store.list(below=4)], [task])
        self.assertEqual([r['id'] for r in self.store.list(multiple_iterations=True)], [task])
        self.assertEqual([r['id'] for r in self.store.list(without_feedback=True)], [other])
        self.assertEqual([r['id'] for r in self.store.list(search='document')], [task])

    def test_unknown_rating_and_revision_stay_unknown(self):
        task = self.create()['id']
        self.store.feedback(task, {'outcome': 'succeeded', 'comments': 'Worked well'})
        shown = self.store.show(task)
        self.assertIsNone(shown['metadata']['rating'])
        self.assertIsNone(shown['feedback'][0]['executed_revision'])
        self.assertEqual(self.store.list(below=4), [])

    def test_latest_prompt_without_feedback_is_distinct_from_task_without_feedback(self):
        task = self.create()['id']
        self.store.feedback(task, {'executed_revision': 1, 'comments': 'Reviewed v1'})
        self.store.revise(task, 'v2', 'Clarify behavior', 1)
        self.assertEqual(self.store.list(without_feedback=True), [])
        self.assertEqual([r['id'] for r in self.store.list(latest_without_feedback=True)], [task])
        self.store.feedback(task, {'comments': 'Unknown executed revision'})
        self.assertEqual([r['id'] for r in self.store.list(latest_without_feedback=True)], [task])
        self.store.feedback(task, {'executed_revision': 2})
        self.assertEqual(self.store.list(latest_without_feedback=True), [])

    def test_one_additional_iteration_is_multiple_total_attempts(self):
        task = self.create()['id']
        self.store.feedback(task, {'additional_iterations': 1})
        self.assertEqual([r['id'] for r in self.store.list(multiple_iterations=True)], [task])

    def test_planned_workflow_belongs_to_the_selected_revision(self):
        record = self.store.create('Fix label', 'request', 'v1', workflow='direct',
                                   workflow_rationale='One visible label')
        task = record['id']
        record = self.store.revise(task, 'v2', 'Scope now includes old clients', 1,
                                   workflow='spec_driven', workflow_rationale='Mixed-version contract')
        self.assertEqual([r['workflow'] for r in record['revisions']], ['direct', 'spec_driven'])
        self.assertEqual(record['revisions'][0]['workflow_rationale'], 'One visible label')
        self.assertEqual(self.store.show(task, 1)['prompt'], f'v1\n\nTask ID: {task}\nTask revision: v1\n')
        with self.assertRaises(module.StoreError):
            self.store.revise(task, 'v3', 'summary', 2, workflow='other')
        self.assertEqual(self.store.show(task)['metadata']['latest_revision'], 2)

    def test_independent_ratings_and_partial_provenance_preserve_legacy_history(self):
        task = self.create()['id']
        self.store.feedback(task, {'rating': 4, 'rating_scope': 'overall', 'executed_revision': 1})
        history = self.root / task / 'feedback.md'
        original = history.read_bytes()
        execution = {'execution_seconds': 0, 'user_accepted': False, 'plugins_used': [],
                     'specification_id': 'not_applicable', 'token_usage': None}
        self.store.feedback(task, {'prompt_rating': 5, 'implementation_rating': 2,
                                   'executed_revision': 1, 'execution': execution})
        shown = self.store.show(task)
        first, second = shown['feedback']
        self.assertEqual(first['rating_scope'], 'overall')
        self.assertNotIn('prompt_rating', first)
        self.assertTrue(history.read_bytes().startswith(original))
        self.assertEqual(second['execution'], execution)
        self.assertEqual((second['prompt_rating'], second['implementation_rating']), (5, 2))
        self.assertEqual(shown['metadata']['rating'], 4)
        self.assertIn('implementation 2/5', (self.root / 'index.md').read_text())
        self.assertEqual(self.store.list(below=4), [])
        self.assertEqual([r['id'] for r in self.store.list(below=4, rating_scope='implementation')], [task])
        self.assertEqual(self.store.check(), [])

    def test_provenance_only_and_invalid_extensions(self):
        task = self.create()['id']
        self.store.feedback(task, {'execution': {'token_usage': 0}})
        for payload in [{'execution': {}}, {'execution': {'model': None}}, {'prompt_rating': False},
                        {'implementation_rating': 6}, {'execution': {'token_usage': False}},
                        {'execution': {'plugins_used': 'none'}}, {'execution': {'typo': 'value'}},
                        {'rating': 2, 'rating_scope': 'prompt', 'prompt_rating': 5}]:
            with self.subTest(payload=payload), self.assertRaises(module.StoreError):
                self.store.feedback(task, payload)
        self.assertEqual(len(self.store.show(task)['feedback']), 1)

    def test_old_feedback_is_not_a_rating_for_new_revision(self):
        task = self.create()['id']
        self.store.feedback(task, {'rating': 2, 'executed_revision': 1})
        self.store.revise(task, 'v2', 'Clarify acceptance criteria', 1, [1])
        shown = self.store.show(task)
        self.assertEqual(shown['metadata']['status'], 'ready')
        self.assertEqual(shown['metadata']['rating_feedback_id'], 1)
        self.assertEqual(shown['feedback'][0]['executed_revision'], 1)
        self.assertIn('v1', (self.root / 'index.md').read_text())

    def test_invalid_feedback_does_not_mutate_record(self):
        task = self.create()['id']
        before = {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        for payload in [{}, {'comments': '  ', 'rating': None}, {'rating_scope': 'prompt'},
                        {'rating': 0}, {'rating': 6}, {'rating': True}, {'executed_revision': 99},
                        {'additional_iterations': -1}, {'root_causes': [{'category': 'made_up'}]}]:
            with self.subTest(payload=payload), self.assertRaises(module.StoreError):
                self.store.feedback(task, payload)
        after = {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_retry_identical_revision_preserves_status_and_repairs_index(self):
        task = self.create()['id']
        self.store.revise(task, 'revised prompt', 'Clarify clearing search', 1)
        before = self.store.feedback(task, {'executed_revision': 2, 'rating': 5})
        (self.root / 'index.md').write_text('stale index')
        after = self.store.revise(task, 'revised prompt', 'Retry the same edit', 1)
        self.assertEqual(after, before)
        self.assertFalse((self.root / task / 'revisions/v3.md').exists())
        self.assertEqual(self.store.check(), [])

    def test_interrupted_judge_feedback_recovers_one_original_event(self):
        task = self.create()['id']
        run = JudgeStore(self.root).run(task, 1)['execution_id']
        payload = {'executed_revision': 1, 'execution_id': run, 'implementation_rating': 3}
        with self.store._lock():
            with patch.object(self.store, '_finish_feedback', side_effect=OSError('disk error')):
                with self.assertRaises(module.StoreError):
                    self.store._feedback_locked(task, payload, source_evaluation='EVAL-001')
            before = (self.root / task / 'feedback.md').read_bytes()
            self.store._feedback_locked(task, payload, source_evaluation='EVAL-001')
            with self.assertRaisesRegex(module.StoreError, 'Different feedback'):
                self.store._feedback_locked(task, dict(payload, implementation_rating=2), source_evaluation='EVAL-001')
        self.assertEqual(before, (self.root / task / 'feedback.md').read_bytes())
        self.assertEqual(len(self.store.show(task)['feedback']), 1)
        self.assertEqual(self.store.check(), [])

    def test_provenance_distinguishes_unavailable_git_and_edited_instructions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'AGENTS.md').write_text('rules')
            unknown = capture_config('prepare', root=root)
            self.assertIsNone(unknown['commit_sha'])
            self.assertIsNone(unknown['instructions_dirty'])
            def git(*args):
                subprocess.run(['git', '-C', directory, *args], capture_output=True, check=True)
            git('init')
            git('add', 'AGENTS.md')
            git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test',
                '-c', 'commit.gpgsign=false', 'commit', '-m', 'fixture')
            clean = capture_config('prepare', root=root)
            self.assertRegex(clean['commit_sha'], r'^[a-f0-9]{40,64}$')
            self.assertFalse(clean['instructions_dirty'])
            (root / 'AGENTS.md').write_text('updated rules')
            edited = capture_config('prepare', root=root)
            self.assertTrue(edited['instructions_dirty'])
            self.assertNotEqual(clean['configuration_sha256'], edited['configuration_sha256'])

    def test_detects_historical_tampering_and_orphan_revision(self):
        task = self.create()['id']
        path = self.root / task / 'revisions/v1.md'
        path.write_text('Changed behind the helper')
        self.assertTrue(self.store.check())
        with self.assertRaises(module.StoreError):
            self.store.revise(task, 'v2', 'Changed', 1)

    def test_check_reports_missing_index_field_without_changing_history(self):
        task = self.create()['id']
        path = self.root / task / 'metadata.yaml'
        data = json.loads(path.read_text())
        del data['updated_at']
        path.write_text(json.dumps(data))
        before = path.read_bytes()
        errors = self.store.check()
        self.assertTrue(any(task in e and 'updated_at' in e for e in errors))
        self.assertEqual(path.read_bytes(), before)

    def test_exclusive_revision_creation(self):
        task = self.create()['id']
        path = self.root / task / 'revisions/v2.md'
        path.write_text('Unrecorded revision')
        with self.assertRaises(module.StoreError):
            self.store.revise(task, 'replacement', 'Changed', 1)
        self.assertEqual(path.read_text(), 'Unrecorded revision')

    def test_index_failure_is_reported_and_repairable(self):
        with patch.object(self.store, '_index', side_effect=OSError('simulated disk error')):
            with self.assertRaisesRegex(module.StoreError, 'TASK-'):
                self.create()
        tasks = list(self.root.glob('TASK-*'))
        self.assertEqual(len(tasks), 1)
        self.assertTrue((tasks[0] / 'revisions/v1.md').is_file())
        self.store.reindex()
        self.assertEqual(self.store.check(), [])

    def test_id_collision_retries_without_overwriting(self):
        first = self.create()
        with patch.object(module.uuid, 'uuid4', side_effect=[type('U', (), {'hex': first['id'][5:]})(), type('U', (), {'hex': 'a' * 32})()]):
            second = self.create('Another task')
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(self.store.show(first['id'])['metadata']['title'], first['title'])

    def test_concurrent_creates_keep_all_ids_and_index_rows(self):
        request = Path(self.temp.name) / 'request.md'
        prompt = Path(self.temp.name) / 'prompt.md'
        request.write_text('request')
        prompt.write_text('prompt')
        command = [sys.executable, str(SCRIPT), '--root', str(self.root), 'create', '--title', 'Concurrent task', '--request', str(request), '--prompt', str(prompt)]
        processes = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(6)]
        results = [p.communicate(timeout=15) for p in processes]
        for p, (_, err) in zip(processes, results):
            self.assertEqual(p.returncode, 0, err)
        ids = [json.loads(out)['id'] for out, _ in results]
        self.assertEqual(len(set(ids)), 6)
        self.assertEqual(len(self.store.list()), 6)
        self.assertEqual(self.store.check(), [])

    def test_path_escape_is_rejected(self):
        with self.assertRaises(module.StoreError):
            self.store.show('../outside')

    def test_status_requires_explicit_supported_value(self):
        task = self.create()['id']
        self.assertEqual(self.store.set_status(task, 'in_progress')['status'], 'in_progress')
        self.assertEqual(self.store.set_status(task, 'implemented')['status'], 'implemented')
        with self.assertRaises(module.StoreError):
            self.store.set_status(task, 'successful')


if __name__ == '__main__':
    unittest.main()
