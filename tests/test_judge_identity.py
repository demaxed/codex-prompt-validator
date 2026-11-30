import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import judge_import as imp
from scripts.judge_identity import handoff, resolve_identity
from scripts.judge_store import JudgeStore
from scripts.task_store import digest, encoded


DOWNSTREAM = '019e00aa-1111-7111-8111-111111111111'
ORIGIN = '019e00aa-2222-7222-8222-222222222222'
OTHER = '019e00aa-3333-7333-8333-333333333333'
SCRIPT = Path(imp.__file__).resolve()


class LinkWorkflowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'tasks'
        self.store = JudgeStore(self.root)
        self.a = self.store.create('First', 'Initial request.', 'Implement retries.', origin_thread_id=ORIGIN)['id']
        self.b = self.store.create('Second', 'Second request.', 'Add examples.', origin_thread_id=ORIGIN)['id']
        self.prompt = self.store.show(self.a, 1)['prompt']

    def invoke(self, artifact, *flags, code=0):
        result = subprocess.run([sys.executable, str(SCRIPT), '--thread', 'codex://threads/' + DOWNSTREAM,
                                 '--root', str(self.root), '--resolve', '--stdin', *flags],
                                input=json.dumps(artifact).encode(), capture_output=True,
                                env=dict(os.environ, CODEX_THREAD_ID=ORIGIN))
        self.assertEqual(result.returncode, code, (result.stdout.decode(), result.stderr.decode()))
        return json.loads(result.stdout)

    @staticmethod
    def page(turns, cursor=None, tid=DOWNSTREAM):
        return dict(schemaVersion=1, thread=dict(id=tid, kind='codex', preview='Private chat preview'),
                    page=dict(order='newest_first', hasMore=bool(cursor), nextCursor=cursor), turns=turns)

    def test_native_desktop_link_resolves_without_any_additional_inputs(self):
        first = dict(id=ORIGIN, status='completed', startedAt=1750000000, items=[
            dict(type='userMessage', id='item-1', content=[dict(type='text', text=self.prompt)]),
            dict(type='mcpToolCall', id='item-2', tool='read', status='completed', arguments={'path': 'fixture'})])
        last = dict(id=OTHER, status='completed', items=[
            dict(type='commandExecution', id='item-3', command='run fixture', status='completed', exitCode=0,
                 output=dict(text='1 passed; token=fixture-value', truncated=True))])
        pages = [self.page([last], 'cursor'), self.page([first])]
        structural = self.invoke(pages, '--format', 'desktop')
        self.assertNotIn('run fixture', str(structural))
        compact = self.invoke(pages, '--format', 'desktop', '--summary')
        self.assertEqual(compact['evidence']['counts']['tool_result'], 1)
        self.assertNotIn('items', compact['evidence'])
        self.assertEqual(compact['boundary'], structural['boundary'])
        self.assertEqual(compact['execution_metadata']['started_at'], '2025-06-15T15:06:40+00:00')
        preview = self.invoke(pages, '--excerpts')
        self.assertEqual((preview['identity']['task_id'], preview['identity']['executed_revision']), (self.a, 1))
        self.assertEqual(preview['boundary'], structural['boundary'])
        self.assertEqual(preview['boundary']['last_turn_id'], OTHER)
        self.assertEqual(preview['boundary']['last_item_id'], 'item-3')
        records = preview['evidence']['items']
        self.assertEqual([r['kind'] for r in records], ['context', 'user_report', 'context', 'context', 'tool_result'])
        self.assertIn('1 passed', records[-1]['text'])
        self.assertIn('truncated', str(preview['evidence']['limitations']))
        self.assertNotIn('Private chat preview', str(preview))
        self.assertNotIn('fixture-value', str(preview))
        first['items'][0]['content'][0]['text'] = self.prompt.replace('Implement retries', 'Implement safe retries')
        changed = self.invoke(pages, '--format', 'desktop')
        self.assertNotEqual(changed['boundary']['sha256'], structural['boundary']['sha256'])

    def test_wrong_export_scope_and_inconsistent_desktop_pages_stop_before_binding(self):
        for pages in ([self.page([], 'cursor'), self.page([], tid=OTHER)],
                      self.page([], tid=OTHER),
                      {'thread': {'id': OTHER, 'turns': []}}):
            with self.subTest(pages=pages):
                result = self.invoke(pages, code=2)
                self.assertEqual(result['identity']['status'], 'unresolved')
                self.assertIsNone(result['boundary'])
                self.assertFalse(result['evidence']['items'])

    def test_incomplete_desktop_older_page_is_reported(self):
        partial = self.page([dict(id=ORIGIN, items=[dict(id='item-1', type='userMessage', content=self.prompt)])],
                            'cursor')
        result = self.invoke(partial)
        self.assertIn('Earlier Desktop history pages', str(result['evidence']['limitations']))

    def test_ambiguous_origin_agent_quoted_markers_and_unrelated_text(self):
        result = self.invoke([{'role': 'assistant', 'content': self.prompt},
                              {'role': 'tool', 'content': self.prompt},
                              {'role': 'user', 'content': 'Great.'}], code=3)
        self.assertEqual(result['identity']['status'], 'ambiguous')
        self.assertEqual({r['task_id'] for r in result['identity']['candidates']}, {self.a, self.b})
        self.assertNotIn('user_handoff_marker', str(result['identity']))
        result = self.invoke([{'role': 'assistant', 'content': self.prompt}], '--origin-thread', OTHER, code=3)
        self.assertEqual(result['identity']['status'], 'unresolved')

    def test_conflicting_body_marker_and_explicit_selection_require_clarification(self):
        edited = self.prompt.replace('Implement retries.', 'Add examples.')
        msg = [{'type': 'userMessage', 'content': edited}]
        result = self.invoke(msg, '--task-id', self.a, '--revision', '1', code=3)
        self.assertEqual(result['identity']['status'], 'conflict')
        result = self.invoke(msg, '--task-id', self.b, '--revision', '1', '--confirm-conflict')
        self.assertEqual(result['identity']['task_id'], self.b)
        self.assertIn('user_confirmed_conflict', str(result['identity']))

    def test_existing_run_binding_cannot_be_displaced(self):
        self.store.run(self.a, 1, {'thread_link': 'codex://threads/' + DOWNSTREAM})
        result = self.invoke([{'role': 'assistant', 'content': 'Complete.'}], '--origin-thread', OTHER)
        self.assertEqual(result['identity']['task_id'], self.a)
        msg = [{'role': 'user', 'content': self.store.show(self.b, 1)['prompt']}]
        for flags in ([], ['--task-id', self.b, '--revision', '1', '--confirm-conflict']):
            result = self.invoke(msg, *flags, code=3)
            self.assertEqual(result['identity']['status'], 'conflict')

    def test_exact_unmarked_historical_revision(self):
        # Build a pre-marker fixture, including its original verified checksum.
        folder = self.root / self.a
        data = json.loads((folder / 'metadata.yaml').read_text())
        prompt = ('Historical prompt.\n' * 280) + 'Original completion criteria.\n'
        (folder / 'revisions/v1.md').write_text(prompt)
        data['revisions'][0]['sha256'] = digest(prompt)
        data['revisions'][0].pop('origin_thread_id')
        data.pop('origin_thread_id')
        (folder / 'metadata.yaml').write_text(encoded(data))
        result = self.invoke([{'role': 'user', 'content': prompt.replace('\n', '\r\n')}], '--excerpts')
        self.assertEqual(result['identity']['task_id'], self.a)
        self.assertIn('exact_prompt_body', str(result['identity']))
        self.assertNotIn('user_handoff_marker', str(result['identity']))

    def test_origin_selects_a_revision_only_when_supported(self):
        self.store.revise(self.a, 'Implement retries for reads.', 'Narrowed scope.', 1, origin_thread_id=OTHER)
        selected = resolve_identity(self.root, [], downstream=DOWNSTREAM, origin=OTHER)
        self.assertEqual((selected['task_id'], selected['executed_revision']), (self.a, 2))
        bad_marker = handoff(self.prompt.replace('v1', 'v999'))
        self.assertEqual(resolve_identity(self.root, [bad_marker], origin=ORIGIN)['status'], 'conflict')
        same = resolve_identity(self.root, [handoff(self.prompt)], downstream=ORIGIN, origin=ORIGIN)
        self.assertEqual(same['status'], 'conflict')


if __name__ == '__main__':
    unittest.main()
