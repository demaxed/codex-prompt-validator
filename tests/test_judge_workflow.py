"""Exercise the user handoff through the public commands using a disposable task store."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
ORIGIN = '11111111-0000-4000-8000-000000000001'
LINK = 'codex://threads/22222222-0000-4000-8000-000000000002'


class HandoffWorkflow(unittest.TestCase):
    def test_copy_evaluate_resume_and_analyze(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            tasks = folder / 'tasks'

            def cli(script, *args, payload=None):
                command = [sys.executable, str(ROOT / 'scripts' / (script + '.py')),
                           '--root', str(tasks), *args]
                result = subprocess.run(command, input=json.dumps(payload) if payload is not None else None,
                                        capture_output=True, text=True, env=dict(os.environ, CODEX_THREAD_ID=ORIGIN))
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                return json.loads(result.stdout)

            request = folder / 'request'
            request.write_text('Clear the selected filter when the reset button is pressed.')
            task = cli('task_store', 'create', '--title', 'Reset filter', '--request', str(request),
                       '--prompt', str(request))['id']
            request.write_text('Add a checksum to the file.')
            cli('task_store', 'create', '--title', 'Checksum', '--request', str(request), '--prompt', str(request))
            handoff = cli('task_store', 'show', task, '--revision', '1')['prompt']
            source = {'thread': {'id': LINK.split('/')[-1], 'turns': [
                {'id': 'turn-a', 'status': 'completed', 'items': [
                    {'type': 'userMessage', 'id': 'item-1', 'content': [{'type': 'text', 'text': handoff}]},
                    {'type': 'agentMessage', 'id': 'item-2', 'text': 'Implemented reset.'}]},
                {'id': 'turn-b', 'status': 'completed', 'items': [
                    {'type': 'userMessage', 'id': 'item-3', 'content': 'Please also reset sorting.'},
                    {'type': 'userMessage', 'id': 'item-4', 'content': 'The reset still keeps the selected filter.'},
                    {'type': 'commandExecution', 'id': 'item-5', 'command': 'test-reset', 'exitCode': 0,
                     'status': 'completed', 'aggregatedOutput': 'Verified filter and sorting reset.'}]}]}}

            def import_link():
                return cli('judge_import', '--thread', LINK, '--resolve', '--stdin', '--excerpts', payload=source)

            imported = import_link()
            resolved = imported['identity']
            self.assertEqual((resolved['task_id'], resolved['executed_revision']), (task, 1))
            self.assertIn('user_handoff_marker', {s['source'] for s in resolved['signals']})
            def bind():
                return cli('judge_store', 'run', task, '--revision', '1', '--file', '-',
                           payload={'thread_id': imported['thread_id']})['execution_id']
            run = bind()
            def judge(command, *args, payload=None):
                options = ['--file', '-'] if payload is not None else []
                return cli('judge_store', command, task, run, *args, *options, payload=payload)
            snapshot = dict(rubric_version='judge-v2', boundary=imported['boundary'])
            self.assertEqual(judge('status', payload=snapshot)['status'], 'new')
            selected = [i for i in imported['evidence']['items'] if i['kind'] in ('user_report', 'tool_result')]
            ids = judge('evidence', payload=dict(items=selected, limitations=[]))['evidence_ids']
            assessment = {
                'coverage': 'The fixture includes the prompt, amendment, correction and regression check.',
                'limitations': [], 'findings': [], 'recommendations': [],
                'acceptance': [dict(criterion='Reset filter and sorting', critical=True, result='pass',
                                    evidence=[ids[3]], justification='Both observed.', limitations='')],
                'dimensions': {key: dict(score=score, evidence=refs, justification=reason, limitations='')
                               for key, score, refs, reason in [
                                   ('prompt_quality', 5, ['PROMPT', 'REQUEST'], 'Original filter behavior is clear.'),
                                   ('implementation_quality', 4, [ids[3]], 'The final check passed.'),
                                   ('agent_performance', 3, [ids[2]], 'The user reported the missing reset.')]},
                'trajectory': {'coverage': 'complete', 'events': [
                    dict(kind='scope_extension', summary='The user added sorting.', evidence=[ids[1]]),
                    dict(kind='corrective_iteration', summary='The original reset needed a fix.', evidence=[ids[2]])]},
            }
            ev = judge('preliminary', payload=dict(snapshot, assessment=assessment,
                       judge=dict(ratings_visible=False, independence='Fixture judge.')))['evaluation_id']
            judge('interview', ev, payload={'questions': [
                {'id': 'accept', 'question': 'Did you accept the result after both resets passed?'},
                {'id': 'rating', 'question': 'Would you rate the prompt or implementation?'}]})
            judge('interview', ev, payload={'answers': [
                {'id': 'accept', 'answer': 'Yes, I accepted it.', 'user_accepted': True}]})
            self.assertEqual(import_link()['boundary'], imported['boundary'])
            self.assertEqual(bind(), run)
            self.assertEqual(judge('status', payload=snapshot)['evaluation_id'], ev)
            self.assertEqual([q['id'] for q in judge('interview', ev)['pending_questions']], ['rating'])
            judge('interview', ev, payload={'answers': [
                {'id': 'rating', 'answer': 'Implementation 3/5.', 'implementation_rating': 3}], 'status': 'completed'})
            receipt = judge('complete', ev, payload={'assessment': assessment,
                            'change_explanation': 'Acceptance reported. Technical findings retain their evidence.'})
            self.assertEqual(receipt['feedback_ids'], [1])
            self.assertTrue(Path(receipt['report_path']).is_file())
            self.assertEqual(judge('status', payload=snapshot)['status'], 'final')
            historical = cli('judge_analysis', 'history', '--evaluated')
            metrics = historical['metrics']
            self.assertEqual((historical['tasks'], metrics['executions'], metrics['evaluations']), (1, 1, 1))
            self.assertEqual(metrics['human_scores']['implementation']['mean'], 3)
            self.assertEqual(metrics['judge_final_scores']['implementation_quality']['mean'], 4)
            self.assertEqual(metrics['events']['corrective_iteration']['sum'], 1)
            self.assertEqual(metrics['events']['scope_extension']['sum'], 1)
            source['thread']['turns'].append({'id': 'turn-c', 'status': 'completed', 'items': [
                {'id': 'item-6', 'type': 'userMessage', 'content': 'Add a keyboard shortcut.'}]})
            updated = import_link()
            self.assertEqual(bind(), run)
            self.assertIn('updated_conversation', judge('status', payload=dict(snapshot, boundary=updated['boundary']))['reasons'])
            self.assertEqual(cli('task_store', 'show', task)['prompt'], handoff)
            self.assertTrue(cli('judge_store', 'check')['ok'])
            self.assertTrue(cli('task_store', 'check')['ok'])
