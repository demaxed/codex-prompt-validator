#!/usr/bin/env python3
"""Local task history; Python 3.9+, standard library only. See --help and references/task-storage.md."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import time
import uuid

if __package__:
    from .architect_config import capture_config
else:
    from architect_config import capture_config


STATUSES = ('ready', 'in_progress', 'implemented', 'feedback_received')
WORKFLOWS = ('direct', 'spec_driven')
RATING_SCOPES = ('prompt', 'implementation')
EXECUTION_TEXT = {'target_repository', 'base_commit', 'result_commit', 'pull_request', 'model',
                  'reasoning_effort', 'harness_version', 'development_workflow', 'specification_id',
                  'architect_revision', 'user_satisfaction'}
EXECUTION_LISTS = {'skills_used', 'plugins_used', 'tools_used', 'verification_results', 'review_defects'}
EXECUTION_COUNTS = {'execution_seconds', 'time_to_acceptance_seconds', 'token_usage'}
CAUSES = ('specification_defect', 'implementation_defect', 'missing_repository_context',
          'user_requirement_ambiguity', 'verification_gap', 'environment_tooling_issue',
          'agent_workflow_overhead', 'successful_implementation', 'unknown')
FEEDBACK_HEADER = '# Feedback history\n\nEntries are chronological and append-only. Unknown values remain null.\n'


class StoreError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def encoded(data):
    # JSON syntax is a YAML 1.2 subset, so no third-party YAML parser is required.
    return json.dumps(data, ensure_ascii=False, indent=2) + '\n'


def integer(value, minimum=1):
    return type(value) is int and value >= minimum


HANDOFF_MARKER = re.compile(r'(?:\A|\n\n)Task ID: (TASK-[A-Za-z0-9-]+)\nTask revision: v([1-9][0-9]*)\n?\Z')


def mark_prompt(body, task_id, revision):
    return body.rstrip('\n') + f'\n\nTask ID: {task_id}\nTask revision: v{revision}\n'


def preparation_metadata(origin, model, effort):
    if __package__:
        from .judge_import import ImportFailure, thread_id
    else:
        from judge_import import ImportFailure, thread_id
    source = origin if origin is not None else os.environ.get('CODEX_THREAD_ID')
    try:
        normalized = thread_id(source) if source else None
    except ImportFailure as error:
        if origin is not None:
            raise StoreError('Supply a valid original Task Architect thread ID') from error
        normalized = None
    return {'origin_thread_id': normalized, 'architect_config': capture_config('prepare', model, effort)}


def workflow_metadata(workflow, rationale):
    if workflow is None and rationale is None:
        return {}
    if workflow not in WORKFLOWS or not isinstance(rationale, str) or not rationale.strip():
        raise StoreError('Supply direct or spec_driven together with a short workflow rationale')
    return {'workflow': workflow, 'workflow_rationale': rationale}


def validate_execution(execution):
    if not isinstance(execution, dict):
        raise StoreError('execution must be an object')
    for field, value in execution.items():
        if field not in EXECUTION_TEXT | EXECUTION_LISTS | EXECUTION_COUNTS | {'user_accepted'}:
            raise StoreError(f'Unknown execution field: {field}')
        if value is None or value == 'not_applicable':
            continue
        if field in EXECUTION_TEXT:
            valid = isinstance(value, str) and value.strip()
        elif field in EXECUTION_LISTS:
            valid = isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)
        elif field in EXECUTION_COUNTS:
            valid = integer(value, 0)
        else:
            valid = type(value) is bool
        if not valid:
            raise StoreError(f'Invalid execution value for {field}')


def scoped_rating(feedback, scope):
    """Return the last explicit score and its event, including attributed legacy scores."""
    for entry in reversed(feedback):
        score = entry.get(scope + '_rating')
        if score is None and entry.get('rating_scope') == scope:
            score = entry['rating']
        if score is not None:
            return score, entry
    return None, None


def index_ratings(record, entries):
    def describe(score, entry):
        revision = entry['executed_revision']
        executed = f'v{revision}' if revision else 'unknown revision'
        return f"{score}/5 ({executed}; feedback {entry['feedback_id']})"

    legacy = entries[record['rating_feedback_id'] - 1] if record['rating'] is not None else None
    if not any(e.get('prompt_rating') or e.get('implementation_rating') for e in entries):
        # Existing indexes are verified byte-for-byte, including the original rating format.
        return describe(legacy['rating'], legacy) if legacy else 'unrated'
    scores = []
    if legacy and legacy.get('rating_scope') not in RATING_SCOPES:
        scope = legacy.get('rating_scope', 'unknown')
        scores.append(f"{scope} {describe(legacy['rating'], legacy)}")
    for scope in RATING_SCOPES:
        score, entry = scoped_rating(entries, scope)
        if entry is not None:
            scores.append(f'{scope} {describe(score, entry)}')
    return ', '.join(scores)


class Store:
    def __init__(self, root):
        self.root = Path(root).absolute()

    def _path(self, path):
        path = Path(path)
        if path != self.root and self.root not in path.parents:
            raise StoreError('Path is outside the task store')
        for part in (path, *path.parents):
            if part.is_symlink():
                raise StoreError(f'Symlinks are not supported in the task store: {part}')
            if part == self.root:
                break
        return path

    def _folder(self, task_id):
        if not re.fullmatch(r'TASK-[A-Za-z0-9-]+', task_id):
            raise StoreError(f'Invalid task ID: {task_id}')
        return self._path(self.root / task_id)

    def _read(self, path):
        return self._path(path).read_text(encoding='utf-8')

    def _write(self, path, text, exclusive=False):
        path = self._path(path)
        if exclusive:
            with path.open('x', encoding='utf-8', newline='') as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            return
        descriptor, temporary = tempfile.mkstemp(prefix='.tmp-', dir=path.parent)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8', newline='') as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @contextmanager
    def _lock(self):
        self._path(self.root).mkdir(parents=True, exist_ok=True)
        lock = self._path(self.root / '.write-lock')
        deadline = time.monotonic() + 10
        while True:
            try:
                lock.mkdir()
                break
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise StoreError(f'Store is busy: {lock}. Inspect its owner before recovering a stale lock.')
                time.sleep(0.05)
        try:
            self._write(lock / 'owner.json', encoded({'pid': os.getpid(), 'host': socket.gethostname(), 'created_at': now()}), True)
            yield
        finally:
            (lock / 'owner.json').unlink(missing_ok=True)
            lock.rmdir()

    def _feedback(self, folder):
        text = self._read(folder / 'feedback.md')
        blocks = re.findall(r'^```yaml\n(.*?)^```\s*$', text, re.MULTILINE | re.DOTALL)
        if text.count('\n```yaml\n') != len(blocks):
            raise StoreError(f'Malformed feedback history: {folder.name}')
        return [json.loads(block) for block in blocks]

    def _feedback_run(self, task_id, entry):
        if 'execution_id' not in entry:
            return
        run_id, revision = entry['execution_id'], entry.get('executed_revision')
        if not isinstance(run_id, str) or not re.fullmatch(r'RUN-[0-9]{3,}', run_id) or not integer(revision):
            raise StoreError('Run-specific feedback needs an execution_id and exact executed_revision')
        path = self._folder(task_id) / 'executions' / run_id / 'metadata.yaml'
        try:
            run = json.loads(self._read(path))
            if not isinstance(run, dict):
                raise ValueError('Expected execution metadata')
            if run.pop('record_sha256') != digest(encoded(run)):
                raise ValueError('Execution metadata checksum mismatch')
            if (run['task_id'], run['execution_id'], run['executed_revision']) != (task_id, run_id, revision):
                raise ValueError('Execution identity or revision mismatch')
        except (OSError, KeyError, TypeError, ValueError) as error:
            raise StoreError(f'Invalid feedback link to {task_id}/{run_id}: {error}') from error

    def _load(self, task_id):
        folder = self._folder(task_id)
        try:
            data = json.loads(self._read(folder / 'metadata.yaml'))
            if data['id'] != task_id or data['schema_version'] != 1 or data['status'] not in STATUSES:
                raise ValueError('Invalid metadata identity, schema, or status')
            for field in ('title', 'created_at', 'updated_at'):
                if not isinstance(data.get(field), str) or not data[field].strip():
                    raise ValueError(f'Missing or invalid {field}')
            if not integer(data['latest_revision']):
                raise ValueError('Invalid latest_revision')
            if digest(self._read(folder / 'request.md')) != data['request_sha256']:
                raise ValueError('Original request changed')
            if digest(self._read(folder / 'feedback.md')) != data['feedback_sha256']:
                raise ValueError('Feedback changed without its metadata update')
            revisions = data['revisions']
            if [r['revision'] for r in revisions] != list(range(1, data['latest_revision'] + 1)):
                raise ValueError('Revision history is not contiguous')
            expected = {f"v{r['revision']}.md" for r in revisions}
            if {p.name for p in (folder / 'revisions').iterdir()} != expected:
                raise ValueError('Missing or unrecorded revision; preserve it and repair metadata before continuing')
            for revision in revisions:
                workflow_metadata(revision.get('workflow'), revision.get('workflow_rationale'))
                if digest(self._read(folder / 'revisions' / f"v{revision['revision']}.md")) != revision['sha256']:
                    raise ValueError(f"Historical revision v{revision['revision']} changed")
            feedback = self._feedback(folder)
            if [f['feedback_id'] for f in feedback] != list(range(1, len(feedback) + 1)):
                raise ValueError('Feedback history is not contiguous')
            for entry in feedback:
                if entry['task_id'] != task_id:
                    raise ValueError('Feedback belongs to a different task')
                self._feedback_run(task_id, entry)
            rated = [f for f in feedback if f['rating'] is not None]
            rating = rated[-1]['rating'] if rated else None
            rating_id = rated[-1]['feedback_id'] if rated else None
            if (data['rating'], data['rating_feedback_id']) != (rating, rating_id):
                raise ValueError('Rating summary disagrees with feedback history')
            return data
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise StoreError(f'{task_id}: {error}') from error

    def _all(self):
        records = [self._load(p.name) for p in sorted(self.root.glob('TASK-*'))]
        return sorted(records, key=lambda r: (r['updated_at'], r['id']), reverse=True)

    def _index_text(self, records):
        def cell(value):
            return str(value if value is not None else 'unknown').replace('|', '\\|').replace('\n', ' ').replace('\r', ' ')
        lines = ['# Task index', '', 'Generated from task records by `python3 scripts/task_store.py reindex`.', '',
                 '| ID | Title | Target repository | Status | Latest revision | Latest explicit rating (executed revision) | Updated (UTC) |',
                 '| --- | --- | --- | --- | --- | --- | --- |']
        for record in records:
            task_id, version = record['id'], record['latest_revision']
            rating = index_ratings(record, self._feedback(self._folder(task_id)))
            values = [f'[{task_id}]({task_id}/revisions/v{version}.md)', record['title'], record.get('target_repository'),
                      record['status'], f'v{version}', rating, record['updated_at']]
            lines.append('| ' + ' | '.join(cell(value) for value in values) + ' |')
        if not records:
            lines.extend(['', '_No finalized tasks saved yet._'])
        return '\n'.join(lines) + '\n'

    def _index(self):
        expected = self._index_text(self._all())
        self._write(self.root / 'index.md', expected)
        if self._read(self.root / 'index.md') != expected:
            raise StoreError('Index read-back failed')

    def _finish(self, folder, data):
        try:
            self._write(folder / 'metadata.yaml', encoded(data))
            verified = self._load(data['id'])
            self._index()
            return verified
        except (OSError, StoreError) as error:
            raise StoreError(f"Write incomplete for {data['id']}: {error}. Inspect existing files before retrying; do not create a duplicate task.") from error

    def create(self, title, request, prompt, target_repository=None, category=None, workflow=None,
               workflow_rationale=None, origin_thread_id=None, model=None, reasoning_effort=None):
        if not title.strip() or not request.strip() or not prompt.strip():
            raise StoreError('Title, original request, and final prompt must be non-empty')
        if HANDOFF_MARKER.search(prompt):
            raise StoreError('Prompt already has a task identity. Revise the existing task or supply the new prompt body.')
        selection = workflow_metadata(workflow, workflow_rationale)
        provenance = preparation_metadata(origin_thread_id, model, reasoning_effort)
        with self._lock():
            self._all()  # Do not hide a prior incomplete write behind a new record.
            while True:
                task_id = 'TASK-' + uuid.uuid4().hex
                folder = self._folder(task_id)
                try:
                    folder.mkdir()
                    break
                except FileExistsError:
                    continue
            prompt = mark_prompt(prompt, task_id, 1)
            timestamp = now()
            data = {'schema_version': 1, 'id': task_id, 'title': title, 'created_at': timestamp,
                    'updated_at': timestamp, 'target_repository': target_repository, 'category': category,
                    'origin_thread_id': provenance['origin_thread_id'],
                    'status': 'ready', 'latest_revision': 1, 'rating': None, 'rating_feedback_id': None,
                    'request_sha256': digest(request), 'feedback_sha256': digest(FEEDBACK_HEADER),
                    'revisions': [{'revision': 1, 'created_at': timestamp, 'based_on_revision': None,
                                   'summary': 'Initial finalized task', 'feedback_ids': [], 'sha256': digest(prompt),
                                   **selection, **provenance}]}
            try:
                (folder / 'revisions').mkdir()
                self._write(folder / 'request.md', request, True)
                self._write(folder / 'revisions/v1.md', prompt, True)
                self._write(folder / 'feedback.md', FEEDBACK_HEADER, True)
                return self._finish(folder, data)
            except OSError as error:
                raise StoreError(f'Write incomplete for {task_id}: {error}. Preserve and inspect this directory before retrying.') from error

    def revise(self, task_id, prompt, summary, based_on_revision, feedback_ids=None, workflow=None,
               workflow_rationale=None, origin_thread_id=None, model=None, reasoning_effort=None):
        if not prompt.strip() or not summary.strip():
            raise StoreError('Prompt and change summary must be non-empty')
        selection = workflow_metadata(workflow, workflow_rationale)
        with self._lock():
            data = self._load(task_id)
            folder = self._folder(task_id)
            if not integer(based_on_revision) or based_on_revision > data['latest_revision']:
                raise StoreError('The base revision does not exist')
            feedback_ids = feedback_ids or []
            count = len(self._feedback(folder))
            if any(not integer(i) or i > count for i in feedback_ids):
                raise StoreError('A referenced feedback entry does not exist')
            latest = data['latest_revision']
            marker = HANDOFF_MARKER.search(prompt)
            if marker:
                if marker[1] != task_id or int(marker[2]) > latest:
                    raise StoreError('The supplied prompt marker conflicts with this task or its saved revisions')
                prompt = prompt[:marker.start()]
                if not prompt.strip():
                    raise StoreError('Supply the prompt body along with the marker')
            current = self._read(folder / 'revisions' / f'v{latest}.md')
            if (current == prompt or current == mark_prompt(prompt, task_id, latest)
                    or marker and current.rstrip('\n') == prompt.rstrip('\n')):
                # A retry may follow a successful metadata write and a failed index write.
                self._index()
                return data
            version = latest + 1
            prompt = mark_prompt(prompt, task_id, version)
            provenance = preparation_metadata(origin_thread_id, model, reasoning_effort)
            timestamp = now()
            data['revisions'].append({'revision': version, 'created_at': timestamp,
                                      'based_on_revision': based_on_revision, 'summary': summary,
                                      'feedback_ids': feedback_ids, 'sha256': digest(prompt), **selection, **provenance})
            data.update(latest_revision=version, updated_at=timestamp, status='ready')
            try:
                self._write(folder / 'revisions' / f'v{version}.md', prompt, True)
                return self._finish(folder, data)
            except OSError as error:
                raise StoreError(f'Write incomplete for {task_id} v{version}: {error}. Preserve existing revisions.') from error

    def _feedback_payload(self, payload, data):
        defaults = {'executed_revision': None, 'rating': None, 'rating_scope': 'unknown', 'outcome': 'unknown',
                    'problems': [], 'successful_aspects': [], 'additional_iterations': None,
                    'comments': '', 'root_causes': [], 'proposed_improvements': []}
        if not isinstance(payload, dict) or set(payload) - set(defaults) - {'prompt_rating', 'implementation_rating', 'execution', 'execution_id'}:
            raise StoreError('Feedback has unknown fields or is not an object')
        result = dict(defaults, **payload)
        rating = result['rating']
        for field in ('rating', 'prompt_rating', 'implementation_rating'):
            score = result.get(field)
            if score is not None and (not integer(score) or score > 5):
                raise StoreError(f'{field} must be an explicitly supplied integer from 1 to 5, or null')
        if rating is not None and result['rating_scope'] in RATING_SCOPES:
            scoped = result.get(result['rating_scope'] + '_rating')
            if scoped is not None and rating != scoped:
                raise StoreError('Conflicting ratings for the same scope')
        execution = result.get('execution', {})
        if execution is None:
            execution = {}
        validate_execution(execution)
        revision = result['executed_revision']
        if revision is not None and (not integer(revision) or revision > data['latest_revision']):
            raise StoreError('Executed revision must exist or remain null')
        self._feedback_run(data['id'], result)
        iterations = result['additional_iterations']
        if iterations is not None and not integer(iterations, 0):
            raise StoreError('Additional iterations must be a non-negative integer or null')
        if result['outcome'] not in ('succeeded', 'partial', 'failed', 'unknown'):
            raise StoreError('Unsupported implementation outcome')
        if result['rating_scope'] not in ('prompt', 'implementation', 'overall', 'unknown'):
            raise StoreError('Unsupported rating scope')
        for field in ('problems', 'successful_aspects', 'proposed_improvements'):
            if not isinstance(result[field], list) or any(not isinstance(v, str) for v in result[field]):
                raise StoreError(f'{field} must be a list of strings')
        if not isinstance(result['comments'], str) or not isinstance(result['root_causes'], list):
            raise StoreError('Invalid comments or root causes')
        for cause in result['root_causes']:
            if (not isinstance(cause, dict) or cause.get('category') not in CAUSES
                    or cause.get('certainty') not in ('supported', 'hypothesis', 'unknown')
                    or not isinstance(cause.get('evidence'), str) or not cause['evidence'].strip()):
                raise StoreError('Root causes require a supported category, certainty, and evidence/limitation')
        if not any((revision, rating, result.get('prompt_rating'), result.get('implementation_rating'),
                    any(value is not None for value in execution.values()), iterations is not None, result['outcome'] != 'unknown',
                    result['comments'].strip(), result['root_causes'],
                    any(v.strip() for field in ('problems', 'successful_aspects', 'proposed_improvements')
                        for v in result[field]))):
            raise StoreError('Feedback needs at least one reported fact or observation')
        return result

    def _recover_feedback(self, task_id):
        """Finish a journaled judge feedback append while holding the store lock."""
        folder = self._folder(task_id)
        journal = self._path(folder / '.pending-judge-feedback.json')
        if not journal.exists():
            return
        intent = json.loads(self._read(journal))
        metadata_path = folder / 'metadata.yaml'
        current_metadata = self._read(metadata_path)
        history_hash = digest(self._read(folder / 'feedback.md'))
        old_hash, new_hash = intent['before_feedback'], intent['after_feedback']
        if history_hash == new_hash:
            metadata = json.loads(current_metadata)
            if metadata['feedback_sha256'] != new_hash:
                if digest(current_metadata) != intent['before_metadata']:
                    raise StoreError('Task metadata changed during a pending feedback write')
                entry = self._feedback(folder)[-1]
                if (entry.get('source_evaluation'), entry.get('execution_id'), entry['feedback_id']) != (
                        intent['evaluation'], intent['run'], intent['feedback_id']):
                    raise StoreError('Pending feedback identity mismatch')
                self._finish_feedback(folder, metadata, entry, new_hash)
            else:
                self._load(task_id)
                self._index()
        elif history_hash != old_hash or digest(current_metadata) != intent['before_metadata']:
            raise StoreError('Feedback history disagrees with the pending write; preserve it for inspection')
        journal.unlink()

    def _finish_feedback(self, folder, data, entry, checksum):
        data.update(updated_at=entry['timestamp'], status='feedback_received', feedback_sha256=checksum)
        if entry['rating'] is not None:
            data.update(rating=entry['rating'], rating_feedback_id=entry['feedback_id'])
        return self._finish(folder, data)

    def feedback(self, task_id, payload):
        with self._lock():
            return self._feedback_locked(task_id, payload)

    def _feedback_locked(self, task_id, payload, *, source_evaluation=None):
        if __package__:
            from .judge_import import contains_sensitive
        else:
            from judge_import import contains_sensitive
        if isinstance(payload, dict) and 'execution_id' in payload and contains_sensitive(payload):
            raise StoreError('Sensitive input detected. Redact and review before saving feedback.')
        self._recover_feedback(task_id)
        data = self._load(task_id)
        entry = self._feedback_payload(payload, data)
        folder = self._folder(task_id)
        previous_entries = self._feedback(folder)
        if source_evaluation is not None:
            if 'execution_id' not in entry or not re.fullmatch(r'EVAL-[0-9]{3,}', source_evaluation):
                raise StoreError('Judge feedback needs an exact run and evaluation')
            entry['source_evaluation'] = source_evaluation
            for existing in previous_entries:
                if (existing.get('execution_id'), existing.get('source_evaluation')) == (
                        entry['execution_id'], source_evaluation):
                    saved = {k: v for k, v in existing.items() if k not in ('timestamp', 'task_id', 'feedback_id')}
                    if saved != entry:
                        raise StoreError('Different feedback was already saved for this evaluation')
                    return data
        feedback_id = len(previous_entries) + 1
        timestamp = now()
        entry = dict(feedback_id=feedback_id, timestamp=timestamp, task_id=task_id, **entry)
        addition = f'\n## Feedback {feedback_id} — {timestamp}\n\n```yaml\n{encoded(entry)}```\n'
        path = folder / 'feedback.md'
        history = self._read(path) + addition
        after_hash = digest(history)
        journal = folder / '.pending-judge-feedback.json'
        if source_evaluation is not None:
            intent = {'before_feedback': data['feedback_sha256'], 'after_feedback': after_hash,
                      'before_metadata': digest(self._read(folder / 'metadata.yaml')),
                      'run': entry['execution_id'], 'evaluation': source_evaluation, 'feedback_id': feedback_id}
            self._write(journal, encoded(intent))
        try:
            # Atomic replacement preserves the earlier bytes even if the append is interrupted.
            self._write(path, history)
            result = self._finish_feedback(folder, data, entry, after_hash)
            if source_evaluation is not None:
                journal.unlink()
            return result
        except OSError as error:
            raise StoreError(f'Write incomplete for {task_id}, feedback {feedback_id}: {error}. Inspect before retrying.') from error

    def update(self, task_id, **changes):
        if set(changes) - {'status', 'title', 'target_repository', 'category'}:
            raise StoreError('Only current task metadata can be updated')
        if 'status' in changes and changes['status'] not in STATUSES:
            raise StoreError('Unsupported task status')
        if 'title' in changes and (not isinstance(changes['title'], str) or not changes['title'].strip()):
            raise StoreError('Title cannot be empty')
        with self._lock():
            data = self._load(task_id)
            if changes.get('status') == 'feedback_received' and not self._feedback(self._folder(task_id)):
                raise StoreError('Record feedback before setting feedback_received')
            data.update(changes, updated_at=now())
            return self._finish(self._folder(task_id), data)

    def set_status(self, task_id, status):
        return self.update(task_id, status=status)

    def show(self, task_id, revision=None):
        with self._lock():
            data = self._load(task_id)
            revision = data['latest_revision'] if revision is None else revision
            if not integer(revision) or revision > data['latest_revision']:
                raise StoreError('Requested revision does not exist')
            folder = self._folder(task_id)
            prompt_path = folder / 'revisions' / f'v{revision}.md'
            prompt = self._read(prompt_path)
            # Old revision files stay byte-for-byte intact when handed off again.
            marker = HANDOFF_MARKER.search(prompt)
            handoff_prompt = prompt if marker and marker.groups() == (task_id, str(revision)) else mark_prompt(
                prompt, task_id, revision)
            return {'metadata': data, 'selected_revision': revision, 'request': self._read(folder / 'request.md'),
                    'prompt': prompt, 'handoff_prompt': handoff_prompt, 'prompt_path': str(prompt_path),
                    'feedback': self._feedback(folder)}

    def list(self, search=None, below=None, multiple_iterations=False, without_feedback=False, limit=None, latest_without_feedback=False, rating_scope=None):
        if rating_scope is not None and (rating_scope not in RATING_SCOPES or below is None):
            raise StoreError('A scoped rating filter requires prompt or implementation and --below')
        with self._lock():
            results = []
            for data in self._all():
                folder = self._folder(data['id'])
                feedback = self._feedback(folder)
                if search and search.casefold() not in (data['title'] + '\n' + self._read(folder / 'request.md')).casefold():
                    continue
                if below is not None:
                    score = data['rating'] if rating_scope is None else scoped_rating(feedback, rating_scope)[0]
                    if score is None or score >= below:
                        continue
                if multiple_iterations and not any((f['additional_iterations'] or 0) >= 1 for f in feedback):
                    continue
                if without_feedback and feedback:
                    continue
                if latest_without_feedback and any(f['executed_revision'] == data['latest_revision'] for f in feedback):
                    continue
                results.append(data)
            return results if limit is None else results[:limit]

    def reindex(self):
        with self._lock():
            self._index()

    def check(self):
        with self._lock():
            errors = []
            for folder in sorted(self.root.glob('TASK-*')):
                try:
                    self._load(folder.name)
                except StoreError as error:
                    errors.append(str(error))
            if not errors:
                expected = self._index_text(self._all())
                if not (self.root / 'index.md').exists() or self._read(self.root / 'index.md') != expected:
                    errors.append('Task index is missing or stale; run reindex')
            return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1] / 'tasks', help='Task directory; override for isolated evaluations')
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('create', help='Save a finalized task with a unique ID')
    create.add_argument('--title', required=True)
    create.add_argument('--request', type=Path, required=True)
    create.add_argument('--prompt', type=Path, required=True)
    create.add_argument('--target-repository')
    create.add_argument('--category')
    revise = commands.add_parser('revise', help='Append an immutable prompt revision')
    revise.add_argument('id')
    revise.add_argument('--prompt', type=Path, required=True)
    revise.add_argument('--summary', required=True)
    revise.add_argument('--based-on', type=int, required=True)
    revise.add_argument('--feedback-id', type=int, action='append', default=[])
    for command in (create, revise):
        command.add_argument('--workflow', choices=WORKFLOWS)
        command.add_argument('--workflow-rationale')
        command.add_argument('--origin-thread', help='Task Architect chat UUID or deep link; defaults to CODEX_THREAD_ID')
        command.add_argument('--model', help='Actual preparation model, when known')
        command.add_argument('--reasoning-effort', help='Actual preparation reasoning effort, when known')
    feedback = commands.add_parser('feedback', help='Append feedback from a JSON object; unknown fields stay unknown')
    feedback.add_argument('id')
    feedback.add_argument('--file', type=Path, required=True)
    show = commands.add_parser('show', help='Read request, selected prompt, metadata, and feedback')
    show.add_argument('id')
    show.add_argument('--revision', type=int)
    listing = commands.add_parser('list', help='List tasks newest-updated first; search title and original request')
    listing.add_argument('--search')
    listing.add_argument('--below', type=int, choices=range(1, 6))
    listing.add_argument('--rating-scope', choices=RATING_SCOPES, help='Select the rated dimension for --below')
    listing.add_argument('--multiple-iterations', action='store_true')
    listing.add_argument('--without-feedback', action='store_true')
    listing.add_argument('--latest-without-feedback', action='store_true')
    listing.add_argument('--limit', type=int)
    update = commands.add_parser('update', help='Update explicitly supplied current metadata')
    update.add_argument('id')
    update.add_argument('--status', choices=STATUSES)
    update.add_argument('--title')
    update.add_argument('--target-repository')
    update.add_argument('--category')
    commands.add_parser('reindex', help='Rebuild index from verified records')
    commands.add_parser('check', help='Check records, history hashes, and index without altering records')
    args = parser.parse_args()
    store = Store(args.root)
    try:
        if args.command == 'create':
            result = store.create(args.title, args.request.read_text(encoding='utf-8'), args.prompt.read_text(encoding='utf-8'),
                                  args.target_repository, args.category, args.workflow, args.workflow_rationale,
                                  args.origin_thread, args.model, args.reasoning_effort)
        elif args.command == 'revise':
            result = store.revise(args.id, args.prompt.read_text(encoding='utf-8'), args.summary, args.based_on,
                                  args.feedback_id, args.workflow, args.workflow_rationale,
                                  args.origin_thread, args.model, args.reasoning_effort)
        elif args.command == 'feedback':
            result = store.feedback(args.id, json.loads(args.file.read_text(encoding='utf-8')))
        elif args.command == 'show':
            result = store.show(args.id, args.revision)
        elif args.command == 'list':
            if args.limit is not None and args.limit < 1:
                raise StoreError('Limit must be positive')
            result = store.list(args.search, args.below, args.multiple_iterations, args.without_feedback,
                                args.limit, args.latest_without_feedback, args.rating_scope)
        elif args.command == 'update':
            changes = {k: getattr(args, k) for k in ('status', 'title', 'target_repository', 'category') if getattr(args, k) is not None}
            if not changes:
                raise StoreError('Supply at least one metadata update')
            result = store.update(args.id, **changes)
        elif args.command == 'reindex':
            store.reindex()
            result = {'index': str(store.root / 'index.md')}
        else:
            errors = store.check()
            result = {'ok': not errors, 'errors': errors}
            print(encoded(result), end='')
            return 1 if errors else 0
        print(encoded(result), end='')
        return 0
    except (StoreError, OSError, ValueError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
