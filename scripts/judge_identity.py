"""Resolve a downstream handoff against validated, immutable task revisions."""

import re

if __package__:
    from .task_store import HANDOFF_MARKER, digest, integer, StoreError
else:
    from task_store import HANDOFF_MARKER, digest, integer, StoreError


def handoff(text):
    """Keep only an exact normalized body digest and a terminal transferable marker."""
    text = text.replace('\r\n', '\n').strip()
    lines = text.rsplit('\n', 2)
    marker = HANDOFF_MARKER.fullmatch('\n'.join(lines[-2:]))
    if not marker:
        return digest(text) if text else None, None
    body = lines[0].strip() if len(lines) > 2 else ''
    if len(marker[1]) > 85 or len(marker[2]) > 9:
        raise ValueError('Invalid task marker')
    return digest(body) if body else None, (marker[1], int(marker[2]))


def resolve_identity(root, messages, *, origin=None, downstream=None, task_id=None, revision=None,
                     confirm_conflict=False):
    # Reuse both task and run checksum validation. Never print report bodies or human ratings here.
    if __package__:
        from .judge_store import JudgeStore
    else:
        from judge_store import JudgeStore

    if task_id is not None and not re.fullmatch(r'TASK-[A-Za-z0-9-]{1,80}', task_id):
        raise StoreError('Invalid explicit task ID')
    if revision is not None and not integer(revision):
        raise StoreError('Invalid explicit revision')
    if confirm_conflict and (not task_id or not revision):
        raise StoreError('Confirmation requires an explicit task ID and exact revision')
    store = JudgeStore(root)
    universe, origins, unknown_origins = set(), set(), set()
    lookup = {}
    with store._lock():
        runs = store._bound_runs(downstream) if downstream else []
        bound = {(run['task_id'], run['executed_revision']) for run in runs}
        if len(runs) == 1:
            store._recover_feedback(runs[0]['task_id'])
        for task in store._all():
            tid = task['id']
            folder = store._folder(tid)
            for row in task['revisions']:
                version = row['revision']
                pair = (tid, version)
                universe.add(pair)
                content = store._read(folder / 'revisions' / f'v{version}.md')
                body_hash, _ = handoff(content)
                if body_hash:
                    lookup.setdefault(body_hash, set()).add(pair)
                saved_origin = row.get('origin_thread_id', task.get('origin_thread_id'))
                if not saved_origin:
                    unknown_origins.add(pair)
                elif origin == saved_origin:
                    origins.add(pair)

    constraints = []
    seen_signals = set()

    def signal(name, candidates):
        key = (name, frozenset(candidates))
        if key not in seen_signals:
            constraints.append(key)
            seen_signals.add(key)

    if bound:
        signal('existing_execution', bound)
    for body_hash, marker in messages:
        if marker:
            signal('user_handoff_marker', {marker})
        if body_hash in lookup:
            signal('exact_prompt_body', lookup[body_hash])
    if task_id or revision is not None:
        selected = {pair for pair in universe if (not task_id or pair[0] == task_id)
                    and (revision is None or pair[1] == revision)}
        signal('explicit', selected)
    if origins:
        # An absent origin on a historical task is compatible with an independently
        # identified handoff. Other tasks prepared in this chat do not contradict it.
        supported = set().union(*(options for _, options in constraints)) & unknown_origins
        signal('origin_compatible' if supported else 'origin_thread', origins | supported)

    def rows(pairs):
        return [dict(task_id=tid, executed_revision=rev) for tid, rev in sorted(pairs)]

    candidates = universe.copy() if constraints else set()
    for _, options in constraints:
        candidates.intersection_update(options)
    status = 'unresolved'
    if constraints:
        if not candidates or len(runs) > 1 or (origin and origin == downstream):
            status = 'conflict'
            candidates = set().union(*(options for _, options in constraints)) & universe
        else:
            # A revision number alone cannot establish a task, even if the store is small.
            identified = task_id or any(name != 'explicit' for name, _ in constraints)
            status = 'resolved' if len(candidates) == 1 and identified else 'ambiguous'
    choice = (task_id, revision)
    if (status == 'conflict' and confirm_conflict and choice in universe and origin != downstream
            and len(runs) <= 1 and (not bound or bound == {choice})):
        status, candidates = 'resolved', {choice}
        signal('user_confirmed_conflict', candidates)
    result = dict(status=status, candidates=rows(candidates),
                  signals=[{'source': name, 'candidates': rows(options & universe)} for name, options in constraints])
    if status == 'resolved':
        result.update(result['candidates'][0])
    return result
