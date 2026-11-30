#!/usr/bin/env python3
"""Append-only execution, evidence and evaluation history. Python 3.9+."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

if __package__:
    from .architect_config import capture_config
    from .judge_import import MAX_BYTES, ImportFailure, contains_sensitive, read_file, thread_id
    from .task_store import Store, StoreError, digest, encoded, integer, now
else:
    from architect_config import capture_config
    from judge_import import MAX_BYTES, ImportFailure, contains_sensitive, read_file, thread_id
    from task_store import Store, StoreError, digest, encoded, integer, now


ROOT = Path(__file__).resolve().parents[1]
DIMENSIONS = ('prompt_quality', 'implementation_quality', 'agent_performance')
KINDS = ('agent_claim', 'tool_result', 'repository', 'user_report', 'judge_inference', 'context')
CAUSES = ('user_requirement_ambiguity', 'specification_defect', 'missing_repository_context',
          'implementation_defect', 'architectural_decision_defect', 'verification_gap',
          'agent_workflow_overhead', 'environment_tooling_issue', 'requirement_change', 'unknown')
RUN_TEXT = ('target_repository', 'thread_id', 'thread_link', 'base_commit', 'result_commit',
            'pull_request', 'model', 'reasoning_effort', 'development_workflow', 'started_at', 'finished_at')
RUN_LISTS = ('skills_used', 'plugins_used', 'verification_artifacts')
HEADER = ('schema_version', 'created_at', 'task_id', 'execution_id', 'executed_revision')
JUDGMENT = ('evaluation_id', 'rubric_version', 'rubric_sha256', 'judge', 'evidence_batches', 'assessment')
INTERVIEW_STATUSES = ('completed', 'partial', 'skipped', 'not_available')
EVENT_KINDS = ('requirement_clarification', 'requirement_change', 'scope_extension', 'corrective_iteration',
               'preference_change', 'environment_tooling_failure', 'implementation_attempt', 'verification',
               'user_acceptance')
EVAL_INPUTS = ('boundary', 'feedback_request_id')


def require(condition, message):
    if not condition:
        raise StoreError(message)


def fields(obj, required, optional=()):
    require(isinstance(obj, dict), 'Expected a JSON object')
    missing = set(required) - obj.keys()
    extra = obj.keys() - set(required) - set(optional)
    require(not missing and not extra, f'Invalid fields (missing {sorted(missing)}; {len(extra)} unexpected)')


def text(value):
    return isinstance(value, str) and bool(value.strip())


def text_list(value):
    return isinstance(value, list) and all(text(item) for item in value)


def unique(values):
    return len(values) == len(set(values))


def safe(value):
    require(not contains_sensitive(value), 'Sensitive input detected. Redact and review before saving.')


def read_input(path):
    raw = read_file(path) if path != '-' else sys.stdin.buffer.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES, 'Supplied file exceeds the input limit')
    return raw.decode('utf-8')


def serial(prefix, number):
    return f'{prefix}-{number:03d}'


def stamp(value):
    require(text(value), 'Expected a timestamp including its timezone')
    try:
        date = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as error:
        raise StoreError('Invalid ISO 8601 timestamp') from error
    require(date.tzinfo is not None, 'A timestamp requires an explicit timezone')
    return date


def valid_run(data):
    fields(data, (), RUN_TEXT + RUN_LISTS)
    for key, value in data.items():
        if value is None:
            continue
        if key in RUN_LISTS:
            require(text_list(value), f'{key} must be a list of strings')
        else:
            require(text(value), f'{key} must be a non-empty string')
        if key in ('started_at', 'finished_at'):
            stamp(value)
        if key in ('base_commit', 'result_commit'):
            require(re.fullmatch(r'[0-9a-fA-F]{7,64}', value), f'{key} must be a commit hash')
    if data.get('started_at') and data.get('finished_at'):
        require(stamp(data['started_at']) <= stamp(data['finished_at']), 'Execution finished before it started')


def valid_bundle(bundle):
    fields(bundle, ('items', 'limitations'))
    require(isinstance(bundle['items'], list) and text_list(bundle['limitations']), 'Invalid evidence bundle')
    require(bundle['items'] or bundle['limitations'], 'Supply some evidence or a coverage limitation')
    for item in bundle['items']:
        fields(item, ('kind', 'source', 'locator', 'text'), ('sha256',))
        require(item['kind'] in KINDS, 'Unsupported evidence provenance')
        require(all(text(item[k]) for k in ('source', 'locator', 'text')), 'Evidence requires source, locator and text')
        if 'sha256' in item:
            require(isinstance(item['sha256'], str) and re.fullmatch(r'[a-f0-9]{64}', item['sha256']),
                    'Invalid source SHA-256')


def valid_refs(values, available, required=False):
    require(text_list(values) and unique(values), 'Evidence references must be a list of distinct strings')
    require(set(values) <= available.keys(), 'Unknown or out-of-snapshot evidence reference')
    require(not required or values, 'A material judgment requires evidence references')


def valid_assessment(data, available):
    fields(data, ('coverage', 'limitations', 'dimensions', 'acceptance', 'findings', 'recommendations'), ('trajectory',))
    require(text(data['coverage']) and text_list(data['limitations']), 'Describe evidence coverage and limitations')
    fields(data['dimensions'], DIMENSIONS)
    if 'trajectory' in data:
        trajectory = data['trajectory']
        fields(trajectory, ('coverage', 'events'))
        require(trajectory['coverage'] in ('complete', 'partial', 'unknown') and isinstance(trajectory['events'], list),
                'Describe trajectory coverage and supply chronological events')
        for event in trajectory['events']:
            fields(event, ('kind', 'summary', 'evidence'), ('decision',))
            require(event['kind'] in EVENT_KINDS and text(event['summary']), 'Invalid execution trajectory event')
            valid_refs(event['evidence'], available, True)
            if 'decision' in event:
                require(event['kind'] == 'user_acceptance' and type(event['decision']) is bool
                        and any(available[k] in ('user_report', 'human_feedback') for k in event['evidence']),
                        'An acceptance decision needs an explicitly reported human decision')

    def support(row, required):
        require(text(row['justification']) and isinstance(row['limitations'], str), 'Explain judgment and limitations')
        valid_refs(row['evidence'], available, required)
        if 'confidence' in row:
            require(row['confidence'] in ('low', 'moderate', 'high', None), 'Invalid confidence')

    def independent(refs):
        return any(available[ref] in ('tool_result', 'repository', 'user_report') for ref in refs)

    for dimension, row in data['dimensions'].items():
        fields(row, ('score', 'justification', 'evidence', 'limitations'), ('confidence',))
        score = row['score']
        rated = integer(score) and score <= 5
        require(rated or score in ('unknown', 'not_applicable'), 'Score must be 1–5, unknown or not_applicable')
        support(row, rated)
        if score == 'unknown':
            require(text(row['limitations']), 'Explain why the score is unknown')
        if dimension == 'implementation_quality' and rated:
            require(independent(row['evidence']), 'An implementation score needs corroborating execution evidence')

    for key in ('acceptance', 'findings', 'recommendations'):
        require(isinstance(data[key], list), f'{key} must be a list')
    criteria = []
    for row in data['acceptance']:
        fields(row, ('criterion', 'critical', 'result', 'justification', 'evidence', 'limitations'), ('confidence',))
        require(text(row['criterion']) and type(row['critical']) is bool, 'Invalid acceptance criterion')
        require(row['result'] in ('pass', 'fail', 'unknown'), 'Invalid requirement result')
        support(row, row['result'] != 'unknown')
        if row['result'] == 'pass':
            require(independent(row['evidence']), 'A passing implementation check needs corroborating evidence')
        if row['result'] == 'unknown':
            require(text(row['limitations']), 'Explain why the acceptance result is unknown')
        criteria.append(row['criterion'])
    require(unique(criteria), 'Duplicate acceptance criterion')
    impl = data['dimensions']['implementation_quality']['score']
    if type(impl) is int and impl >= 4:
        require(all(r['result'] != 'fail' or not r['critical'] for r in data['acceptance']),
                'A failed critical check is incompatible with a high implementation score')
    for row in data['findings']:
        fields(row, ('observation', 'attribution', 'certainty', 'justification', 'evidence', 'limitations'), ('confidence',))
        causes = row['attribution']
        require(text(row['observation']) and text_list(causes) and causes and unique(causes)
                and all(c in CAUSES for c in causes), 'Invalid observation or failure attribution')
        require(row['certainty'] in ('supported', 'hypothesis', 'unknown'), 'Invalid attribution certainty')
        support(row, True)
    for row in data['recommendations']:
        fields(row, ('action', 'justification', 'evidence'))
        require(text(row['action']) and text(row['justification']), 'Explain each recommended action')
        valid_refs(row['evidence'], available, True)


def valid_judge(judge):
    fields(judge, ('independence', 'ratings_visible'), ('model', 'reasoning_effort'))
    require(text(judge['independence']), 'Describe the evaluation context and independence')
    require(judge['ratings_visible'] is None or type(judge['ratings_visible']) is bool, 'Invalid ratings_visible')
    for key in ('model', 'reasoning_effort'):
        require(judge.get(key) is None or text(judge[key]), f'Invalid judge {key}')


def valid_inputs(payload):
    if 'boundary' in payload:
        boundary = payload['boundary']
        fields(boundary, ('sha256', 'last_turn_id', 'last_item_id', 'last_locator'))
        require(isinstance(boundary['sha256'], str) and re.fullmatch(r'[a-f0-9]{64}', boundary['sha256']),
                'Invalid conversation boundary digest')
        require(all(v is None or text(v) for k, v in boundary.items() if k != 'sha256'), 'Invalid source locator')
    if 'feedback_request_id' in payload:
        require(text(payload['feedback_request_id']) and len(payload['feedback_request_id']) <= 200,
                'Use a stable source identifier for the new feedback request')
    require(text(payload['rubric_version']), 'Supply the rubric version')


def content_hash(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')))


def conversation(metadata, legacy=False):
    ids = set()
    for key in ('thread_id', 'thread_link'):
        if metadata.get(key):
            try:
                ids.add(thread_id(metadata[key]))
            except ImportFailure:
                if not legacy:
                    raise
    require(len(ids) <= 1, 'Run thread_id and thread_link identify different conversations')
    return next(iter(ids), None)


def merge_interview(state, changes):
    """Append immutable questions and answers; an exact retry has no effect."""
    fields(changes, (), ('questions', 'answers', 'status'))
    require(changes, 'An interview update needs questions, answers or an interview status')
    result = {key: list(state[key]) for key in ('questions', 'answers')}
    for key in ('questions', 'answers'):
        incoming = changes.get(key, [])
        require(isinstance(incoming, list), f'{key} must be a list')
        known = {row['id']: row for row in result[key]}
        for row in incoming:
            if key == 'questions':
                fields(row, ('id', 'question'))
                require(text(row['question']), 'Supply the question asked')
            else:
                fields(row, ('id', 'answer'), ('prompt_rating', 'implementation_rating', 'user_accepted',
                                               'user_satisfaction', 'observed_behavior'))
                require(text(row['answer']) and any(q['id'] == row['id'] for q in result['questions']),
                        'An answer must reference a saved question')
                for scope in ('prompt_rating', 'implementation_rating'):
                    if scope in row:
                        require(integer(row[scope]) and row[scope] <= 5, 'Supply only an explicit 1–5 scoped rating')
                for flag in ('user_accepted', 'observed_behavior'):
                    if flag in row:
                        require(type(row[flag]) is bool, f'{flag} must be a boolean')
                if 'user_satisfaction' in row:
                    require(text(row['user_satisfaction']), 'Supply the reported satisfaction')
            qid = row['id']
            require(isinstance(qid, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', qid), 'Invalid interview question ID')
            if qid in known:
                require(known[qid] == row, 'Interview entry already exists with different content; add a new question')
            else:
                result[key].append(row)
                known[qid] = row
    result['status'] = changes.get('status', state['status'])
    require(result['status'] in ('open', *INTERVIEW_STATUSES), 'Invalid interview status')
    require(state['status'] == 'open' or result == state, 'Interview has already ended')
    return result


def interview_feedback(state, run):
    if not state['answers']:
        return None
    questions = {row['id']: row['question'] for row in state['questions']}
    payload = {'execution_id': run['execution_id'], 'executed_revision': run['executed_revision']}
    comments = []
    for answer in state['answers']:
        comments.append(questions[answer['id']] + '\n' + answer['answer'])
        for key in ('prompt_rating', 'implementation_rating'):
            if key in answer:
                payload[key] = answer[key]
        for key in ('user_accepted', 'user_satisfaction'):
            if key in answer:
                payload.setdefault('execution', {})[key] = answer[key]
    return dict(payload, comments='\n\n'.join(comments))


def valid_feedback(payload, feedback, run):
    ids = payload['feedback_ids']
    confirmed = payload.get('confirmed_legacy_feedback_ids', [])
    for values in (ids, confirmed):
        require(isinstance(values, list) and all(integer(i) for i in values) and unique(values), 'Invalid feedback IDs')
    legacy = []
    for i in ids:
        require(i <= len(feedback), 'Referenced feedback does not exist')
        entry = feedback[i - 1]
        require(entry['executed_revision'] in (None, run['executed_revision']), 'Feedback belongs to another revision')
        if entry.get('execution_id') is None:
            legacy.append(i)
        else:
            require(entry['execution_id'] == run['execution_id'], 'Feedback belongs to another execution')
    require(set(confirmed) == set(legacy), 'Confirm the specific run for each legacy feedback ID without a run link')


def markdown(pre, final):
    """Render from immutable evaluation data; machine-readable records retain every criterion."""
    lines = [f"# {final['task_id']} / {final['execution_id']} / {final['evaluation_id']}", '',
             f"Prompt v{final['executed_revision']} · {final['rubric_version']} · {final['created_at']}", '',
             '[Executed prompt](../../../../../revisions/v' + str(final['executed_revision']) + '.md) · '
             '[Rubric](../rubric.md) · [Preliminary assessment](../preliminary.yaml)', '',
             f"Judge: {pre['judge'].get('model') or 'unknown'} / {pre['judge'].get('reasoning_effort') or 'unknown'}",
             f"Context: {pre['judge']['independence']}", '',
             '| Dimension | Preliminary | Final |', '| --- | --- | --- |']
    data = final['assessment']
    for dim in DIMENSIONS:
        lines.append(f"| {dim} | {pre['assessment']['dimensions'][dim]['score']} | {data['dimensions'][dim]['score']} |")
    if pre.get('boundary'):
        boundary = pre['boundary']
        lines += ['', '## Evaluated conversation boundary', '',
                  f"Last turn: {boundary['last_turn_id'] or 'unknown'}. Last item: {boundary['last_item_id'] or 'unknown'}.",
                  f"Location: {boundary['last_locator'] or 'unknown'}. Snapshot SHA-256: `{boundary['sha256']}`."]
    def refs(row):
        return ', '.join(row['evidence']) or 'none'
    lines += ['', '## Final assessment', '', data['coverage']]
    for dim, row in data['dimensions'].items():
        lines.append(f"- {dim} — {row['justification']} [{refs(row)}] {row['limitations']}")
    lines += ['', '## Acceptance checks', '']
    for row in data['acceptance']:
        critical = ' (critical)' if row['critical'] else ''
        lines.append(f"- {row['result'].upper()}{critical} — {row['criterion']}. {row['justification']} [{refs(row)}] {row['limitations']}")
    if not data['acceptance']:
        lines.append('No requirement checks recorded.')
    if 'trajectory' in data:
        trajectory = data['trajectory']
        lines += ['', '## Execution trajectory', '', 'Coverage: ' + trajectory['coverage'], '']
        for event in trajectory['events']:
            lines.append(f"- {event['kind']} — {event['summary']} [{refs(event)}]")
    lines += ['', '## Findings and improvements', '']
    for row in data['findings']:
        lines.append(f"- {row['observation']} ({', '.join(row['attribution'])}, {row['certainty']}). "
                     f"{row['justification']} [{refs(row)}] {row['limitations']}")
    for row in data['recommendations']:
        lines.append(f"- {row['action']} — {row['justification']} [{refs(row)}]")
    if not data['findings'] and not data['recommendations']:
        lines.append('No findings or recommendations recorded.')
    feedback_refs = ', '.join(f'[FB-{i}](../../../../../feedback.md)' for i in final['feedback_ids']) or 'none'
    lines += ['', '## Interview and changes', '', f"Interview: {final['interview_status']}. Feedback: {feedback_refs}.",
              final['change_explanation'], f"Change evidence: {', '.join(final.get('change_evidence', [])) or 'none'}"]
    if 'interview_sha256' in final:
        lines += ['', '[Saved interview questions and replies](../interview.yaml)']
    lines += ['', '## Limitations', '']
    lines.extend(f'- {s}' for s in data['limitations'])
    if not data['limitations']:
        lines.append('No additional limitations recorded.')
    lines += ['', '## Evidence inventory', '']
    for batch in final['evidence_batches']:
        lines.append(f'- [{batch}](../../../evidence/{batch}/evidence.yaml)')
    if not final['evidence_batches']:
        lines.append('No imported evidence batches.')
    return '\n'.join(lines) + '\n'


class JudgeStore(Store):
    def _directories(self, folder, prefix):
        if not self._path(folder).exists():
            return []
        children = [self._path(p) for p in folder.iterdir() if not p.name.startswith('.tmp-')]
        ids = [serial(prefix, i + 1) for i in range(len(children))]
        require(all(p.is_dir() for p in children) and {p.name for p in children} == set(ids),
                f'Missing or unexpected {prefix} record in {folder}')
        return ids

    def _publish(self, folder, files):
        self._path(folder)
        require(not folder.exists(), f'Record already exists: {folder}')
        self._path(folder.parent).mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix='.tmp-', dir=folder.parent))
        try:
            for name, body in files.items():
                self._write(stage / name, body, exclusive=True)
                require(self._path(stage / name).read_bytes() == body.encode('utf-8'), 'Staged record failed read-back')
            os.rename(stage, folder)
        finally:
            if stage.exists():
                shutil.rmtree(stage)

    def _pack(self, data):
        return encoded(dict(data, record_sha256=digest(encoded(data))))

    def _record(self, path, **identity):
        data = json.loads(self._read(path))
        require(isinstance(data, dict), f'Expected a record at {path}')
        checksum = data.pop('record_sha256', None)
        require(checksum == digest(encoded(data)), f'Record checksum mismatch: {path}')
        require(all(data.get(k) == v for k, v in identity.items()), f'Record identity mismatch: {path}')
        stamp(data.get('created_at'))
        require(data.get('schema_version') == 1, 'Unsupported judge record version')
        return data

    def _task(self, task_id):
        task = self._load(task_id)
        folder = self._folder(task_id)
        return task, folder / 'executions', self._feedback(folder)

    def _bound_runs(self, source):
        """Find persisted bindings for one canonical UUID under the caller's store lock."""
        matched = []
        for folder in self.root.glob('TASK-*'):
            executions = self._folder(folder.name) / 'executions'
            for key in self._directories(executions, 'RUN'):
                record = self._record(executions / key / 'metadata.yaml', task_id=folder.name, execution_id=key)
                if conversation(record, legacy=True) == source:
                    matched.append(record)
        return matched

    def run(self, task_id, revision, metadata=None):
        data = {} if metadata is None else metadata
        valid_run(data)
        safe(data)
        source = conversation(data)
        with self._lock():
            self._recover_feedback(task_id)
            task, folder, _ = self._task(task_id)
            require(integer(revision) and revision <= task['latest_revision'], 'Executed revision does not exist')
            if source:
                matched = self._bound_runs(source)
                require(len(matched) <= 1, 'Multiple historical runs already identify this conversation')
                if matched:
                    require((matched[0]['task_id'], matched[0]['executed_revision']) == (task_id, revision),
                            'This conversation is already bound to a different task or revision')
                    return matched[0]
                data = dict(data, thread_id=source)
            run_id = serial('RUN', len(self._directories(folder, 'RUN')) + 1)
            record = dict(data)
            record.update(schema_version=1, task_id=task_id, execution_id=run_id, executed_revision=revision,
                          prompt_sha256=task['revisions'][revision-1]['sha256'], request_sha256=task['request_sha256'],
                          created_at=now())
            self._publish(folder / run_id, {'metadata.yaml': self._pack(record)})
            return self._record(folder / run_id / 'metadata.yaml', **self._identity(record))

    def _history(self, task, folder, run_id, feedback):
        require(run_id in self._directories(folder, 'RUN'), 'Execution does not exist')
        base = folder / run_id
        task_id = task['id']
        run = self._record(base / 'metadata.yaml', task_id=task_id, execution_id=run_id)
        revision = run.get('executed_revision')
        require(integer(revision) and revision <= task['latest_revision']
                and run.get('prompt_sha256') == task['revisions'][revision-1]['sha256']
                and run.get('request_sha256') == task['request_sha256'], 'Executed revision or request mismatch')
        reserved = ('task_id', 'execution_id', 'executed_revision', 'created_at', 'schema_version',
                    'prompt_sha256', 'request_sha256')
        valid_run({k: v for k, v in run.items() if k not in reserved})
        identity = dict(task_id=task_id, execution_id=run_id, executed_revision=revision)
        batches = []
        items = []
        for batch_id in self._directories(base / 'evidence', 'BATCH'):
            batch = self._record(base / 'evidence' / batch_id / 'evidence.yaml', batch_id=batch_id, **identity)
            fields(batch, HEADER + ('batch_id', 'items', 'limitations'))
            require(isinstance(batch['items'], list), 'Invalid stored evidence items')
            original = []
            for stored in batch['items']:
                item = dict(stored)
                require(item.pop('evidence_id') == serial('EV', len(items) + 1), 'Evidence ID mismatch')
                require(item.pop('text_sha256') == digest(item['text']), 'Sanitized text hash mismatch')
                original.append(item)
                items.append(stored)
            valid_bundle({'items': original, 'limitations': batch['limitations']})
            batches.append(batch)

        evaluations = {}
        for eval_id in self._directories(base / 'evaluations', 'EVAL'):
            path = base / 'evaluations' / eval_id
            identity_eval = dict(identity, evaluation_id=eval_id)
            pre = self._record(path / 'preliminary.yaml', **identity_eval)
            self._validate_pre(pre, batches)
            require(hashlib.sha256(self._path(path / 'rubric.md').read_bytes()).hexdigest() == pre['rubric_sha256'],
                    'Archived rubric differs from the preliminary assessment')
            state = self._interview_state(path, identity_eval)
            final = None
            if self._path(path / 'final').exists():
                final = self._record(path / 'final/evaluation.yaml', **identity_eval)
                self._validate_final(final, pre, batches, feedback, run, state)
                require(self._path(path / 'final/report.md').read_bytes() == markdown(pre, final).encode('utf-8'),
                        'Final Markdown report mismatch')
            evaluations[eval_id] = (pre, final)
        return run, batches, evaluations

    @staticmethod
    def _snapshot(record, batches):
        ids = record['evidence_batches']
        require(isinstance(ids, list) and ids == [b['batch_id'] for b in batches[:len(ids)]],
                'Evidence snapshot references a missing batch or a gap')
        refs = {'REQUEST': 'context', 'PROMPT': 'context'}
        for batch in batches[:len(ids)]:
            refs.update({v['evidence_id']: v['kind'] for v in batch['items']})
        return refs

    def _validate_pre(self, pre, batches):
        fields(pre, HEADER + JUDGMENT, EVAL_INPUTS + ('architect_config', 'feedback_snapshot', 'reasons'))
        require(text(pre['rubric_version']) and isinstance(pre['rubric_sha256'], str)
                and re.fullmatch(r'[0-9a-f]{64}', pre['rubric_sha256']), 'Missing rubric identity')
        valid_judge(pre['judge'])
        valid_inputs(pre)
        valid_assessment(pre['assessment'], self._snapshot(pre, batches))

    def _validate_final(self, final, pre, batches, feedback, run, state=None):
        fields(final, HEADER + JUDGMENT + ('preliminary_sha256', 'feedback_ids', 'interview_status', 'change_explanation'),
               ('change_evidence', 'confirmed_legacy_feedback_ids', 'interview_sha256', 'completion_sha256'))
        for key in ('rubric_version', 'rubric_sha256', 'judge'):
            require(final[key] == pre[key], f'Final {key} differs from its preliminary record')
        require(final['preliminary_sha256'] == digest(encoded(pre)), 'Wrong preliminary assessment reference')
        require(len(final['evidence_batches']) >= len(pre['evidence_batches']), 'Final evidence predates preliminary')
        valid_feedback(final, feedback, run)
        refs = self._snapshot(final, batches)
        for i in final['feedback_ids']:
            entry = feedback[i - 1]
            has_observation = (entry['comments'].strip() or entry['problems'] or entry['successful_aspects']
                               or entry['outcome'] != 'unknown' or (entry.get('execution') or {}).get('verification_results'))
            refs[f'FB-{i}'] = 'user_report' if has_observation and not entry.get('source_evaluation') else 'human_feedback'
        if 'interview_sha256' in final:
            require(state and final['interview_sha256'] == content_hash(state), 'Interview checkpoint mismatch')
            if state['answers']:
                require(any(feedback[i - 1].get('source_evaluation') == pre['evaluation_id']
                            for i in final['feedback_ids']), 'The report must link the saved interview feedback')
                refs['INTERVIEW'] = 'human_feedback'
                for row in state['answers']:
                    refs['ANSWER-' + row['id']] = 'user_report' if row.get('observed_behavior') else 'human_feedback'
        valid_assessment(final['assessment'], refs)
        require(final['interview_status'] in INTERVIEW_STATUSES, 'Invalid interview status')
        require(text(final['change_explanation']), 'Explain changes or confirm unchanged judgments')
        old, new = pre['assessment'], final['assessment']
        changed = (any(old['dimensions'][k]['score'] != new['dimensions'][k]['score'] for k in DIMENSIONS)
                   or [(c['criterion'], c['result']) for c in old['acceptance']] !=
                      [(c['criterion'], c['result']) for c in new['acceptance']])
        valid_refs(final.get('change_evidence', []), refs, changed)

    def _context(self, task_id, run_id):
        task, folder, feedback = self._task(task_id)
        run, batches, evaluations = self._history(task, folder, run_id, feedback)
        return folder / run_id, run, batches, evaluations, feedback

    @staticmethod
    def _identity(run):
        return {k: run[k] for k in ('task_id', 'execution_id', 'executed_revision')}

    def evidence(self, task_id, run_id, bundle):
        valid_bundle(bundle)
        safe(bundle)
        with self._lock():
            base, run, batches, _, _ = self._context(task_id, run_id)
            # A second import of the same source location and reviewed content keeps its original ID.
            def source_key(item):
                return tuple(item.get(key) for key in ('source', 'locator', 'kind', 'text', 'sha256'))

            known = {source_key(item): item['evidence_id'] for b in batches for item in b['items']}
            count = sum(len(b['items']) for b in batches)
            items, refs = [], []
            for item in bundle['items']:
                key = source_key(item)
                if key not in known:
                    known[key] = serial('EV', count + len(items) + 1)
                    items.append(dict(item, evidence_id=known[key], text_sha256=digest(item['text'])))
                refs.append(known[key])
            refs = list(dict.fromkeys(refs))
            known_limits = {note for batch in batches for note in batch['limitations']}
            if not items and set(bundle['limitations']) <= known_limits:
                return {'batch_id': None, 'evidence_ids': refs}
            batch_id = serial('BATCH', len(batches) + 1)
            data = dict(self._identity(run), schema_version=1, created_at=now(), batch_id=batch_id,
                        items=items, limitations=bundle['limitations'])
            self._publish(base / 'evidence' / batch_id, {'evidence.yaml': self._pack(data)})
            return {'batch_id': batch_id, 'evidence_ids': refs}

    @staticmethod
    def _rubric(rubric):
        rubric_content = read_input(rubric)
        require(text(rubric_content), 'Rubric must be a non-empty UTF-8 document')
        safe(rubric_content)
        return rubric_content

    def _evaluation_state(self, base, run, batches, evaluations, feedback, payload, rubric_hash):
        """Match only the latest snapshot. A return to an older state is a new evaluation."""
        if not evaluations:
            return {'status': 'new', 'reasons': ['new_attempt']}
        eval_id = next(reversed(evaluations))
        pre, final = evaluations[eval_id]
        reasons = []
        if pre.get('boundary') != payload.get('boundary'):
            reasons.append('updated_conversation')
        if [b['batch_id'] for b in batches] != (final or pre)['evidence_batches']:
            reasons.append('additional_evidence')
        if (pre['rubric_version'], pre['rubric_sha256']) != (payload['rubric_version'], rubric_hash):
            reasons.append('updated_rubric')
        # Feedback from the interview that produced this judgment is already accounted for.
        covered = set(pre.get('feedback_snapshot', [])) | set((final or {}).get('feedback_ids', []))
        has_new_feedback = any(f.get('execution_id') == run['execution_id'] and f['feedback_id'] not in covered
                               and f.get('source_evaluation') != eval_id for f in feedback)
        request_id = payload.get('feedback_request_id')
        new_request = request_id and all(prior.get('feedback_request_id') != request_id
                                         for prior, _ in evaluations.values())
        if new_request or (final and has_new_feedback):
            reasons.append('additional_feedback')
        if reasons:
            return {'status': 'new', 'reasons': reasons}
        # A historical anonymous run allowed the caller to explicitly allocate another EVAL.
        if not (conversation(run, legacy=True) or payload.get('boundary') or payload.get('feedback_request_id')):
            return {'status': 'new', 'reasons': ['repeated_evaluation']}
        path = base / 'evaluations' / eval_id
        if final:
            if 'completion_sha256' in final:
                self._complete_metadata(run, path / 'final', final)
            return dict(evaluation_id=eval_id, status='final', reasons=['unchanged'], path=str(path / 'final/evaluation.yaml'),
                        report_path=str(path / 'final/report.md'))
        return dict(evaluation_id=eval_id, status='preliminary', reasons=['resume_interview'],
                    path=str(path / 'preliminary.yaml'))

    def status(self, task_id, run_id, payload, rubric=ROOT / 'references/judge-rubric.md'):
        fields(payload, ('rubric_version',), EVAL_INPUTS)
        valid_inputs(payload)
        safe(payload)
        rubric_hash = digest(self._rubric(rubric))
        with self._lock():
            self._recover_feedback(task_id)
            context = self._context(task_id, run_id)
            return self._evaluation_state(*context, payload, rubric_hash)

    def preliminary(self, task_id, run_id, payload, rubric=ROOT / 'references/judge-rubric.md'):
        fields(payload, ('rubric_version', 'judge', 'assessment'), EVAL_INPUTS)
        safe(payload)
        valid_inputs(payload)
        valid_judge(payload['judge'])
        rubric_content = self._rubric(rubric)
        rubric_hash = digest(rubric_content)
        with self._lock():
            self._recover_feedback(task_id)
            base, run, batches, evaluations, feedback = self._context(task_id, run_id)
            status = self._evaluation_state(base, run, batches, evaluations, feedback, payload, rubric_hash)
            if status['status'] != 'new':
                return status
            eval_id = serial('EVAL', len(evaluations) + 1)
            judge = payload['judge']
            config = capture_config('judge', model=judge.get('model'), reasoning_effort=judge.get('reasoning_effort'))
            record = dict(self._identity(run), schema_version=1, created_at=now(), evaluation_id=eval_id,
                          architect_config=config, reasons=status['reasons'],
                          feedback_snapshot=[f['feedback_id'] for f in feedback if f.get('execution_id') == run_id],
                          rubric_sha256=rubric_hash, evidence_batches=[b['batch_id'] for b in batches], **payload)
            self._validate_pre(record, batches)
            path = base / 'evaluations' / eval_id
            self._publish(path, {'preliminary.yaml': self._pack(record), 'rubric.md': rubric_content})
            self._record(path / 'preliminary.yaml', evaluation_id=eval_id)
            return {'evaluation_id': eval_id, 'status': 'preliminary', 'reasons': status['reasons'],
                    'path': str(path / 'preliminary.yaml')}

    def _interview_state(self, path, identity):
        empty = {'questions': [], 'answers': [], 'status': 'open'}
        checkpoint = self._path(path / 'interview.yaml')
        if not checkpoint.exists():
            return empty
        record = self._record(checkpoint, **identity)
        return merge_interview(empty, record['interview'])

    def _save_interview(self, path, identity, state):
        record = dict(identity, schema_version=1, created_at=now(), interview=state)
        self._write(path / 'interview.yaml', self._pack(record))
        require(self._interview_state(path, identity) == state, 'Interview checkpoint read-back failed')

    def interview(self, task_id, run_id, eval_id, changes=None):
        if changes is not None:
            safe(changes)
        with self._lock():
            self._recover_feedback(task_id)
            base, run, _, evaluations, feedback = self._context(task_id, run_id)
            require(eval_id in evaluations, 'Preliminary evaluation does not exist')
            path = base / 'evaluations' / eval_id
            identity = dict(self._identity(run), evaluation_id=eval_id)
            state = self._interview_state(path, identity)
            if changes is not None:
                require(evaluations[eval_id][1] is None, 'Finalized interview is immutable')
                updated = merge_interview(state, changes)
                if state != updated:
                    self._save_interview(path, identity, updated)
                    state = updated
            answered = {row['id'] for row in state['answers']}
            return dict(self._identity(run), evaluation_id=eval_id, interview=state,
                        pending_questions=[row for row in state['questions'] if row['id'] not in answered]
                        if state['status'] == 'open' else [],
                        existing_feedback=[entry for entry in feedback if entry.get('execution_id') == run_id])

    def final(self, task_id, run_id, eval_id, payload):
        fields(payload, ('assessment', 'feedback_ids', 'interview_status', 'change_explanation'),
               ('change_evidence', 'confirmed_legacy_feedback_ids'))
        safe(payload)
        with self._lock():
            task, folder, feedback = self._task(task_id)
            run, batches, evaluations = self._history(task, folder, run_id, feedback)
            require(eval_id in evaluations, 'Preliminary evaluation does not exist')
            pre, previous = evaluations[eval_id]
            require(previous is None, 'Final assessment already exists; start another evaluation')
            record = dict(self._identity(run), schema_version=1, created_at=now(), evaluation_id=eval_id,
                          evidence_batches=[b['batch_id'] for b in batches], judge=pre['judge'],
                          rubric_version=pre['rubric_version'], rubric_sha256=pre['rubric_sha256'],
                          preliminary_sha256=digest(encoded(pre)), **payload)
            self._validate_final(record, pre, batches, feedback, run)
            if record.get('confirmed_legacy_feedback_ids'):
                self._legacy_bindings(task, folder, feedback, run_id, record['confirmed_legacy_feedback_ids'])
            path = folder / run_id / 'evaluations' / eval_id / 'final'
            self._publish(path, {'evaluation.yaml': self._pack(record), 'report.md': markdown(pre, record)})
            return {'evaluation_id': eval_id, 'status': 'final', 'path': str(path / 'evaluation.yaml'),
                    'report_path': str(path / 'report.md')}

    def _complete_metadata(self, run, path, final):
        """Refresh the latest-final pointers after publishing. Retrying an old receipt cannot move them back."""
        summary = {k: final[k] for k in ('execution_id', 'executed_revision', 'evaluation_id', 'created_at')}
        summary['report_path'] = str((path / 'report.md').relative_to(self._folder(run['task_id'])))
        pointer = self._path(path.parents[2] / 'latest-final.yaml')
        previous = self._record(pointer, **self._identity(run)) if pointer.exists() else None
        if not previous or previous['created_at'] < final['created_at']:
            self._write(pointer, self._pack(dict(summary, task_id=run['task_id'], schema_version=1)))
        stored = self._record(pointer, **self._identity(run))
        require(stored['created_at'] >= final['created_at'], 'Execution summary read-back failed')
        task = self._load(run['task_id'])
        previous = task.get('last_judgment')
        if not previous or previous['created_at'] < final['created_at']:
            task.update(last_judgment=summary, updated_at=max(task['updated_at'], final['created_at']))
            self._finish(self._folder(task['id']), task)
        else:
            # The metadata write could have succeeded just before a prior index write failed.
            expected = self._index_text(self._all())
            if not (self.root / 'index.md').exists() or self._read(self.root / 'index.md') != expected:
                self._index()

    def complete(self, task_id, run_id, eval_id, payload):
        """Validate the entire proposed final before committing the interview to the feedback ledger."""
        fields(payload, ('assessment', 'change_explanation'),
               ('feedback_ids', 'interview_status', 'change_evidence', 'confirmed_legacy_feedback_ids'))
        safe(payload)
        input_hash = content_hash(payload)
        with self._lock():
            self._recover_feedback(task_id)
            task, folder, feedback = self._task(task_id)
            run, batches, evaluations = self._history(task, folder, run_id, feedback)
            require(eval_id in evaluations, 'Preliminary evaluation does not exist')
            pre, final = evaluations[eval_id]
            identity = dict(self._identity(run), evaluation_id=eval_id)
            base = folder / run_id / 'evaluations' / eval_id
            path = base / 'final'
            if final:
                require(final.get('completion_sha256') == input_hash, 'Final assessment already exists with different input')
            else:
                state = self._interview_state(base, identity)
                status = payload.get('interview_status', state['status'])
                require(status in INTERVIEW_STATUSES and state['status'] in ('open', status),
                        'Complete, terminate or explicitly skip the interview before finalizing')
                closed = merge_interview(state, {'status': status})
                report = interview_feedback(state, run)
                linked = [f['feedback_id'] for f in feedback if f.get('execution_id') == run_id]
                ids = payload.get('feedback_ids', linked)
                require(isinstance(ids, list) and all(integer(i) for i in ids) and unique(ids), 'Invalid feedback IDs')
                ids = list(ids)
                proposed_feedback = list(feedback)
                if report:
                    prior = next((f for f in feedback if f.get('execution_id') == run_id
                                  and f.get('source_evaluation') == eval_id), None)
                    feedback_id = prior['feedback_id'] if prior else len(feedback) + 1
                    if prior is None:
                        proposed_feedback.append(dict(self._feedback_payload(report, task), feedback_id=feedback_id,
                                                      source_evaluation=eval_id))
                    if feedback_id not in ids:
                        ids.append(feedback_id)
                final = dict(payload, **identity, schema_version=1, created_at=now(), judge=pre['judge'],
                             rubric_version=pre['rubric_version'], rubric_sha256=pre['rubric_sha256'],
                             preliminary_sha256=digest(encoded(pre)), evidence_batches=pre['evidence_batches'],
                             interview_sha256=content_hash(closed), completion_sha256=input_hash)
                final.update(interview_status=status, feedback_ids=ids)
                self._validate_final(final, pre, batches, proposed_feedback, run, closed)
                if final.get('confirmed_legacy_feedback_ids'):
                    self._legacy_bindings(task, folder, feedback, run_id, final['confirmed_legacy_feedback_ids'])
                if state != closed:
                    self._save_interview(base, identity, closed)
                if report:
                    self._feedback_locked(task_id, report, source_evaluation=eval_id)
                    feedback = self._feedback(self._folder(task_id))
                    self._validate_final(final, pre, batches, feedback, run, closed)
                self._publish(path, {'evaluation.yaml': self._pack(final), 'report.md': markdown(pre, final)})
            self._complete_metadata(run, path, final)
            _, _, _, verified, _ = self._context(task_id, run_id)
            require(verified[eval_id][1] == final, 'Completed evaluation read-back failed')
            return dict(identity, status='final', feedback_ids=final['feedback_ids'], path=str(path / 'evaluation.yaml'),
                        report_path=str(path / 'report.md'))

    def _legacy_bindings(self, task, folder, feedback, run_id=None, confirmed=()):
        owners = {i: run_id for i in confirmed}
        for other in self._directories(folder, 'RUN'):
            if other == run_id:
                continue
            _, _, evaluations = self._history(task, folder, other, feedback)
            for _, final in evaluations.values():
                for i in (final or {}).get('confirmed_legacy_feedback_ids', []):
                    require(owners.setdefault(i, other) == other, 'Legacy feedback already linked to another execution')

    @staticmethod
    def _statuses(evaluations):
        return [dict(evaluation_id=k, status='final' if v[1] else 'preliminary') for k, v in evaluations.items()]

    def list_runs(self, task_id):
        with self._lock():
            task, folder, feedback = self._task(task_id)
            rows = []
            for run_id in self._directories(folder, 'RUN'):
                run, _, evaluations = self._history(task, folder, run_id, feedback)
                rows.append(dict(run, evaluations=self._statuses(evaluations)))
            return rows

    def show_run(self, task_id, run_id, evaluation_id=None):
        with self._lock():
            _, run, batches, evaluations, feedback = self._context(task_id, run_id)
            folder = self._folder(task_id)
            result = dict(run=run, evaluations=self._statuses(evaluations),
                          request=self._read(folder / 'request.md'),
                          prompt=self._read(folder / 'revisions' / f"v{run['executed_revision']}.md"))
            if evaluation_id is not None:
                require(evaluation_id in evaluations, 'Evaluation does not exist')
                pre, final = evaluations[evaluation_id]
                batches = batches[:len((final or pre)['evidence_batches'])]
                result.update(preliminary=pre, final=final,
                              feedback=[feedback[i-1] for i in (final or {}).get('feedback_ids', [])])
            return dict(result, evidence=[v for b in batches for v in b['items']],
                        evidence_limitations=[v for b in batches for v in b['limitations']])

    def check_judge(self, task_id=None):
        with self._lock():
            ids = [task_id] if task_id is not None else [p.name for p in sorted(self.root.glob('TASK-*'))]
            for key in ids:
                task, folder, feedback = self._task(key)
                self._legacy_bindings(task, folder, feedback)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT / 'tasks')
    commands = parser.add_subparsers(dest='command', required=True)
    for cmd in ('run', 'evidence', 'status', 'preliminary', 'interview', 'complete', 'final', 'list', 'show', 'check'):
        sub = commands.add_parser(cmd)
        sub.add_argument('task', nargs='?' if cmd == 'check' else None)
        if cmd in ('evidence', 'status', 'preliminary', 'interview', 'complete', 'final', 'show'):
            sub.add_argument('execution')
        if cmd == 'run':
            sub.add_argument('--revision', type=int, required=True)
        if cmd in ('final', 'interview', 'complete'):
            sub.add_argument('evaluation')
        if cmd == 'show':
            sub.add_argument('--evaluation')
        if cmd in ('preliminary', 'status'):
            sub.add_argument('--rubric', type=Path, default=ROOT / 'references/judge-rubric.md')
        if cmd in ('run', 'evidence', 'status', 'preliminary', 'interview', 'complete', 'final'):
            sub.add_argument('--file', required=cmd not in ('run', 'interview'), help='Reviewed JSON payload path or - for stdin')
    args = parser.parse_args()
    store = JudgeStore(args.root)
    try:
        payload = None
        if getattr(args, 'file', None):
            payload = json.loads(read_input(args.file))
        if args.command == 'run':
            result = store.run(args.task, args.revision, payload)
        elif args.command == 'evidence':
            result = store.evidence(args.task, args.execution, payload)
        elif args.command == 'status':
            result = store.status(args.task, args.execution, payload, args.rubric)
        elif args.command == 'preliminary':
            result = store.preliminary(args.task, args.execution, payload, args.rubric)
        elif args.command == 'final':
            result = store.final(args.task, args.execution, args.evaluation, payload)
        elif args.command == 'complete':
            result = store.complete(args.task, args.execution, args.evaluation, payload)
        elif args.command == 'interview':
            result = store.interview(args.task, args.execution, args.evaluation, payload)
        elif args.command == 'list':
            result = store.list_runs(args.task)
        elif args.command == 'show':
            result = store.show_run(args.task, args.execution, args.evaluation)
        else:
            store.check_judge(args.task)
            result = {'ok': True}
        print(encoded(result), end='')
        return 0
    except (StoreError, ImportFailure, OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
