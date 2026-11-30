import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from scripts.judge_store import JudgeStore


ROOT = Path(__file__).resolve().parents[1]


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'tasks'
        self.store = JudgeStore(self.root)
        self.task = self.store.create('Retry', 'One invoice after retry.', 'Verify a retry leaves one invoice.')['id']
        self.empty = self.store.create('Untested', 'Request', 'Prompt')['id']
        docs = (ROOT / 'references/judge-storage.md').read_text()
        examples = [json.loads(block) for block in re.findall(r'```json\n(.*?)\n```', docs, re.S)]
        self.assessment = next(example for example in examples if 'dimensions' in example)
        self.human = next(example for example in examples if 'prompt_rating' in example)
        self.config = next(example for example in examples if 'ratings_visible' in example)

    def run_with_claim(self, **metadata):
        run = self.store.run(self.task, 1, metadata)['execution_id']
        self.store.evidence(self.task, run, {'items': [
            {'kind': 'agent_claim', 'source': 'closing message', 'locator': 'line/1', 'text': 'Everything passed.'}
        ], 'limitations': ['No code or tool outputs.']})
        return run

    def evaluate(self, run, feedback_ids=(), pending=False, rubric=None):
        payload = {'assessment': self.assessment, 'judge': self.config, 'rubric_version': 'judge-v1'}
        path = rubric or ROOT / 'references/judge-rubric.md'
        ev = self.store.preliminary(self.task, run, payload, path)['evaluation_id']
        if not pending:
            self.store.final(self.task, run, ev, {'assessment': self.assessment, 'feedback_ids': list(feedback_ids),
                             'change_explanation': 'No new technical evidence.', 'interview_status': 'skipped'})
        return ev

    def cli(self, *args):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/judge_analysis.py'), '--root',
                                 str(self.root), *args], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_calibrate_counts_latest_final_once_and_only_pairs_scoped_human_ratings(self):
        a, b = self.run_with_claim(), self.run_with_claim()
        self.run_with_claim()
        self.human['prompt_rating'] = 2
        self.store.feedback(self.task, self.human)
        self.evaluate(a, [1])
        self.evaluate(a, [1])
        self.evaluate(a, pending=True)
        second_rubric = self.root.parent / 'rubric-v2.md'
        second_rubric.write_text('Changed rubric.', encoding='utf-8')
        self.evaluate(b, rubric=second_rubric)
        data = self.cli('calibrate')
        self.assertEqual((data['tasks'], data['tasks_without_runs'], data['attempts'], data['without_final']),
                         (2, 1, 3, 1))
        self.assertEqual(len(data['by_rubric']), 2)
        a_row, b_row = data['attempts_with_assessments']
        self.assertEqual(a_row['evaluation_id'], 'EVAL-002')
        self.assertEqual((a_row['prompt']['relation'], a_row['prompt']['feedback_id']), ('disagree', 1))
        self.assertEqual((a_row['implementation']['relation'], a_row['implementation']['human']), ('unpaired', 3))
        self.assertTrue(a_row['acceptance']['value'])
        self.assertIn('Mixed', a_row['satisfaction']['value'])
        by_rubric = data['by_rubric'][a_row['rubric_sha256']]
        self.assertEqual(by_rubric['satisfaction_by_critical_results'], {'free_text/inconclusive': 1})
        self.assertEqual(by_rubric['acceptance_by_critical_results'], {'accepted/inconclusive': 1})
        self.assertIsNone(b_row['prompt']['human'])
        self.assertIsNone(b_row['acceptance']['value'])

        self.store.feedback(self.task, {'execution_id': a, 'executed_revision': 1, 'prompt_rating': 5})
        current = self.cli('calibrate', self.task)['attempts_with_assessments'][0]
        self.assertEqual(current['prompt']['relation'], 'agree')
        self.assertEqual(current['prompt']['feedback_id'], 2)
        self.assertEqual(current['final_feedback_ids'], [1])
        self.assertEqual(current['compared_feedback_ids'], [1, 2])
        frozen = self.cli('compare', self.task, a + '/EVAL-001', b + '/EVAL-001')
        self.assertEqual(frozen['left']['calibration']['prompt']['human'], 2)

    def test_compare_identifies_conditions_and_marks_missing_criterion_evidence(self):
        a = self.run_with_claim(model='fixture-a', development_workflow='direct', skills_used=[])
        b = self.run_with_claim(model='fixture-b', development_workflow='direct')
        self.evaluate(a)
        self.evaluate(b)
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        data = self.cli('compare', self.task, a + '/EVAL-001', b + '/EVAL-001')
        self.assertEqual(data['conditions']['model'], 'different')
        self.assertEqual(data['conditions']['development_workflow'], 'matched')
        self.assertEqual(data['conditions']['skills_used'], 'unknown')
        self.assertEqual(data['matching_criteria'][0]['observed_result_favors'], 'indeterminate')
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
