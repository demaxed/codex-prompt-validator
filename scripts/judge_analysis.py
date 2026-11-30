#!/usr/bin/env python3
"""Read-only comparisons and human calibration from verified local judge records."""
import argparse
from collections import Counter
from pathlib import Path
import sys

if __package__:
    from .judge_store import JudgeStore
    from .task_analytics import GROUPS, history
    from .task_store import StoreError, encoded, scoped_rating
else:
    from judge_store import JudgeStore
    from task_analytics import GROUPS, history
    from task_store import StoreError, encoded, scoped_rating


CONDITIONS = ('executed_revision', 'target_repository', 'base_commit', 'development_workflow', 'model',
              'reasoning_effort', 'skills_used', 'plugins_used', 'verification_artifacts')


def last_report(entries, field):
    for entry in reversed(entries):
        value = (entry.get('execution') or {}).get(field)
        if value is not None and value != 'not_applicable':
            return {'value': value, 'feedback_id': entry['feedback_id']}
    return {'value': None, 'feedback_id': None}


def paired_rating(preliminary, final, entries, scope):
    human, entry = scoped_rating(entries, scope)
    dimension = scope + '_quality'
    initial = preliminary['dimensions'][dimension]['score']
    relation = 'unpaired'
    if type(initial) is int and human is not None:
        relation = 'agree' if initial == human else 'disagree'
    return {'judge_preliminary': initial, 'judge_final': final['dimensions'][dimension]['score'],
            'human': human, 'feedback_id': entry['feedback_id'] if entry else None, 'relation': relation}


def assess_run(view, feedback=None):
    pre = view['preliminary']
    final = view['final']['assessment']
    entries = sorted(view['feedback'] if feedback is None else feedback, key=lambda entry: entry['feedback_id'])
    run = view['run']
    # Keep the user's reported experience and decision paired with the technical evidence.
    # Only explicit ratings on the same dimension admit a numeric agreement comparison.
    return {
        'task_id': run['task_id'], 'revision': run['executed_revision'], 'execution_id': run['execution_id'],
        'evaluation_id': pre['evaluation_id'], 'rubric_version': pre['rubric_version'],
        'rubric_sha256': pre['rubric_sha256'], 'ratings_visible': pre['judge']['ratings_visible'],
        'execution_context': {key: run.get(key) for key in CONDITIONS},
        'final_feedback_ids': view['final']['feedback_ids'],
        'compared_feedback_ids': [entry['feedback_id'] for entry in entries],
        'prompt': paired_rating(pre['assessment'], final, entries, 'prompt'),
        'implementation': paired_rating(pre['assessment'], final, entries, 'implementation'),
        'satisfaction': last_report(entries, 'user_satisfaction'), 'acceptance': last_report(entries, 'user_accepted'),
        'critical_checks': [{'criterion': check['criterion'], 'result': check['result'],
                             'evidence': check['evidence']} for check in final['acceptance'] if check['critical']],
        'supported_causes': sorted({cause for finding in final['findings'] if finding['certainty'] == 'supported'
                                    for cause in finding['attribution']}),
    }


def critical_outcome(checks):
    if any(c['result'] == 'fail' for c in checks):
        return 'failed_critical'
    if checks and all(c['result'] == 'pass' for c in checks):
        return 'passed_critical'
    return 'inconclusive'


def satisfaction_group(value):
    if value is None:
        return 'unknown'
    label = value.strip().casefold()
    if label in ('satisfied', 'mixed', 'dissatisfied'):
        return label
    return 'free_text'


def calibrate(store, task_ids):
    rows = []
    attempts = 0
    without_runs = 0
    for task_id in dict.fromkeys(task_ids):
        runs = store.list_runs(task_id)
        without_runs += int(not runs)
        if not runs:
            continue
        task = store.show(task_id)
        for run in runs:
            attempts += 1
            finals = [e for e in run['evaluations'] if e['status'] == 'final']
            if finals:
                latest = max(finals, key=lambda e: int(e['evaluation_id'].split('-')[1]))
                view = store.show_run(task_id, run['execution_id'], latest['evaluation_id'])
                linked = {entry['feedback_id']: entry for entry in view['feedback']}
                linked.update({entry['feedback_id']: entry for entry in task['feedback']
                               if entry.get('execution_id') == run['execution_id']})
                row = assess_run(view, linked.values())
                row['category'] = task['metadata'].get('category')
                rows.append(row)
    per_rubric = {}
    for row in rows:
        key = row['rubric_sha256']
        if key not in per_rubric:
            per_rubric[key] = {'version': row['rubric_version'], 'runs': 0, 'prompt': Counter(),
                               'implementation': Counter(), 'supported_causes_by_run': Counter(),
                               'reported_satisfaction': 0, 'known_acceptance': 0,
                               'acceptance_by_critical_results': Counter(), 'satisfaction_by_critical_results': Counter()}
        group = per_rubric[key]
        group['runs'] += 1
        for dim in ('prompt', 'implementation'):
            group[dim][row[dim]['relation']] += 1
        group['reported_satisfaction'] += int(row['satisfaction']['value'] is not None)
        group['known_acceptance'] += int(type(row['acceptance']['value']) is bool)
        decision = {True: 'accepted', False: 'declined'}.get(row['acceptance']['value'], 'unknown')
        outcome = critical_outcome(row['critical_checks'])
        group['acceptance_by_critical_results'][decision + '/' + outcome] += 1
        experience = satisfaction_group(row['satisfaction']['value'])
        group['satisfaction_by_critical_results'][experience + '/' + outcome] += 1
        group['supported_causes_by_run'].update(row['supported_causes'])
    return {'tasks': len(set(task_ids)), 'tasks_without_runs': without_runs, 'attempts': attempts,
            'without_final': attempts - len(rows), 'finalized_attempts': len(rows), 'by_rubric': per_rubric,
            'attempts_with_assessments': rows}


def compare(store, task_id, selections):
    sides = []
    for selection in selections:
        ids = selection.split('/')
        if len(ids) != 2:
            raise StoreError('Select RUN-NNN/EVAL-NNN on each side')
        view = store.show_run(task_id, *ids)
        if view['final'] is None:
            raise StoreError(f'{selection} has only a preliminary assessment')
        final = view['final']['assessment']
        sides.append({'run': view['run'], 'calibration': assess_run(view), 'dimensions': final['dimensions'],
                      'acceptance': final['acceptance'], 'coverage': final['coverage'],
                      'limitations': final['limitations']})
    left, right = sides
    comparable = {}
    for key in CONDITIONS:
        values = [side['run'].get(key) for side in sides]
        comparable[key] = 'unknown' if None in values else ('matched' if values[0] == values[1] else 'different')
    comparable['rubric'] = ('matched' if left['calibration']['rubric_sha256'] == right['calibration']['rubric_sha256']
                            else 'different')
    checks = [{c['criterion']: c['result'] for c in side['acceptance']} for side in sides]
    pairs = []
    for criterion in dict.fromkeys([*checks[0], *checks[1]]):
        a, b = (c.get(criterion) for c in checks)
        known = a in ('pass', 'fail') and b in ('pass', 'fail')
        result = 'indeterminate'
        if known:
            result = 'tie' if a == b else ('left' if a == 'pass' else 'right')
        pairs.append({'criterion': criterion, 'left': a, 'right': b, 'observed_result_favors': result})
    return {'task_id': task_id, 'conditions': comparable, 'matching_criteria': pairs, 'left': left, 'right': right}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1] / 'tasks')
    commands = parser.add_subparsers(dest='command', required=True)
    cal = commands.add_parser('calibrate', help='Use the latest finalized evaluation per attempt')
    cal.add_argument('tasks', nargs='*', help='Task IDs; defaults to all saved tasks')
    pair = commands.add_parser('compare', help='Compare two explicitly selected evaluations of one task')
    for name in ('task', 'left', 'right'):
        pair.add_argument(name)
    report = commands.add_parser('history', help='Read task, execution, evaluation and feedback statistics')
    report.add_argument('tasks', nargs='*', help='Task IDs; defaults to all saved tasks')
    cohort = report.add_mutually_exclusive_group()
    cohort.add_argument('--evaluated', action='store_true', help='Select tasks with a finalized evaluation')
    cohort.add_argument('--last-completed', type=int, metavar='N', help='Select the latest N evidenced completions')
    report.add_argument('--group-by', nargs='+', choices=GROUPS, default=[], help='Report each grouping separately')
    report.add_argument('--details', action='store_true', help='Include per-execution findings and source IDs')
    args = parser.parse_args()
    store = JudgeStore(args.root)
    try:
        if args.command == 'compare':
            result = compare(store, args.task, [args.left, args.right])
        elif args.command == 'history':
            result = history(store, args.tasks, args.evaluated, args.last_completed, args.group_by, args.details)
        else:
            ids = args.tasks or [record['id'] for record in store.list()]
            result = calibrate(store, ids)
        print(encoded(result), end='')
        return 0
    except (StoreError, OSError, ValueError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
