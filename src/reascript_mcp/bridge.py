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


READ = {'health', 'inputs', 'recorded', 'inspect', 'transport', 'fx_list', 'params', 'takes', 'notes'}
SCHEMA = {'health':'', 'inputs':'', 'arm':'i', 'disarm':'', 'record':'i', 'finish':'', 'recorded':'', 'bounce':'ss',
          'transport':'', 'play':'', 'halt':'', 'cursor':'s', 'marker':'i', 'loop':'ii',
          'repeat':'b', 'fx_list':'', 'params':'gi', 'set_param':'gif', 'set_preset':'gt',
          'takes':'', 'notes':'gi', 'insert_note':'giicpv', 'edit_note':'giiicpviipv'}
TRACK = {'arm', 'disarm', 'record', 'finish', 'recorded', 'mute','volume_db','fx_list','params','set_param','set_preset','takes','notes','insert_note','edit_note'}


def _encode(op, value):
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


def command(project_path, operation='inspect', track_guid='', value=None, execute=False, *, directory=ROOT):
    if not isinstance(project_path, str) or re.search(r'[\r\n\0]', project_path):
        raise ValueError('Invalid project path')
    path = Path(project_path)
    if not path.is_absolute() or path.suffix.lower() != '.rpp' or not path.is_file():
        raise ValueError('Expected absolute path of existing RPP')
    if operation not in SCHEMA and operation not in ('inspect', 'stop', 'mute', 'volume_db'):
        raise ValueError('Unknown operation')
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
                    result = json.loads(reply.read_bytes())
                    if result.get('id') != uid or result.get('status') not in ('ok', 'error'):
                        raise ValueError('Invalid bridge receipt')
                    return result
                _pause()
            return dict(status='timeout', id=uid, error='Outcome unknown. Inspect before retrying.')
        finally:
            for p in (request, tmp, reply):
                p.unlink(missing_ok=True)
