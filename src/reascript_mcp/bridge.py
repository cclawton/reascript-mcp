"""Single-flight local REAPER mailbox. Never opens a project or runs supplied code."""
import fcntl
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path.home() / '.reascript-mcp'
GUID = re.compile(r'\{[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\}', re.I | re.ASCII)


def _pause():
    time.sleep(.025)


@contextmanager
def _lock(root):
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise PermissionError('Mailbox must be private (0700)')
    with (root / 'lock').open('a') as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def prepare(*, writable=False, directory=ROOT):
    """Rotate session before starting bridge.lua. No DAW process launch."""
    directory.mkdir(mode=0o700, exist_ok=True)
    with _lock(directory):
        session = secrets.token_hex(16)
        for name in ('session', 'request', 'writable', 'expired'):
            (directory / name).unlink(missing_ok=True)
        if writable:
            (directory / 'writable').write_text(session)
        (directory / 'session').write_text(session)
    return Path(__file__).with_suffix('.lua')


READ = {'arrangement_sources', 'metre', 'health', 'inputs', 'recorded', 'inspect', 'transport', 'fx_list', 'params', 'takes', 'notes'}
SCHEMA = {'arrangement_sources': '', 'metre': 'i', 'add_metre': 'iii', 'batch_midi': 'batch', 'health':'', 'inputs':'', 'arm':'i', 'disarm':'', 'record':'i', 'finish':'', 'recorded':'', 'bounce':'ss',
          'transport':'', 'play':'', 'halt':'', 'cursor':'s', 'marker':'i', 'loop':'ii',
          'repeat':'b', 'fx_list':'', 'params':'gi', 'set_param':'gif', 'set_preset':'gt',
          'takes':'', 'notes':'gi', 'insert_note':'giicpv', 'edit_note':'giiicpviipv'}
TRACK = {'arm', 'disarm', 'record', 'finish', 'recorded', 'mute','volume_db','fx_list','params','set_param','set_preset','takes','notes','insert_note','edit_note'}


def _encode_batch(items):
    """Flatten validated items into the existing tab-framed mailbox protocol."""
    if not isinstance(items, list) or not 1 <= len(items) <= 32:
        raise ValueError('Expected 1..32 MIDI items')
    fields = [str(len(items))]
    ranges = {}
    total = event_total = 0

    def position(n):
        return type(n) in (int, float) and 0 <= n <= 1_000_000

    for item in items:
        if not isinstance(item, dict) or set(item) - {'events', 'keyswitches'} != {
                'track_guid', 'name', 'start_qn', 'length_qn', 'notes'}:
            raise ValueError('Expected track_guid, name, start_qn, length_qn, notes')
        guid, name = item['track_guid'], item['name']
        if not isinstance(guid, str) or not GUID.fullmatch(guid):
            raise ValueError('Invalid batch track GUID')
        guid = guid.upper()
        if not isinstance(name, str) or not name.isprintable() or not name.strip() or len(name.encode()) > 128:
            raise ValueError('Invalid MIDI item name')
        start, length, notes = item['start_qn'], item['length_qn'], item['notes']
        if not position(start) or not position(length) or length <= 0:
            raise ValueError('Invalid item range')
        spans = ranges.setdefault(guid, [])
        if any(start < end and left < start + length for left, end in spans):
            raise ValueError('Overlapping batch items')
        spans.append((start, start + length))
        switches, events = item.get('keyswitches', []), item.get('events', [])
        if not isinstance(notes, list) or not notes or not isinstance(switches, list):
            raise ValueError('Expected nonempty notes and optional keyswitch list')
        total += len(notes) + len(switches)
        if total > 2048:
            raise ValueError('At most 2048 notes including keyswitches per batch')
        if not isinstance(events, list) or event_total + len(events) > 2048:
            raise ValueError('Expected event list, at most 2048 events per batch')
        event_total += len(events)
        fields.extend([guid, name, str(start), str(length)])
        # Old readers reject the marker instead of silently dropping expression.
        if switches or events:
            fields.extend(['expr', str(len(switches)), str(len(events))])
        fields.append(str(len(notes)))
        notes = notes + switches
        for note in notes:
            if not isinstance(note, list) or len(note) != 5:
                raise ValueError('Expected [start, end, channel, pitch, velocity]')
            a, b, channel, pitch, velocity = note
            if not (position(a) and position(b) and a < b <= length and
                    type(channel) is int and 0 <= channel <= 15 and
                    type(pitch) is int and 0 <= pitch <= 127 and
                    type(velocity) is int and 1 <= velocity <= 127):
                raise ValueError('Invalid MIDI note')
            fields.extend(map(str, note))
        ends = {}
        for a, b, channel, pitch, _ in sorted(notes):
            if a < ends.get((channel, pitch), 0):
                raise ValueError('Overlapping notes on the same pitch and channel')
            ends[channel, pitch] = b
        for event in events:
            if not isinstance(event, list) or len(event) not in (4, 5):
                raise ValueError('Expected [qn, kind, channel, data, ...]')
            qn, kind, channel, *data = event
            if not (position(qn) and qn < length and type(channel) is int and 0 <= channel <= 15
                    and all(type(v) is int for v in data)):
                raise ValueError('Invalid MIDI event')
            if kind == 'bend':
                valid = len(data) == 1 and -8192 <= data[0] <= 8191
            else:
                valid = ((kind == 'cc' and len(data) == 2 or kind == 'program' and len(data) == 1)
                         and all(0 <= v <= 127 for v in data))
            if not valid:
                raise ValueError('Invalid MIDI event type or data')
            fields.extend(map(str, event))
    return '\t'.join(fields)


def _encode(op, value):
    if op == 'batch_midi':
        return _encode_batch(value)
    spec = SCHEMA[op]
    args = [] if value is None else value if isinstance(value, list) else [value]
    if len(args) != len(spec):
        raise ValueError('Wrong argument count')
    fields = []
    for k, arg in zip(spec, args):
        if k == 'g' and isinstance(arg, str) and GUID.fullmatch(arg):
            fields.append(arg.upper())
        elif k == 't' and isinstance(arg, str) and arg.isprintable() and 0 < len(arg) <= 256:
            fields.append(arg)
        elif k == 'b' and type(arg) is bool:
            fields.append(str(int(arg)))
        elif k in 'sf' and isinstance(arg, (float,int)) and not isinstance(arg,bool) and 0 <= arg <= (1 if k=='f' else 864000):
            fields.append(str(arg))
        elif k in 'icpv' and type(arg) is int and int(k=='v') <= arg <= {'i':2147483647,'c':15,'p':127,'v':127}[k]:
            fields.append(str(arg))
        else:
            raise ValueError(f'Invalid argument {len(fields)} for {op}')
    if op in ('metre', 'add_metre') and not 1 <= args[0] <= 100000:
        raise ValueError('Expected bar 1..100000')
    if op == 'add_metre' and not (1 <= args[1] <= 32 and args[2] in (1, 2, 4, 8, 16, 32)):
        raise ValueError('Invalid metre')
    if op == 'record' and not 1 <= args[0] <= 600:
        raise ValueError('Expected 1..600 seconds')
    if op == 'bounce' and not 0 < args[1]-args[0] <= 600:
        raise ValueError('Expected [start, end] within 600 seconds')
    if op == 'loop' and not 1 <= args[0] <= args[1] <= 100000:
        raise ValueError('Invalid bar range')
    if ((op == 'insert_note' and args[1]>=args[2]) or
            (op == 'edit_note' and (args[2]>=args[3] or args[7]>=args[8]))):
        raise ValueError('Invalid note length')
    return '\t'.join(fields) or '-'


def _dialog():
    # Only disclose a recognised warning; never return arbitrary window titles.
    try:
        import Quartz
        windows = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        for window in windows or ():
            if (window.get('kCGWindowOwnerName') == 'REAPER' and
                    window.get('kCGWindowName') == 'Project Load Warning'):
                return 'Project Load Warning'
    except Exception:
        # A failed optional diagnostic must not hide the request ID.
        return None
    return None


def _consume(reply, uid):
    result = json.loads(reply.read_bytes())
    if (not isinstance(result, dict) or result.get('id') != uid or
            result.get('status') not in ('ok', 'error')):
        raise ValueError('Invalid bridge receipt')
    reply.unlink()
    return result


def receipt(request_id, *, directory=ROOT):
    if not isinstance(request_id, str) or not re.fullmatch('[a-f0-9]{32}', request_id):
        raise ValueError('Expected a bridge request ID')
    if directory.exists():
        with _lock(directory):
            reply = directory / (request_id + '.reply')
            if reply.is_symlink():
                raise ValueError('Invalid bridge receipt')
            if reply.exists():
                return _consume(reply, request_id)
    return dict(status='unknown', id=request_id, error='Inspect before retrying.')


def command(project_path, operation='inspect', track_guid='', value=None, execute=False, *, directory=ROOT):
    if not isinstance(project_path, str) or re.search(r'[\r\n\0]', project_path):
        raise ValueError('Invalid project path')
    path = Path(project_path)
    if not path.is_absolute() or path.suffix.lower() != '.rpp' or not path.is_file():
        raise ValueError('Expected absolute path of existing RPP')
    if operation not in SCHEMA and operation not in ('inspect', 'stop', 'mute', 'volume_db'):
        raise ValueError('Unknown operation')
    if operation == 'batch_midi' and track_guid:
        raise ValueError('Specify GUIDs inside batch items only')
    guid = encoded = '-'
    if operation in TRACK or (operation == 'bounce' and track_guid):
        if not isinstance(track_guid, str) or not GUID.fullmatch(track_guid):
            raise ValueError('Expected braced track GUID')
        guid = track_guid.upper()
    if operation in SCHEMA:
        encoded = _encode(operation, value)
    elif operation in ('mute', 'volume_db'):
        if operation == 'mute':
            if type(value) is not bool:
                raise ValueError('Expected boolean mute')
            encoded = str(int(value))
        else:
            if type(value) not in (int, float) or not -150 <= value <= 12:
                raise ValueError('Expected absolute dB in [-150,12]')
            encoded = format(value, '.12f')
    if operation not in READ and execute is not True:
        return dict(status='dry_run', operation=operation, track_guid=guid, value=value)
    key = directory / 'session'
    if not key.exists():
        return dict(status='offline')
    with _lock(directory):
        session = key.read_text()
        if not re.fullmatch('[a-f0-9]{32}', session):
            return dict(status='offline')
        if operation == 'health':
            try:
                if (directory / 'expired').read_text() == session:
                    return dict(status='expired')
            except FileNotFoundError:
                pass
        uid = secrets.token_hex(16)
        reply = directory / (uid + '.reply')
        request = directory / 'request'
        tmp = directory / (uid + '.pending')
        end = time.monotonic() + (180 if operation == 'bounce' else 4)
        try:
            tmp.write_text('\n'.join((session, uid, str(int(time.time())+2), operation,
                                      project_path, guid, encoded)), encoding='utf8')
            tmp.replace(request)
            while time.monotonic() < end:
                if reply.exists():
                    return _consume(reply, uid)
                _pause()
            # Compete atomically with Lua's rename, not an exists-then-delete check.
            try:
                request.unlink()
            except FileNotFoundError:
                outcome = 'unknown'
                message = 'Check bridge_receipt and inspect before retrying.'
            else:
                outcome = 'cancelled'
                message = 'Cancelled before the host claimed the request.'
            return dict(status='timeout', id=uid, outcome=outcome, error=message, dialog=_dialog())
        finally:
            for p in (request, tmp):
                p.unlink(missing_ok=True)
