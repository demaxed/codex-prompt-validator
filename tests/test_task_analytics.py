import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.judge_store import JudgeStore
from scripts.task_analytics import history
from scripts.task_store import StoreError


ROOT = Path(__file__).resolve().parents[1]
RUBRIC = ROOT / 'references/judge-rubric.md'


class TaskAnalyticsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = JudgeStore(Path(temp.name) / 'tasks')

    def task(self, label):
        return self.store.create(label, 'Synthetic request.', 'Synthetic prompt.', 'fixture-repo', 'fix',
                                 'direct', 'A single known change.')['id']

    def judge(self, task, run, *, events=(), coverage='complete', confirmed=(), finalize=True, rubric='v1'):
        self.store.evidence(task, run, {'items': [{
            'kind': 'user_report', 'source': 'synthetic transcript', 'locator': 'turn/1',
            'text': 'A fixture observation.'}], 'limitations': []})
        source = ['EV-001']
        scored = {'score': 4, 'justification': 'Synthetic observation.', 'evidence': source, 'limitations': ''}
        finding = {'observation': 'The prompt omitted the upper bound.', 'attribution': ['specification_defect'],
                   'certainty': 'supported', 'justification': 'Prompt comparison.', 'evidence': ['PROMPT'],
                   'limitations': ''}
        event_rows = [dict(summary='Synthetic event.', evidence=source, **event) for event in events]
        assessment = {
            'coverage': 'Fixture observations.', 'limitations': [], 'acceptance': [],
            'trajectory': {'coverage': coverage, 'events': event_rows},
            'dimensions': {'prompt_quality': scored, 'implementation_quality': scored, 'agent_performance': scored},
            'findings': [finding, finding], 'recommendations': [
                {'action': 'Include the upper bound.', 'justification': 'Regression fixture.', 'evidence': source}]}
        judge = {'independence': 'Fresh review.', 'ratings_visible': False, 'model': 'synthetic judge'}
        eid = self.store.preliminary(task, run, {'rubric_version': rubric, 'judge': judge,
                                                 'assessment': assessment}, RUBRIC)['evaluation_id']
        if finalize:
            self.store.final(task, run, eid, {'assessment': assessment, 'feedback_ids': list(confirmed),
                             'confirmed_legacy_feedback_ids': list(confirmed),
                             'change_explanation': 'No changes.', 'interview_status': 'skipped'})
        return eid

    @staticmethod
    def group(report, key, value):
        return next(g for g in report['groups'][key] if g['value'] == value)

    def test_latest_final_per_execution_with_unknowns_partial_sources_and_legacy(self):
        task = self.task('Multiple executions')
        late = self.store.run(task, 1, {'started_at': '2022-01-01T12:00:00Z', 'model': 'gpt-6.2-astra',
                                        'skills_used': ['superpowers:writing-plans']})['execution_id']
        early = self.store.run(task, 1, {'started_at': '2021-01-01T12:00:00Z', 'model': 'GPT-6.2 Sol',
                                         'skills_used': [], 'plugins_used': []})['execution_id']
        self.store.feedback(task, {'executed_revision': 1, 'prompt_rating': 2, 'execution': {'user_accepted': False}})
        self.judge(task, early, confirmed=[1], events=[{'kind': 'requirement_change'}])
        self.judge(task, early, rubric='v2', events=[{'kind': 'requirement_change'}])
        self.judge(task, early, rubric='v3', finalize=False)
        self.store.feedback(task, {'executed_revision': 1, 'execution_id': early, 'prompt_rating': 5,
                                   'execution': {'user_accepted': True}})
        self.judge(task, late, coverage='partial', events=[{'kind': 'corrective_iteration'}])
        self.store.feedback(task, {'rating': 4, 'rating_scope': 'overall', 'execution': {'model': 'gpt-6.2-astra'}})
        empty = self.task('No execution')
        self.store.feedback(empty, {'implementation_rating': 1, 'outcome': 'partial'})
        pending = self.task('Unevaluated')
        self.store.run(pending, 1, {})
        before = {p: p.read_bytes() for p in self.store.root.rglob('*') if p.is_file()}
        groups = ('model_family', 'superpowers', 'preparation_config', 'judge_config', 'rubric')
        data = history(self.store, groups=groups, details=True)
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.root.rglob('*') if p.is_file()})
        self.assertEqual(data['tasks'], 3)
        m = data['metrics']
        self.assertEqual((m['executions'], m['evaluations'], m['final_evaluations'], m['executions_with_final']),
                         (3, 4, 3, 2))
        self.assertEqual(m['events']['corrective_iteration'], dict(n=1, unknown=2, not_applicable=0,
                         sum=0, mean=0, observed_in_partial=1))
        self.assertEqual(m['events']['requirement_change']['sum'], 1)
        self.assertEqual(m['documented_causes_by_execution']['supported'], {'specification_defect': 2})
        self.assertEqual(m['user_acceptance'], dict(numerator=1, denominator=1, rate=1, unknown=2))
        self.assertEqual(data['first_attempt_acceptance'], dict(numerator=1, denominator=1, rate=1, unknown=2))
        self.assertEqual(m['judge_human_disagreement']['prompt']['numerator'], 1)
        self.assertEqual(m['judge_final_scores']['agent_performance']['n'], 2)
        self.assertEqual(data['unlinked_feedback']['events'], 2)
        self.assertEqual(data['unlinked_feedback']['human_scores_by_event']['implementation']['sum'], 1)
        self.assertEqual(len(data['groups']['superpowers']), 3)
        astra = self.group(data, 'model_family', 'astra')
        self.assertEqual((astra['metrics']['executions'], astra['unlinked_feedback']['events']), (1, 1))
        row = next(r for r in data['executions'] if r['task_id'] == task and r['execution_id'] == early)
        self.assertEqual((row['evaluation_id'], row['feedback_ids'], row['human']['prompt']), ('EVAL-002', [1, 2], 5))
        self.assertEqual(row['findings'][0]['evidence'], ['PROMPT'])
        self.assertEqual(row['context']['rubric']['version'], 'v2')
        self.assertIn('configuration_sha256', row['context']['preparation_config'])
        self.assertIn('configuration_sha256', row['context']['judge_config'])
        self.assertEqual(history(self.store, evaluated=True)['tasks'], 1)

    def test_completed_cohort_and_first_pass_without_guessing_from_ratings(self):
        old = self.task('Older completed')
        self.store.run(old, 1, {'finished_at': '2020-01-01T00:00:00Z'})
        recent = self.task('Newer completed')
        run = self.store.run(recent, 1, {'finished_at': '2024-01-01T00:00:00Z'})['execution_id']
        self.judge(recent, run, events=[{'kind': 'corrective_iteration'}, {'kind': 'user_acceptance', 'decision': True}])
        self.store.feedback(old, {'executed_revision': 1, 'execution_id': 'RUN-001',
                                  'execution': {'user_accepted': True}})
        rated = self.task('Rating only')
        run = self.store.run(rated, 1, {})['execution_id']
        self.store.feedback(rated, {'implementation_rating': 4, 'executed_revision': 1, 'execution_id': run})
        self.judge(rated, run, coverage='partial')
        newest = history(self.store, last_completed=1)
        self.assertEqual(newest['selection'][0]['task_id'], recent)
        self.assertEqual(newest['selection'][0]['completion']['basis'], 'execution.finished_at')
        self.assertEqual(newest['first_recorded_execution_acceptance']['rate'], 1)
        self.assertEqual(newest['first_attempt_acceptance']['rate'], 0)
        self.assertEqual(history(self.store, [old])['first_attempt_acceptance']['rate'], None)
        self.store.feedback(old, {'executed_revision': 1, 'execution_id': 'RUN-001', 'additional_iterations': 0})
        self.assertEqual(history(self.store, [old])['first_attempt_acceptance']['rate'], 1)
        self.assertEqual(history(self.store, last_completed=30)['tasks'], 2)

    def test_first_order_requires_evidence_for_multi_run_task(self):
        task = self.task('Order unknown')
        first = self.store.run(task, 1, {})['execution_id']
        self.store.feedback(task, {'executed_revision': 1, 'execution_id': first, 'additional_iterations': 0,
                                  'execution': {'user_accepted': True}})
        self.store.run(task, 1, {'started_at': '2020-01-01T00:00:00Z'})
        result = history(self.store)
        self.assertEqual(result['tasks_with_unknown_first_execution'], 1)
        self.assertEqual(result['first_attempt_acceptance']['denominator'], 0)

    def test_early_acceptance_and_later_corrections_keep_their_order(self):
        task = self.task('Changed scope after acceptance')
        run = self.store.run(task, 1, {})['execution_id']
        self.judge(task, run, events=[{'kind': 'user_acceptance', 'decision': True},
                                      {'kind': 'scope_extension'}, {'kind': 'corrective_iteration'},
                                      {'kind': 'user_acceptance', 'decision': False}])
        data = history(self.store)
        self.assertEqual(data['first_attempt_acceptance']['rate'], 1)
        self.assertEqual(data['metrics']['user_acceptance']['rate'], 0)
        self.assertEqual(data['metrics']['events']['corrective_iteration']['sum'], 1)

    def test_unordered_conflicting_decisions_and_partial_transcript_are_unknown(self):
        task = self.task('Previous report and new, incomplete transcript')
        run = self.store.run(task, 1, {})['execution_id']
        self.store.feedback(task, {'executed_revision': 1, 'execution_id': run,
                                   'execution': {'user_accepted': False}})
        self.judge(task, run, coverage='partial', events=[{'kind': 'corrective_iteration'},
                                                          {'kind': 'user_acceptance', 'decision': True}])
        data = history(self.store, details=True)
        self.assertIsNone(data['metrics']['user_acceptance']['rate'])
        self.assertIsNone(data['first_attempt_acceptance']['rate'])
        self.assertTrue(data['executions'][0]['acceptance_sources_disagree'])
        self.store.feedback(task, {'executed_revision': 1, 'execution_id': run,
                                   'execution': {'user_accepted': True}})
        self.assertEqual(history(self.store)['metrics']['user_acceptance']['rate'], 1)

    def test_cli_read_only_including_missing_or_busy_root(self):
        invocation = [sys.executable, str(ROOT / 'scripts/judge_analysis.py'), '--root', str(self.store.root), 'history']
        result = subprocess.run(invocation, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['tasks'], 0)
        self.assertFalse(self.store.root.exists())
        self.store.root.mkdir()
        (self.store.root / '.write-lock').mkdir()
        with self.assertRaisesRegex(StoreError, 'busy'):
            history(self.store)
        self.assertTrue((self.store.root / '.write-lock').is_dir())
