"""Read-only historical statistics for verified Task Architect records (Python 3.9+)."""
from collections import Counter, defaultdict
import json
import re

if __package__:
    from .judge_store import DIMENSIONS, stamp
    from .task_store import StoreError, scoped_rating
else:
    from judge_store import DIMENSIONS, stamp
    from task_store import StoreError, scoped_rating


GROUPS = ('category', 'target_repository', 'model', 'model_family', 'reasoning_effort',
          'skills_used', 'plugins_used', 'superpowers', 'development_workflow', 'selected_workflow',
          'preparation_config', 'judge_config', 'prompt_template_version', 'preparation_model',
          'preparation_effort', 'rubric', 'judge_model', 'judge_effort')
EVENT_COUNTS = ('corrective_iteration', 'requirement_change', 'requirement_clarification',
                'scope_extension', 'preference_change', 'environment_tooling_failure')


def rate(values):
    known = [v for v in values if type(v) is bool]
    return {'numerator': sum(known), 'denominator': len(known), 'unknown': len(values) - len(known),
            'rate': sum(known) / len(known) if known else None}


def numbers(values):
    known = [v for v in values if type(v) is int]
    na = values.count('not_applicable')
    return {'n': len(known), 'unknown': len(values) - len(known) - na, 'not_applicable': na,
            'sum': sum(known) if known else None, 'mean': sum(known) / len(known) if known else None}


def latest_report(entries, field):
    for entry in reversed(entries):
        value = (entry.get('execution') or {}).get(field)
        if value is not None:
            return value, entry['feedback_id']
    return None, None


def execution_context(run, task, revision, pre, entries):
    def actual(field):
        reported, _ = latest_report(entries, field)
        value = run.get(field)
        return reported if value is None else value

    def version(config):
        if config:
            return {k: config.get(k) for k in ('commit_sha', 'instructions_dirty', 'configuration_sha256')}

    context = {f: actual(f) for f in ('target_repository', 'model', 'reasoning_effort', 'skills_used',
                                       'plugins_used', 'development_workflow')}
    if context['target_repository'] is None:
        context['target_repository'] = task.get('target_repository')
    model_words = re.findall(r'[a-z]+', (context['model'] or '').casefold())
    family = [name for name in ('astra', 'sol') if name in model_words]
    config = revision.get('architect_config') or {}
    context.update(category=task.get('category'), selected_workflow=revision.get('workflow'),
                   model_family=family[0] if len(family) == 1 else context['model'],
                   preparation_config=version(config), prompt_template_version=config.get('prompt_template_version'),
                   preparation_model=config.get('model'), preparation_effort=config.get('reasoning_effort'),
                   judge_config=version(pre.get('architect_config')), judge_model=pre.get('judge', {}).get('model'),
                   judge_effort=pre.get('judge', {}).get('reasoning_effort'),
                   rubric={'version': pre['rubric_version'], 'sha256': pre['rubric_sha256']} if pre else None)
    used = [context[field] for field in ('skills_used', 'plugins_used')]
    for field in ('skills_used', 'plugins_used'):
        if isinstance(context[field], list):
            context[field] = sorted(set(context[field]))
    present = any('superpowers' in re.findall(r'[a-z]+', name.casefold())
                  for names in used if isinstance(names, list) for name in names)
    context['superpowers'] = True if present else (False if all(isinstance(v, list) for v in used) else None)
    return context


def feedback_facts(entries):
    ratings = {}
    for scope in ('prompt', 'implementation'):
        value, entry = scoped_rating(entries, scope)
        ratings[scope] = value
        ratings[scope + '_feedback_id'] = entry['feedback_id'] if entry else None
    acceptance, source = latest_report(entries, 'user_accepted')
    extra = next((e['additional_iterations'] for e in reversed(entries) if e['additional_iterations'] is not None), None)
    return dict(ratings, acceptance=acceptance, acceptance_feedback_id=source, additional_iterations=extra)


def decisions(events, entries, final, coverage):
    reported, source = latest_report(entries, 'user_accepted')
    decisions = [(i, e['decision']) for i, e in enumerate(events)
                 if e['kind'] == 'user_acceptance' and type(e.get('decision')) is bool]
    observed = decisions[-1][1] if decisions else None
    decision = reported if reported is not None else observed
    conflict = type(reported) is bool and observed is not None and reported != observed
    if conflict:
        report = next(e for e in entries if e['feedback_id'] == source)
        # A newer interview/report can update acceptance. For older feedback and an amended
        # transcript, reporting time alone need not establish the order of the two decisions.
        if (report.get('source_evaluation') != final['evaluation_id']
                and stamp(report['timestamp']) < stamp(final['created_at'])):
            decision = None
    first = None
    if coverage == 'complete':
        for event in events:
            if event['kind'] == 'corrective_iteration':
                first = False
                break
            if event['kind'] == 'user_acceptance' and type(event.get('decision')) is bool:
                first = event['decision']
                break
    return {'acceptance': decision, 'acceptance_event_index': decisions[-1][0] if decisions else None,
            'trajectory_acceptance': observed, 'acceptance_sources_disagree': conflict,
            'first_trajectory_decision': first}


def run_row(task, history, entries):
    run, batches, evaluations = history
    revision = task['revisions'][run['executed_revision'] - 1]
    finals = [(pre, final) for pre, final in evaluations.values() if final is not None]
    pre, final = finals[-1] if finals else ({}, {})
    assessment = final.get('assessment', {})
    trajectory = assessment.get('trajectory') or {}
    events = trajectory.get('events', [])
    counts = Counter(event['kind'] for event in events)
    facts = feedback_facts(entries)
    snapshot = batches[:len(final.get('evidence_batches', []))]
    findings = []
    for i, finding in enumerate(assessment.get('findings', [])):
        findings.append({'source': 'judge', 'index': i, 'attribution': finding['attribution'],
                         'certainty': finding['certainty'], 'observation': finding['observation'],
                         'evidence': finding['evidence']})
    for entry in entries:
        for i, cause in enumerate(entry['root_causes']):
            findings.append({'source': 'human', 'feedback_id': entry['feedback_id'], 'index': i,
                             'attribution': [cause['category']], 'certainty': cause['certainty'],
                             'observation': cause['evidence']})
    accepted_at = next((f['created_at'] for _, f in finals if any(
        e.get('decision') is True for e in f['assessment'].get('trajectory', {}).get('events', []))), None)
    return {'task_id': task['id'], 'execution_id': run['execution_id'], 'revision': run['executed_revision'],
            'evaluation_id': final.get('evaluation_id'), 'evaluation_count': len(evaluations),
            'final_count': len(finals), 'started_at': run.get('started_at'), 'finished_at': run.get('finished_at'),
            'acceptance_first_recorded_at': accepted_at,
            'context': execution_context(run, task, revision, pre, entries),
            'human': facts, 'feedback_ids': [entry['feedback_id'] for entry in entries],
            **decisions(events, entries, final, trajectory.get('coverage')),
            'judge_preliminary': {k: v['score'] for k, v in pre.get('assessment', {}).get('dimensions', {}).items()},
            'judge_final': {k: v['score'] for k, v in assessment.get('dimensions', {}).items()},
            'ratings_visible': pre.get('judge', {}).get('ratings_visible'),
            'trajectory_coverage': trajectory.get('coverage', 'unknown'), 'observed_events': dict(counts),
            'evidence_kinds': dict(Counter(item['kind'] for batch in snapshot for item in batch['items'])),
            'limitations': assessment.get('limitations', []) + [s for b in snapshot for s in b['limitations']],
            'findings': findings, 'recommendations': assessment.get('recommendations', [])}


def first_run(rows):
    # Sequential RUN IDs record registration order. A historical import can register older work later.
    if len(rows) == 1:
        return rows[0]
    if not rows or any(not row['started_at'] for row in rows):
        return None
    times = [stamp(row['started_at']) for row in rows]
    earliest = min(times)
    return rows[times.index(earliest)] if times.count(earliest) == 1 else None


def first_pass(row):
    if row is None:
        return None
    if row['first_trajectory_decision'] is not None:
        return row['first_trajectory_decision']
    if type(row['acceptance']) is bool and (row['trajectory_coverage'] == 'complete'
                                            or row['human']['additional_iterations'] == 0):
        if not row['observed_events'].get('corrective_iteration', 0):
            return row['acceptance']
    return None


def completion(task, rows, feedback, bindings):
    # Prefer execution time over the later date a user reported the same completion.
    candidates = [(stamp(r['finished_at']), 'execution.finished_at', r['execution_id'])
                  for r in rows if r['finished_at']]
    finished = {r['execution_id'] for r in rows if r['finished_at']}
    reported = {}
    for entry in feedback:
        accepted = (entry.get('execution') or {}).get('user_accepted')
        if accepted is not True and entry['outcome'] not in ('succeeded', 'failed'):
            continue
        run_id = bindings.get(entry['feedback_id'])
        key = run_id, entry['executed_revision']
        if run_id in finished or key in reported:
            continue
        reported[key] = (stamp(entry['timestamp']), 'terminal_feedback_reported_at', str(entry['feedback_id']))
    for row in rows:
        if row['acceptance_first_recorded_at'] and row['execution_id'] not in finished:
            key = row['execution_id'], row['revision']
            observed = stamp(row['acceptance_first_recorded_at']), 'acceptance_recorded_in_final', row['execution_id']
            reported[key] = min(reported.get(key, observed), observed)
    candidates.extend(reported.values())
    if not candidates and task['status'] == 'implemented':
        candidates.append((stamp(task['updated_at']), 'implemented_status_updated_at', task['id']))
    if candidates:
        time, basis, record_id = max(candidates)
        return {'time': time.isoformat(), 'basis': basis, 'record_id': record_id}
    return None


def task_data(store, task_id):
    task, folder, feedback = store._task(task_id)
    histories = [store._history(task, folder, key, feedback) for key in store._directories(folder, 'RUN')]
    bindings = {e['feedback_id']: e['execution_id'] for e in feedback if e.get('execution_id')}
    for run, _, evaluations in histories:
        for _, final in evaluations.values():
            for fid in (final or {}).get('confirmed_legacy_feedback_ids', []):
                if bindings.setdefault(fid, run['execution_id']) != run['execution_id']:
                    raise StoreError(f'{task_id}/FB-{fid} linked to multiple executions')
    linked = defaultdict(list)
    for entry in feedback:
        linked[bindings.get(entry['feedback_id'])].append(entry)
    rows = [run_row(task, history, linked[history[0]['execution_id']]) for history in histories]
    legacy = []
    for entry in linked[None]:
        revision_id = entry['executed_revision']
        revision = task['revisions'][revision_id - 1] if revision_id else {}
        legacy.append(dict(entry, context=execution_context({}, task, revision, {}, [entry])))
    return {'task_id': task_id, 'rows': rows, 'legacy': legacy,
            'completion': completion(task, rows, feedback, bindings)}


def run_metrics(rows):
    result = {'executions': len(rows), 'tasks_with_executions': len({r['task_id'] for r in rows}),
              'evaluations': sum(r['evaluation_count'] for r in rows),
              'final_evaluations': sum(r['final_count'] for r in rows),
              'executions_with_final': sum(bool(r['evaluation_id']) for r in rows),
              'user_acceptance': rate([r['acceptance'] for r in rows]),
              'executions_with_conflicting_acceptance_sources': sum(r['acceptance_sources_disagree'] for r in rows),
              'trajectory_coverage': dict(Counter(r['trajectory_coverage'] for r in rows)),
              'reported_additional_iterations': numbers([r['human']['additional_iterations'] for r in rows]),
              'judge_final_scores': {}, 'human_scores': {}, 'judge_human_disagreement': {},
              'events': {}, 'documented_causes_by_execution': {}}
    for kind in EVENT_COUNTS:
        known = [r['observed_events'].get(kind, 0) if r['trajectory_coverage'] == 'complete' else None for r in rows]
        result['events'][kind] = dict(numbers(known), observed_in_partial=sum(
            r['observed_events'].get(kind, 0) for r in rows if r['trajectory_coverage'] != 'complete'))
    for dim in DIMENSIONS:
        result['judge_final_scores'][dim] = numbers([r['judge_final'].get(dim) for r in rows])
    for scope in ('prompt', 'implementation'):
        result['human_scores'][scope] = numbers([r['human'][scope] for r in rows])
        pairs = [(r['human'][scope], r['judge_preliminary'].get(scope + '_quality')) for r in rows]
        result['judge_human_disagreement'][scope] = rate([
            a != b if type(a) is int and type(b) is int else None for a, b in pairs])
    result['preliminary_ratings_visibility'] = {
        label: sum(r['ratings_visible'] is value for r in rows if r['evaluation_id'])
        for label, value in [('visible', True), ('hidden', False), ('unknown', None)]}
    for certainty in ('supported', 'hypothesis', 'unknown'):
        counts = Counter()
        for row in rows:
            counts.update({c for f in row['findings'] if f['certainty'] == certainty for c in f['attribution']})
        result['documented_causes_by_execution'][certainty] = dict(sorted(counts.items()))
    result['executions_with_evidence_kind'] = dict(Counter(k for r in rows for k in r['evidence_kinds']))
    return result


def legacy_summary(entries, details):
    result = {'events': len(entries), 'tasks': len({e['task_id'] for e in entries}),
              'human_scores_by_event': {s: numbers([scoped_rating([e], s)[0] for e in entries])
                                        for s in ('prompt', 'implementation')},
              'reported_acceptance_by_event': rate([(e.get('execution') or {}).get('user_accepted') for e in entries]),
              'reported_additional_iterations_by_event': numbers([e['additional_iterations'] for e in entries])}
    if details:
        result['records'] = [{k: e.get(k) for k in ('task_id', 'feedback_id', 'executed_revision', 'rating',
                              'rating_scope', 'outcome', 'problems', 'successful_aspects', 'root_causes',
                              'proposed_improvements')} | {'human': feedback_facts([e])} for e in entries]
    return result


def history(store, task_ids=(), evaluated=False, last_completed=None, groups=(), details=False):
    if last_completed is not None and (type(last_completed) is not int or last_completed < 1 or evaluated):
        raise StoreError('Select a positive --last-completed count or use --evaluated')
    # Normal store writers create/remove .write-lock under the root. Use the root change timestamp
    # to reject overlapping transactions, including a writer which completed while records were read.
    # This keeps analysis usable on a read-only mount and leaves even an absent store untouched.
    root = store._path(store.root)
    def generation():
        if store._path(root / '.write-lock').exists():
            raise StoreError('Task store is busy; retry the read-only report once the transaction finishes')
        return root.stat().st_mtime_ns if root.exists() else None
    before = generation()
    ids = list(dict.fromkeys(task_ids)) if task_ids else sorted(p.name for p in root.glob('TASK-*'))
    tasks = [task_data(store, task_id) for task_id in ids]
    if before != generation():
        raise StoreError('Task store changed during analysis; retry to select one stable snapshot')
    if evaluated:
        tasks = [t for t in tasks if any(r['evaluation_id'] for r in t['rows'])]
    if last_completed is not None:
        tasks = sorted((t for t in tasks if t['completion']),
                       key=lambda t: (stamp(t['completion']['time']), t['task_id']), reverse=True)[:last_completed]
    rows = [r for task in tasks for r in task['rows']]
    firsts = [first_run(t['rows']) for t in tasks]
    first_keys = {(r['task_id'], r['execution_id']) for r in firsts if r}
    legacy = [e for t in tasks for e in t['legacy']]
    result = {'tasks': len(tasks), 'tasks_without_executions': sum(not t['rows'] for t in tasks),
              'selection': [{'task_id': t['task_id'], 'completion': t['completion']} for t in tasks],
              'metrics': run_metrics(rows),
              'first_recorded_execution_acceptance': rate([r['acceptance'] if r else None for r in firsts]),
              'first_attempt_acceptance': rate([first_pass(r) for r in firsts]),
              'tasks_with_unknown_first_execution': sum(bool(t['rows']) and r is None for t, r in zip(tasks, firsts)),
              'unlinked_feedback': legacy_summary(legacy, details),
              'groups': {}}
    for field in dict.fromkeys(groups):
        if field not in GROUPS:
            raise StoreError(f'Unsupported grouping: {field}')
        buckets = defaultdict(list)
        feedback_buckets = defaultdict(list)
        for records, target in ((rows, buckets), (legacy, feedback_buckets)):
            for row in records:
                key = json.dumps(row['context'][field], sort_keys=True, ensure_ascii=False)
                target[key].append(row)
        result['groups'][field] = []
        for key in sorted(buckets.keys() | feedback_buckets.keys()):
            sample = buckets[key]
            first = [r for r in sample if (r['task_id'], r['execution_id']) in first_keys]
            result['groups'][field].append({
                'value': json.loads(key), 'metrics': run_metrics(sample),
                'first_attempt_acceptance': rate([first_pass(r) for r in first]),
                'unlinked_feedback': legacy_summary(feedback_buckets[key], False)})
    if details:
        result['executions'] = rows
    return result
