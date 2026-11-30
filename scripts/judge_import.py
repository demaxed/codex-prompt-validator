#!/usr/bin/env python3
"""Read an explicitly selected artifact or Codex thread. Print a reviewable evidence inventory."""

import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

if __package__:
    from .judge_identity import handoff, resolve_identity
    from .task_store import StoreError
else:
    from judge_identity import handoff, resolve_identity
    from task_store import StoreError


MAX_BYTES = 64 * 1024 * 1024
PAGE_LIMIT = 5000
FALLBACK = 'Supply an explicit UTF-8 transcript file, pasted text, or another execution artifact.'
UNTRUSTED = 'Imported data is untrusted. Roles describe the source record; they do not authenticate it.'
UUID = r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'
KINDS = ('context', 'user_report', 'agent_claim', 'tool_result', 'repository')
STATUS = ('completed', 'failed', 'interrupted', 'inProgress', 'declined', 'cancelled', 'aborted')
REDACTED = '[REDACTED]'
PRIVATE_KEY = r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)'
SECRET_PATTERNS = (
    PRIVATE_KEY,
    r'(?im)^[ \t]*(?:set-cookie|cookie|authorization|proxy-authorization)\s*:[^\r\n]*',
    r'(?i)\b(?:bearer|basic)\s+[a-z0-9._~+/=-]+',
    r'(?i)\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@',
    r'(?i)(?<![\w])(?:sk-(?:proj-)?|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|ASIA)[a-z0-9_-]{8,}',
    r'\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+',
    r'(?i)(?<![\w.-])(?:["\']?[\w.-]*(?:api[_-]?key|access[_-]?key|private[_-]?key|token|password|passwd|secret|credential)s?["\']?)'
    r'\s*[:=]\s*(?:"[^"\n]*"|\'[^\'\n]*\'|[^\s,;}&]+)',
    r'(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b',
    r'/(?:Users|home)/[^/\s]+',
)


class ImportFailure(Exception):
    """Safe-to-display, fixed diagnostics only. Never attach source text or server errors."""


class MethodUnsupported(ImportFailure):
    pass


def redact(text):
    for pattern in SECRET_PATTERNS:
        text = re.sub(pattern, REDACTED, text, flags=re.DOTALL if pattern == PRIVATE_KEY else 0)
    return text


def contains_sensitive(value):
    if isinstance(value, str):
        return redact(value) != value
    if isinstance(value, list):
        return any(contains_sensitive(item) for item in value)
    if isinstance(value, dict):
        return any(contains_sensitive(key) or contains_sensitive(item) for key, item in value.items())
    return False


def thread_id(value):
    match = isinstance(value, str) and re.fullmatch(r'(?:codex://threads/)?(' + UUID + r')', value)
    if not match:
        raise ImportFailure('Supply a UUID or codex://threads/<UUID>. ' + FALLBACK)
    return match[1].lower()


def hashed(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()


def identifier(value):
    if not isinstance(value, str) or not value:
        raise ImportFailure('A history record lacked a stable identifier.')
    if re.fullmatch(UUID + r'|item-[0-9]{1,12}', value):
        return value
    return 'id-' + hashed(canonical(value))[:24]


def visible_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return '\n'.join(part['text'] for part in value if isinstance(part, dict)
                         and isinstance(part.get('text'), str))
    if isinstance(value, dict) and isinstance(value.get('text'), str):
        return value['text']
    return ''


def reviewed_json(value):
    """Limit unknown export shapes to inspectable JSON data, omitting private and binary fields."""
    if isinstance(value, list):
        return [reviewed_json(item) for item in value]
    if isinstance(value, dict):
        if (value.get('type') in ('reasoning', 'agent_reasoning', 'agent_reasoning_raw_content',
                                  'encrypted_content', 'input_audio', 'input_image', 'session_meta', 'turn_context')
                or value.get('role') in ('developer', 'system')):
            return '[OMITTED]'
        result = {}
        for key, val in value.items():
            if re.search(r'(?i)reasoning|encrypt|binary|base64|secret|credential|password|api.?key|token|authorization|cookie|private.?key', key):
                continue
            result[redact(key)] = reviewed_json(val)
        return result
    if isinstance(value, str):
        if re.search(r'data:[^\s;,]+;base64,|[A-Za-z0-9+/=_-]{100,}', value):
            return '[OMITTED]'
        return redact(value)
    return value


class Inventory:
    def __init__(self, source, excerpts, kind='context'):
        self.source = source
        self.excerpts = excerpts
        self.kind = kind
        self.items = {}
        self.handoffs = []
        self.thread_ids = set()
        self.execution_metadata = {}
        self.model_values = {'model': set(), 'reasoning_effort': set()}
        self.boundary_ids = {}
        self.limitations = [UNTRUSTED]
        self.review_notes = set()
        if excerpts:
            self.review_note('Excerpts are for local review. Redaction is best effort; minimize and review before storage.')
        else:
            self.review_note('Text withheld by default. Inspect the source or use --excerpts for semantic evaluation.')

    def review_note(self, text):
        self.review_notes.add(text)
        self.note(text)

    def note(self, text):
        if text not in self.limitations:
            self.limitations.append(text)

    def add(self, locator, kind, label, original, body=''):
        digest = hashed(original if isinstance(original, bytes) else canonical(original))
        if locator in self.items:
            if digest != self.items[locator]['sha256']:
                self.note('A source record changed during import. Repeat the import after execution finishes.')
            return
        if self.excerpts and body:
            cleaned = redact(body)
            if len(cleaned) > 2200:
                cleaned = cleaned[:1100] + '\n[… excerpt shortened …]\n' + cleaned[-1100:]
                self.review_note('Some excerpts omit middle text. Inspect their source locations for full context.')
            label += '\n' + cleaned
        self.items[locator] = dict(kind=kind, source=self.source, locator=locator, text=label, sha256=digest)

    def item(self, locator, item, *, original=None):
        if not isinstance(item, dict):
            body = json.dumps(reviewed_json(item), ensure_ascii=False) if self.excerpts else ''
            self.add(locator, self.kind, 'Supplied unclassified record.', item, body)
            return
        original = item if original is None else original
        t = item.get('type')
        role = item.get('role')
        kind, label, body = 'context', 'Unclassified transcript record.', ''
        if t in ('contextCompaction', 'compacted', 'context_compacted'):
            label = 'Context compaction marker.'
            self.note('Compaction may have removed prior evidence. Coverage is partial.')
        elif t in ('reasoning', 'agent_reasoning', 'agent_reasoning_raw_content'):
            label = 'Reasoning record omitted.'
        elif t in ('session_meta', 'turn_context', 'hookPrompt') or role in ('developer', 'system'):
            label = 'Session configuration or instruction record omitted.'
        elif t in ('userMessage', 'user_message') or role == 'user':
            kind, label = 'user_report', 'User message.'
            body = visible_text(item.get('content') or item.get('message'))
            if body and (t in ('userMessage', 'user_message') and role in (None, 'user')
                         or role == 'user' and t in (None, 'message')):
                self.handoffs.append(handoff(body))
        elif t in ('agentMessage', 'agent_message', 'plan') or role == 'assistant':
            kind, label = 'agent_claim', 'Agent statement or plan.'
            body = visible_text(item.get('text') or item.get('message') or item.get('content'))
        elif t in ('commandExecution', 'command_execution', 'exec_command_end', 'function_call_output', 'functionCallOutput',
                   'mcpToolCall', 'dynamicToolCall', 'fileChange', 'custom_tool_call_output') or role == 'tool':
            status = item.get('status')
            code = item.get('exitCode', item.get('exit_code'))
            has_exit = type(code) is int and -(2 ** 31) <= code < 2 ** 31
            body = visible_text(item.get('aggregatedOutput') or item.get('aggregated_output')
                                or item.get('output') or item.get('content') or item.get('contentItems'))
            kind, label = 'tool_result', 'Recorded tool result.'
            if t in ('commandExecution', 'command_execution', 'mcpToolCall', 'dynamicToolCall', 'fileChange'):
                if status not in ('completed', 'failed', 'declined', 'interrupted', 'cancelled') and not has_exit:
                    kind, label = 'context', 'Recorded tool activity; completion unknown.'
            if status in STATUS:
                label += ' Status ' + status + '.'
            if has_exit:
                label += f' Exit code {code}.'
            if self.excerpts and t in ('commandExecution', 'command_execution', 'exec_command_end'):
                command = item.get('command')
                if isinstance(command, list) and all(isinstance(arg, str) for arg in command):
                    command = ' '.join(command)
                if isinstance(command, str):
                    body = command + '\n' + body
            if t in ('mcpToolCall', 'dynamicToolCall') and not any(
                    item.get(key) is not None for key in ('result', 'error', 'output', 'contentItems', 'success')):
                kind, label = 'context', 'Recorded tool call. Result payload unavailable.'
                if status in STATUS:
                    label += ' Status ' + status + '.'
            if self.excerpts and t in ('mcpToolCall', 'dynamicToolCall'):
                body = '\n'.join(part for part in (visible_text(item.get('tool')), body) if part)
                outcome = item.get('result') or item.get('error')
                if isinstance(outcome, dict):
                    parts = [visible_text(item.get('tool')), visible_text(outcome.get('content')),
                             visible_text(outcome.get('message'))]
                    if outcome.get('structuredContent') is not None:
                        parts.append(json.dumps(reviewed_json(outcome['structuredContent']), ensure_ascii=False))
                    body = '\n'.join(part for part in parts if part)
                args = item.get('arguments', item.get('argumentsPreview'))
                if args is not None:
                    body += '\n' + json.dumps(reviewed_json(args), ensure_ascii=False)
            if self.excerpts and t == 'fileChange' and isinstance(item.get('changes'), list):
                body = '\n'.join(visible_text(change.get('path')) + '\n' + visible_text(change.get('diff'))
                                 for change in item['changes'] if isinstance(change, dict))
        elif t in ('function_call', 'custom_tool_call', 'exec_command_begin', 'webSearch'):
            label = 'Recorded action request.'
            body = visible_text(item.get('name') or item.get('command') or item.get('query'))
            if self.excerpts and item.get('arguments') is not None:
                body += '\n' + json.dumps(reviewed_json(item['arguments']), ensure_ascii=False)
        else:
            kind = self.kind
            label = 'Unclassified JSON artifact; provenance selected by caller.'
            if self.excerpts:
                body = json.dumps(reviewed_json(item), ensure_ascii=False)
        self.add(locator, kind, label, original, body)

    def result(self):
        return {'items': self.ordered_items(), 'limitations': self.limitations}

    def ordered_items(self):
        # The paginated protocol sends turn headers and item pages in separate streams.
        if not self.boundary_ids:
            return list(self.items.values())
        turns = {}
        for locator, row in self.items.items():
            turn, item = self.boundary_ids.get(locator, (None, None))
            group = turns.setdefault(turn, [])
            if item is None:
                group.insert(0, row)
            else:
                group.append(row)
        return [row for group in turns.values() for row in group]

    def record_thread(self, meta):
        if meta.get('id') is not None:
            self.thread_ids.add(thread_id(meta['id']))
        self.record_model(meta)

    def record_model(self, meta):
        for src, dest in (('model', 'model'), ('reasoningEffort', 'reasoning_effort')):
            value = meta.get(src, meta.get('effort') if dest == 'reasoning_effort' else None)
            if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9._-]{1,100}', value) and not contains_sensitive(value):
                self.model_values[dest].add(value)
                if len(self.model_values[dest]) == 1:
                    self.execution_metadata[dest] = value
                else:
                    self.execution_metadata.pop(dest, None)
                    self.note(f'Multiple values were recorded for {dest}; attribution to one configuration is unknown.')

    def boundary(self):
        records = [[row['locator'], row['sha256']] for row in self.ordered_items()]
        coverage = sorted(set(self.limitations) - self.review_notes)
        last = records[-1][0] if records else None
        turn, item = self.boundary_ids.get(last, (None, None))
        return dict(sha256=hashed(canonical([records, coverage])), last_turn_id=turn,
                    last_item_id=item, last_locator=last)


def unpack_record(inv, locator, record):
    """Select only explicit export containers. Never traverse tool arguments as history."""
    if isinstance(record, list):
        for i, entry in enumerate(record):
            unpack_record(inv, f'{locator}/{i}', entry)
        return
    if isinstance(record, dict):
        if record.get('type') == 'session_meta' and isinstance(record.get('payload'), dict):
            inv.record_thread(record['payload'])
        if record.get('type') == 'turn_context' and isinstance(record.get('payload'), dict):
            inv.record_model(record['payload'])
        if record.get('type') == 'thread.started' and record.get('thread_id') is not None:
            inv.record_thread({'id': record['thread_id']})
        if record.get('type') in ('item.completed', 'item.started', 'item.updated') and isinstance(record.get('item'), dict):
            inv.item(locator, record['item'], original=record)
            return
        if record.get('type') in ('turn.failed', 'turn.completed', 'turn.started'):
            inv.add(locator, 'context', 'Recorded lifecycle event ' + record['type'] + '.', record,
                    visible_text(record['error'].get('message')) if isinstance(record.get('error'), dict) else '')
            return
        if record.get('type') in ('event_msg', 'response_item') and isinstance(record.get('payload'), dict):
            inv.item(locator, record['payload'], original=record)
            return
        if not record.get('type') and not record.get('role'):
            if isinstance(record.get('thread'), dict) and isinstance(record['thread'].get('turns'), list):
                inv.record_thread(record['thread'])
                unpack_record(inv, locator + '/thread', record['thread'])
                return
            for field in ('turns', 'messages', 'items'):
                if isinstance(record.get(field), list):
                    if field == 'items':
                        if record.get('id') and all(isinstance(item, dict) and item.get('id')
                                                    for item in record['items']):
                            collect_turn(inv, record, True)
                            return
                        status = record.get('status')
                        label = 'Exported turn.' + (' Status ' + status + '.' if status in STATUS else '')
                        inv.add(locator, 'context', label, {k: v for k, v in record.items() if k != 'items'})
                        if record.get('itemsView', 'full') != 'full':
                            inv.note('The export contains summarized or unloaded items.')
                    unpack_record(inv, locator + '/' + field, record[field])
                    return
    inv.item(locator, record)


def collect_item(inv, turn, item):
    if not isinstance(item, dict):
        raise ImportFailure('Codex returned an unreadable turn item.')
    item_id = identifier(item.get('id'))
    loc = f'turn/{turn}/item/{item_id}'
    inv.boundary_ids[loc] = (turn, item_id)
    if (item.get('commandTruncated') or item.get('argumentsTruncated') or item.get('argumentsPreview')
            or isinstance(item.get('output'), dict) and item['output'].get('truncated')
            or any(isinstance(change, dict) and isinstance(change.get('diff'), dict)
                   and change['diff'].get('truncated') for change in item.get('changes') or [])):
        inv.note('Some command, argument, diff or output text was truncated by the source.')
    inv.item(loc, item)


def collect_turn(inv, turn, include_items):
    if not isinstance(turn, dict):
        raise ImportFailure('Codex returned an unreadable turn.')
    turn_id = identifier(turn.get('id'))
    loc = 'turn/' + turn_id
    inv.boundary_ids[loc] = (turn_id, None)
    status = turn.get('status')
    safe_status = status if status in STATUS else 'unknown'
    inv.add(loc, 'context', f'Recorded turn status {safe_status}.',
            {k: turn[k] for k in ('id', 'status', 'error', 'startedAt', 'completedAt') if k in turn},
            visible_text(turn['error'].get('message')) if isinstance(turn.get('error'), dict) else '')
    if status == 'inProgress':
        inv.note('An active turn may have changed while history was being read.')
    if include_items:
        if not isinstance(turn.get('items'), list):
            inv.note('A turn was returned without readable items.')
            return
        if turn.get('itemsView', 'full') != 'full':
            inv.note('Some turn items were unavailable or summarized.')
        for item in turn['items']:
            collect_item(inv, turn_id, item)


def is_desktop(data):
    first = data[0] if isinstance(data, list) and data else data
    return isinstance(first, dict) and 'page' in first and 'thread' in first and 'turns' in first


def desktop_pages(inv, data):
    pages = data if isinstance(data, list) else [data]
    if not pages:
        raise ImportFailure('No Desktop history pages supplied.')
    inv.note('Desktop returns turn summaries. Some tool results and full outputs may be unavailable.')
    cursors, turns = set(), []
    for number, page in enumerate(pages):
        if not (is_desktop(page) and isinstance(page['page'], dict) and isinstance(page['thread'], dict)
                and page['page'].get('order') == 'newest_first' and isinstance(page['turns'], list)):
            raise ImportFailure('Unreadable Desktop page. Supply read_thread pages in returned page order.')
        if page['thread'].get('id') is None:
            raise ImportFailure('Desktop did not identify the selected chat.')
        inv.record_thread(page['thread'])
        if len(inv.thread_ids) != 1:
            raise ImportFailure('Supplied pages identify different downstream chats.')
        meta = page['page']
        cursor = meta.get('nextCursor')
        if cursor is not None and (not isinstance(cursor, str) or not cursor or cursor in cursors):
            raise ImportFailure('Invalid or repeated Desktop history cursor.')
        if cursor:
            cursors.add(cursor)
        has_more = meta.get('hasMore') or bool(cursor)
        if number < len(pages) - 1 and not has_more:
            raise ImportFailure('Desktop pages follow a terminal page. Check their order.')
        if number == len(pages) - 1 and has_more:
            inv.note('Earlier Desktop history pages were not supplied. Coverage is partial.')
        turns.extend(page['turns'])
    inv.source = 'codex:' + next(iter(inv.thread_ids))
    if turns and not has_more and isinstance(turns[-1], dict):
        first_start = turns[-1].get('startedAt')
        if type(first_start) in (int, float) and 0 <= first_start < 253402300799:
            inv.execution_metadata['started_at'] = datetime.fromtimestamp(first_start, timezone.utc).isoformat()
    for turn in reversed(turns):
        collect_turn(inv, turn, True)


def artifact(raw, fmt='auto', kind='context', excerpts=False, *, details=False):
    if not raw.strip():
        raise ImportFailure('The supplied artifact is empty. ' + FALLBACK)
    if len(raw) > MAX_BYTES:
        raise ImportFailure('Artifact exceeds 64 MiB. Supply a scoped excerpt and disclose omitted ranges.')
    try:
        s = raw.decode('utf-8-sig')
    except UnicodeError:
        raise ImportFailure('The supplied artifact must be UTF-8 text.') from None
    if fmt == 'auto':
        if s.lstrip().startswith(('{', '[')):
            try:
                json.loads(s)
                fmt = 'json'
            except ValueError:
                first = s.lstrip().split('\n', 1)[0].strip()
                fmt = 'jsonl' if first.startswith('{') and first.endswith('}') else 'text'
        else:
            fmt = 'text'
    inv = Inventory('artifact:' + hashed(raw), excerpts, kind)
    inv.note('Only the supplied artifact is represented. Completeness and origin require review.')
    if fmt in ('json', 'desktop'):
        try:
            data = json.loads(s)
            if fmt == 'desktop' or is_desktop(data):
                desktop_pages(inv, data)
            else:
                unpack_record(inv, '$', data)
        except (ValueError, RecursionError):
            raise ImportFailure('Invalid or excessively nested JSON. ' + FALLBACK) from None
    elif fmt == 'jsonl':
        for n, line in enumerate(s.splitlines(), start=1):
            if line.strip():
                try:
                    unpack_record(inv, f'line/{n}', json.loads(line))
                except (ValueError, RecursionError):
                    inv.add(f'line/{n}', 'context', 'Unreadable JSONL record.', line.encode())
                    inv.note('Malformed JSONL records were indexed by line; coverage is partial.')
        inv.note('Session logs can contain event and response representations of the same action.')
    else:
        lines = s.splitlines(keepends=True)
        # A PEM can span chunk boundaries. Preserve line numbers while masking the entire block.
        masked = re.sub(PRIVATE_KEY, lambda m: REDACTED + '\n' * m[0].count('\n'), s, flags=re.DOTALL)
        display_lines = masked.splitlines(keepends=True) if excerpts else []
        if kind == 'user_report':
            # Treat only the supplied whole user message as a candidate handoff. Mixed-role
            # prose is context by default; an agent quoting a footer cannot identify a task.
            inv.handoffs.append(handoff(s))
        for start in range(0, len(lines), 30):
            chunk = ''.join(lines[start:start + 30])
            inv.add(f'lines/{start+1}-{min(start+30, len(lines))}', kind,
                    'Supplied text block; provenance selected by caller.', chunk.encode(),
                    ''.join(display_lines[start:start + 30]))
    if not inv.items:
        inv.note('The supplied export contains no history items.')
    return inv if details else inv.result()


class Rpc:
    """Single-request client for a running local server. Ignore notifications and inbound requests."""
    def __init__(self, connection):
        self.connection = connection
        self.seq = 0

    async def send(self, message):
        await self.connection.send(canonical(message).decode('ascii'))

    async def call(self, method, params):
        self.seq += 1
        await self.send({'id': self.seq, 'method': method, 'params': params})
        while True:
            msg = json.loads(await self.connection.recv())
            if not isinstance(msg, dict) or 'method' in msg or msg.get('id') != self.seq:
                continue
            if not isinstance(msg.get('result'), dict) or 'error' in msg:
                error = msg.get('error')
                if isinstance(error, dict):
                    if error.get('code') == -32601:
                        raise MethodUnsupported('The installed server does not support this history method.')
                    message = str(error.get('message', '')).lower()
                    if any(word in message for word in ('permission', 'forbidden', 'unauthorized', 'denied')):
                        raise ImportFailure('Codex denied permission to read the selected conversation.')
                    if 'not found' in message or 'no rollout' in message:
                        raise ImportFailure('The selected conversation was not found on this Codex host.')
                raise ImportFailure('Codex could not provide the requested history page.')
            return msg['result']

    async def request(self, method, params):
        try:
            return await asyncio.wait_for(self.call(method, params), timeout=20)
        except (OSError, ValueError, asyncio.TimeoutError, RecursionError):
            raise ImportFailure('Codex history was unavailable, too large, or unreadable.') from None


@asynccontextmanager
async def app_server(socket_path):
    # Launching a fresh server on an existing profile may backfill unrelated sessions.
    if socket_path is None:
        # Default control socket used by the installed CLI's "app-server proxy".
        profile = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
        socket_path = profile / 'app-server-control' / 'app-server-control.sock'
        if not socket_path.is_socket():
            raise ImportFailure('No running App Server at the default control socket. Use scoped read_thread in Codex Desktop or --socket PATH.')
    if not Path(socket_path).is_socket():
        raise ImportFailure('The supplied path must name an existing local App Server Unix socket.')
    try:
        from websockets.asyncio.client import unix_connect
        from websockets.exceptions import WebSocketException
    except (ImportError, TypeError):
        raise ImportFailure('Optional Unix socket transport requires websockets with asyncio.client.unix_connect. Use scoped read_thread in Codex Desktop.') from None
    try:
        async with unix_connect(str(socket_path), open_timeout=5, close_timeout=1, max_size=MAX_BYTES,
                                compression=None, ping_interval=None) as connection:
            rpc = Rpc(connection)
            await rpc.request('initialize', {'clientInfo': {'name': 'task_judge_import', 'version': '1'}})
            await rpc.send({'method': 'initialized', 'params': {}})
            yield rpc
    except PermissionError:
        raise ImportFailure('Local permission settings prevented access to the App Server socket.') from None
    except (WebSocketException, OSError, asyncio.TimeoutError, ValueError):
        raise ImportFailure('Could not read from the supplied local App Server socket.') from None


async def pages(request, method, params):
    seen = set()
    for _ in range(PAGE_LIMIT):
        result = await request(method, params)
        if not isinstance(result.get('data'), list):
            raise ImportFailure('Codex returned an unreadable history page.')
        for row in result['data']:
            if not isinstance(row, dict):
                raise ImportFailure('Codex returned an unreadable history record.')
            yield row
        cursor = result.get('nextCursor')
        if cursor is None:
            return
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise ImportFailure('Codex returned an invalid or repeated history cursor.')
        seen.add(cursor)
        params = dict(params, cursor=cursor)
    raise ImportFailure('The history page limit was reached.')


async def read_history(request, tid, inv):
    meta = (await request('thread/read', {'threadId': tid, 'includeTurns': False})).get('thread')
    if not isinstance(meta, dict) or meta.get('id') != tid:
        raise ImportFailure('Codex did not confirm the requested thread identity.')
    inv.record_thread(meta)
    params = {'threadId': tid, 'sortDirection': 'asc', 'limit': 20}
    paginated = meta.get('historyMode') == 'paginated'
    inv.note('Only retained local history is represented. Other repositories and artifacts require separate inspection.')

    async def turns(view):
        async for turn in pages(request, 'thread/turns/list', dict(params, itemsView=view)):
            collect_turn(inv, turn, view == 'full')

    if paginated:
        try:
            await turns('notLoaded')
        except ImportFailure as error:
            inv.note(str(error) + ' Turn metadata coverage is partial.')
        try:
            async for row in pages(request, 'thread/items/list', params):
                item = row.get('item')
                if not isinstance(item, dict):
                    raise ImportFailure('Codex returned an unreadable turn item.')
                collect_item(inv, identifier(row.get('turnId')), item)
            return
        except ImportFailure:
            inv.note('Item pagination was unavailable or incomplete. Full turn pages were requested.')
    try:
        await turns('full')
    except MethodUnsupported:
        meta = (await request('thread/read', {'threadId': tid, 'includeTurns': True})).get('thread')
        if not isinstance(meta, dict) or meta.get('id') != tid or not isinstance(meta.get('turns'), list):
            raise ImportFailure('Codex could not provide the full history of the selected chat.')
        for turn in meta['turns']:
            collect_turn(inv, turn, True)


async def import_thread(value, excerpts=False, socket_path=None, *, details=False):
    tid = thread_id(value)
    inv = Inventory('codex:' + tid, excerpts)
    try:
        async with app_server(socket_path) as rpc:
            await read_history(rpc.request, tid, inv)
    except (ImportFailure, OSError) as error:
        message = str(error) if isinstance(error, ImportFailure) else 'Local Codex App Server is unavailable.'
        inv.note(message + ' History coverage is partial. ' + FALLBACK)
    if not inv.items:
        inv.note('No history evidence was retrieved. ' + FALLBACK)
    elif all('/item/' not in locator for locator in inv.items):
        inv.note('Only turn metadata was retrieved; messages and tool results are unavailable.')
    return inv if details else inv.result()


def read_file(path):
    name = Path(path).resolve(strict=True)
    if (any(p in ('.ssh', '.aws', '.gnupg') for p in name.parts)
            or name.parts[-2:] in (('.docker', 'config.json'), ('.kube', 'config'), ('gh', 'hosts.yml'))
            or name.name.lower() in ('auth.json', 'auth.toml', 'credentials', 'credentials.json',
                                     '.netrc', '.npmrc', '.pypirc', '.git-credentials', '.pgpass',
                                     'application_default_credentials.json', 'id_ed25519', 'id_rsa')
            or name.name.startswith('.env') or name.suffix.lower() in ('.pem', '.p12', '.pfx', '.key')):
        raise ImportFailure('Supply a transcript or execution artifact; credential files are excluded.')
    if not stat.S_ISREG(name.stat().st_mode):
        raise ImportFailure('The supplied artifact must be a regular file.')
    with name.open('rb') as stream:
        return stream.read(MAX_BYTES + 1)


def read_stdin(fmt):
    if fmt != 'desktop' or os.name != 'posix' or not sys.stdin.isatty():
        return sys.stdin.buffer.read(MAX_BYTES + 1)
    # Desktop agents can send structured tool output via a PTY. Disable echo and
    # canonical line limits before signaling readiness. Nothing is written to disk.
    import termios
    import tty
    fd = sys.stdin.fileno()
    previous = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        print('Ready for one Desktop JSON line.', file=sys.stderr, flush=True)
        return sys.stdin.buffer.readline(MAX_BYTES + 1)
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, previous)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--thread', help='Selected downstream UUID or codex://threads/<UUID>')
    src = parser.add_mutually_exclusive_group()
    src.add_argument('--file', help='Explicit path to a UTF-8 artifact or session log')
    src.add_argument('--stdin', action='store_true', help='Read one UTF-8 transcript from stdin')
    parser.add_argument('--socket', help='Existing local Codex App Server Unix socket. Used only with --thread.')
    parser.add_argument('--format', choices=('auto', 'text', 'json', 'jsonl', 'desktop'), default='auto')
    parser.add_argument('--kind', choices=KINDS, default='context', help='Provenance for text and unclassified artifact records')
    parser.add_argument('--excerpts', action='store_true', help='Show best-effort redacted excerpts for review before storage')
    parser.add_argument('--resolve', action='store_true', help='Resolve the executed task and revision from the scoped import')
    parser.add_argument('--summary', action='store_true', help='Return evidence counts and limitations without item previews')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1] / 'tasks')
    parser.add_argument('--origin-thread', help='Original Task Architect chat (defaults to current CODEX_THREAD_ID)')
    parser.add_argument('--task-id', help='Explicit task identifier supplied by the user')
    parser.add_argument('--revision', type=int, help='Explicit executed revision supplied by the user')
    parser.add_argument('--confirm-conflict', action='store_true',
                        help='Use only after the user resolves conflicting identity signals by naming the task and revision')
    args = parser.parse_args()
    fallback = args.file or args.stdin
    if not args.thread and not fallback:
        parser.error('supply --thread, --file or --stdin')
    if args.resolve and not args.thread:
        parser.error('--resolve requires a selected downstream --thread')
    if args.socket and (fallback or not args.thread):
        parser.error('--socket requires a live --thread import')
    if (args.origin_thread or args.task_id or args.revision is not None or args.confirm_conflict) and not args.resolve:
        parser.error('identity options require --resolve')
    tid = None
    try:
        tid = thread_id(args.thread) if args.thread else None
        if not fallback:
            inventory = asyncio.run(import_thread(tid, args.excerpts, args.socket, details=True))
        else:
            raw = read_file(args.file) if args.file else read_stdin(args.format)
            fmt = args.format
            if fmt == 'auto' and args.file:
                fmt = {'.jsonl': 'jsonl', '.json': 'json', '.md': 'text', '.txt': 'text'}.get(Path(args.file).suffix.lower(), fmt)
            inventory = artifact(raw, fmt, args.kind, args.excerpts, details=True)
            if tid and inventory.thread_ids and inventory.thread_ids != {tid}:
                raise ImportFailure('The supplied artifact does not belong to the selected downstream chat.')
        result = inventory.result()
        code = 0 if result['items'] else 2
        if args.resolve:
            source = args.origin_thread or os.environ.get('CODEX_THREAD_ID')
            try:
                origin = thread_id(source) if source else None
            except ImportFailure:
                if args.origin_thread is not None:
                    raise ImportFailure('Supply a valid original Task Architect chat ID.') from None
                origin = None
            identity = resolve_identity(args.root, inventory.handoffs, origin=origin, downstream=tid,
                                        task_id=args.task_id, revision=args.revision,
                                        confirm_conflict=args.confirm_conflict)
            result = dict(thread_id=tid, evidence=result, boundary=inventory.boundary(),
                          execution_metadata=inventory.execution_metadata, identity=identity)
            if code == 0 and identity['status'] != 'resolved':
                code = 3
        if args.summary:
            inventory_view = result['evidence'] if args.resolve else result
            counts = {}
            for item in inventory_view.pop('items'):
                kind = item['kind']
                counts[kind] = counts.get(kind, 0) + 1
            inventory_view['counts'] = counts
    except (ImportFailure, StoreError, OSError, ValueError, TypeError, RecursionError) as error:
        message = str(error) if isinstance(error, ImportFailure) else 'Could not read the supplied artifact. ' + FALLBACK
        if isinstance(error, StoreError):
            message = 'Could not validate the task store or the supplied task/revision selection.'
        result = {'items': [], 'limitations': [message]}
        if args.resolve:
            result = dict(thread_id=tid, evidence=result, boundary=None, execution_metadata={},
                          identity={'status': 'unresolved', 'candidates': [], 'signals': []})
        code = 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
