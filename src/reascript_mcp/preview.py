"""Offline, byte-preserving preview clones of saved REAPER projects."""
import hashlib
import io
import json
import math
import os
import re
import shutil
import stat
import unicodedata
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path


_PARENTS = {
    'TRACK': {'REAPER_PROJECT'},
    'ITEM': {'TRACK'},
    'TAKE': {'ITEM'},
    'SOURCE': {'ITEM', 'TAKE', 'SOURCE'},
}


_GUID = re.compile(
    r'^\{[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}$')


def _file_name(value: str) -> str:
    if not value:
        raise ValueError('Missing FILE path')
    if value[0] in "\"'`":
        name, end, rest = value[1:].partition(value[0])
        if not end or (rest and not rest[0].isspace()):
            raise ValueError('Malformed quoted FILE path')
    else:
        name = value.split(maxsplit=1)[0]
    return name


def _relative_media(name: str):
    path = Path(name.replace('\\', '/'))
    if (not path.name or path.is_absolute() or '..' in path.parts or ':' in name
            or name.startswith('~') or name.endswith(('/', '\\'))):
        return None
    return path


def _reference(value: str) -> Path:
    path = _relative_media(_file_name(value))
    if path is None:
        raise ValueError('Expected a relative FILE path without traversal')
    return path


def _media(raw: bytes) -> list[Path]:
    stack = []
    files = {}
    closed = False
    for number, line in enumerate(raw.decode('utf-8-sig', 'surrogateescape').splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        error = f'Invalid RPP chunk at line {number}'
        if closed or '\0' in line:
            raise ValueError(error)
        fields = line.split(maxsplit=1)
        key = fields[0]
        if key.startswith('<'):
            tag = key[1:]
            if line.endswith('>') or not re.fullmatch(r'[A-Za-z0-9_:.+-]+', tag):
                raise ValueError(error)
            if (not stack) != (tag == 'REAPER_PROJECT'):
                raise ValueError(error)
            if tag in _PARENTS and stack[-1] not in _PARENTS[tag]:
                raise ValueError(f'{error}: misplaced {tag} in {stack[-1]}')
            stack.append(tag)
        elif not stack:
            raise ValueError(error)
        elif key.startswith('>'):
            if line != '>':
                raise ValueError(error)
            stack.pop()
            closed = not stack
        elif key == 'FILE':
            if stack[-1] != 'SOURCE' or len(fields) != 2:
                raise ValueError(error)
            files[_reference(fields[1])] = None
    if not closed:
        raise ValueError('Missing or unclosed REAPER_PROJECT chunk')
    return list(files)


_PLUGINS = {'VST', 'VST3', 'AU', 'JS', 'CLAP'}


def _plugin_reference(rest: str, tag: str) -> str:
    rest = rest.strip()
    if rest and rest[0] in "\"'`":
        name, end, _ = rest[1:].partition(rest[0])
        if not end:
            raise ValueError('Malformed quoted plugin name')
        return name or tag
    return rest.split(maxsplit=1)[0] if rest else tag


def _record_reference(rest: str):
    fields = rest.split()
    if 1 <= len(fields) <= 2 and all(item in {'Media', '"Media"', '""'} for item in fields):
        return None
    if len(fields) == 1:
        return _file_name(fields[0])
    return rest.strip() or 'RECORD_PATH'


def _inventory(raw: bytes):
    """Relative SOURCE files, plus external files, plugins and record paths."""
    stack = []
    media = []
    seen = set()
    external = []
    reported = set()
    closed = False

    def add(kind, reference):
        key = (kind, reference)
        if key not in reported:
            reported.add(key)
            external.append(dict(kind=kind, reference=reference))

    for number, line in enumerate(raw.decode('utf-8-sig', 'surrogateescape').splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        error = f'Invalid RPP chunk at line {number}'
        if closed or '\0' in line:
            raise ValueError(error)
        fields = line.split(maxsplit=1)
        key = fields[0]
        rest = fields[1] if len(fields) == 2 else ''
        if key.startswith('<'):
            tag = key[1:]
            if line.endswith('>') or not re.fullmatch(r'[A-Za-z0-9_:.+-]+', tag):
                raise ValueError(error)
            if (not stack) != (tag == 'REAPER_PROJECT'):
                raise ValueError(error)
            if tag in _PARENTS and stack[-1] not in _PARENTS[tag]:
                raise ValueError(f'{error}: misplaced {tag} in {stack[-1]}')
            if tag in _PLUGINS:
                add('plugin', _plugin_reference(rest, tag))
            stack.append(tag)
        elif not stack:
            raise ValueError(error)
        elif key.startswith('>'):
            if line != '>':
                raise ValueError(error)
            stack.pop()
            closed = not stack
        elif key == 'FILE':
            if stack[-1] != 'SOURCE' or not rest:
                raise ValueError(error)
            name = _file_name(rest)
            path = _relative_media(name)
            if path is None:
                add('file', name)
            elif path not in seen:
                seen.add(path)
                media.append(path)
        elif key == 'RECORD_PATH':
            reference = _record_reference(rest)
            if reference is not None:
                add('record_path', reference)
    if not closed:
        raise ValueError('Missing or unclosed REAPER_PROJECT chunk')
    return media, external


class _CopyRoot(int):
    """A borrowed directory fd with a per-copy rollback journal."""

    def __init__(self, fd):
        self.created = {}


def _check_entry(parent, name, expected):
    actual = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not os.path.samestat(actual, expected):
        raise OSError(f'Copy destination changed: {name}')


@contextmanager
def _directory(path: Path, base=None, *, create=False):
    """Pin each ancestor without following links, including during copying."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor or '.', flags, dir_fd=base)
    try:
        relative = Path()
        for part in path.parts[1:] if path.anchor else path.parts:
            relative /= part
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                else:
                    if isinstance(base, _CopyRoot):
                        base.created[relative] = os.stat(part, dir_fd=fd, follow_symlinks=False)
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            if isinstance(base, _CopyRoot):
                expected = base.created.get(relative)
                if expected is None or not os.path.samestat(os.fstat(fd), expected):
                    raise OSError(f'Copy destination changed: {relative}')
        yield fd
    finally:
        os.close(fd)


def _reader(base, path):
    with _directory(path.parent, base) as parent:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError(f'Not a regular file: {path}')
    return os.fdopen(fd, 'rb')


def _write_verified(root, path, source, digest):
    with _directory(path.parent, root, create=True) as parent:
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
        with os.fdopen(os.open(path.name, flags, 0o600, dir_fd=parent), 'wb') as dest:
            if isinstance(root, _CopyRoot):
                root.created[path] = os.fstat(dest.fileno())
            shutil.copyfileobj(source, dest)
    with _reader(root, path) as copied:
        if isinstance(root, _CopyRoot) and not os.path.samestat(os.fstat(copied.fileno()), root.created[path]):
            raise OSError(f'Copy destination changed: {path}')
        matched = hashlib.file_digest(copied, 'sha256').digest() == digest
    if not matched:
        if not isinstance(root, _CopyRoot):
            with _directory(path.parent, root) as parent:
                os.unlink(path.name, dir_fd=parent)
        raise OSError(f'Copy verification failed: {path}')


def _saved_target(project_path, output_dir, execute):
    """Shared path rules for a new directory beside a saved project."""
    project, out = Path(project_path), Path(output_dir)
    if project.suffix.lower() != '.rpp' or not out.name:
        raise ValueError('Expected a saved .rpp and a new output directory')
    if '..' in project.parts or '..' in out.parts or not isinstance(execute, bool):
        raise ValueError('No path traversal; execute must be boolean')
    return project, out


def _absent(parent, out):
    try:
        os.stat(out.name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise FileExistsError(str(out))


def clone_preview(project_path: str, output_dir: str, execute: bool = False) -> dict:
    """Plan a saved .rpp clone. Execute only into a new directory under an existing parent.

    Copies relative SOURCE FILE media, not plugin dependencies or unsaved edits.
    A failed checksum removes that file and does not publish the project.
    Other files from a failed copy may remain; never reuse the directory.
    """
    project, out = _saved_target(project_path, output_dir, execute)
    name = Path(project.name)
    with _directory(project.parent) as src, _directory(out.parent) as parent:
        _absent(parent, out)
        with _reader(src, name) as saved:
            raw = saved.read()
        media = _media(raw)
        preview = Path('Preview.RPP')
        for path in media:
            if path == name or path.parts[0].casefold() == preview.name.casefold():
                raise ValueError('FILE conflicts with project name')
            with _reader(src, path):
                pass
        if execute:
            os.mkdir(out.name, 0o700, dir_fd=parent)
            with _directory(Path(out.name), parent) as root:
                for path in media:
                    with _reader(src, path) as stream:
                        digest = hashlib.file_digest(stream, 'sha256').digest()
                        stream.seek(0)
                        _write_verified(root, path, stream, digest)
                _write_verified(root, preview, io.BytesIO(raw), hashlib.sha256(raw).digest())
    return dict(project_path=str(project), preview_path=str(out / preview),
                media=list(map(str, media)), executed=execute, verified=execute)


def _snapshot(src, name):
    with _reader(src, name) as stream:
        raw = stream.read()
    for line in raw.splitlines():
        fields = line.split()
        if fields and fields[0].upper() == b'RECORD_PATH':
            if not 2 <= len(fields) <= 3 or any(
                value not in (b'Media', b'"Media"', b'""') for value in fields[1:]
            ):
                raise ValueError('RECORD_PATH must be empty or Media')
    hashes = {str(name): hashlib.sha256(raw).hexdigest()}
    media = _media(raw)
    for path in sorted(media):
        if path.parts[0].casefold() in {name.name.casefold(), 'branch.json'}:
            raise ValueError('FILE conflicts with branch metadata or project')
        with _reader(src, path) as stream:
            hashes[str(path)] = hashlib.file_digest(stream, 'sha256').hexdigest()
    payload = json.dumps(hashes, sort_keys=True, separators=(',', ':')).encode()
    revision = hashlib.sha256(payload).hexdigest()
    return raw, hashes, revision


def branch_song(project_path: str, output_dir: str, execute: bool = False,
                expected_revision: str = '') -> dict:
    """Plan an offline branch of a saved RPP. To copy, repeat with execute=true
    and the plan's parent_revision as expected_revision. No unsaved edits or plugins.

    Distinct relative SOURCE FILE paths are copied once. Projects with no media
    files are valid and copy no audio. A failed checksum removes that file and
    does not publish the project. An incomplete folder is never reused.
    """
    project, out = _saved_target(project_path, output_dir, execute)
    name = Path(project.name)
    with _directory(project.parent) as src, _directory(out.parent) as parent:
        _absent(parent, out)
        raw, hashes, revision = _snapshot(src, name)
        media = sorted(set(hashes) - {str(name)})
        if execute:
            if expected_revision != revision:
                raise ValueError('Missing or stale parent revision; plan again')
            os.mkdir(out.name, 0o700, dir_fd=parent)
            with _directory(Path(out.name), parent) as root:
                for path in media:
                    with _reader(src, Path(path)) as stream:
                        _write_verified(root, Path(path), stream, bytes.fromhex(hashes[path]))
                receipt = json.dumps(dict(version=1, project=name.name, sha256=hashes,
                                          parent_revision=revision), sort_keys=True).encode()
                _write_verified(root, Path('branch.json'), io.BytesIO(receipt),
                                hashlib.sha256(receipt).digest())
                if _snapshot(src, name)[2] != revision:
                    raise ValueError('Source changed during copy; plan again')
                _write_verified(root, name, io.BytesIO(raw), bytes.fromhex(hashes[str(name)]))
    return dict(branch_path=str(out / name), media=media, parent_revision=revision,
                executed=execute, verified=execute)


def _saved_project(project_path):
    project = Path(project_path)
    if project.suffix.lower() != '.rpp' or not project.name:
        raise ValueError('Expected a saved .rpp')
    if '..' in project.parts:
        raise ValueError('No path traversal')
    return project


def _read_saved(project):
    with _directory(project.parent) as src, _reader(src, Path(project.name)) as saved:
        return saved.read()


def _whole_number(token):
    if not re.fullmatch(r'[+-]?\d+', token):
        raise ValueError(f'Invalid number: {token}')
    return int(token)


def _tempo_line(rest):
    tokens = rest.split()
    if len(tokens) < 3:
        raise ValueError('Invalid TEMPO')
    values = []
    for token in tokens:
        values.append(_whole_number(token) if re.fullmatch(r'[+-]?\d+', token) else float(token))
    return values


def _marker_line(rest):
    """Return the marker entry, whether the line is a region (flags bit 0 set),
    and whether any token follows the flags.

    Flags are the first token after the name. Missing flags mean a marker.
    The tokens after the flags are not interpreted or returned.
    """
    fields = rest.split(maxsplit=2)
    if len(fields) < 2:
        raise ValueError('Invalid MARKER')
    name, flags = '', []
    if len(fields) == 3:
        name = _file_name(fields[2])
        quotes = 2 if fields[2][0] in "\"'`" else 0
        flags = fields[2][len(name) + quotes:].split(maxsplit=1)
    region = bool(flags and re.fullmatch(r'[+-]?\d+', flags[0]) and int(flags[0]) & 1)
    return dict(id=_whole_number(fields[0]), position=float(fields[1]), name=name), region, len(flags) > 1


def _hex_byte(token):
    if not re.fullmatch(r'[0-9a-fA-F]{2}', token):
        raise ValueError('Invalid MIDI byte')
    return int(token, 16)


def _limit_notes(item, reason):
    item['notes'] = None
    item['notes_limit'] = reason


def _midi_event(item, state, rest):
    """Accumulate REAPER event deltas. Note-on velocity 0 is a note-off."""
    if item['notes_limit']:
        return
    tokens = rest.split()
    if len(tokens) not in (3, 4) or not re.fullmatch(r'\d+', tokens[0]):
        _limit_notes(item, 'event')
        return
    try:
        status, data1, *tail = (_hex_byte(token) for token in tokens[1:])
        if not tail and status & 0xF0 not in (0xC0, 0xD0):
            raise ValueError('Missing MIDI data byte')
        data2 = tail[0] if tail else None
    except ValueError:
        _limit_notes(item, 'event')
        return
    state['tick'] += int(tokens[0])
    state['events'] += 1
    tick = state['tick']
    kind, channel = status & 0xF0, status & 0x0F
    active = state['active']
    key = (channel, data1)
    if kind == 0x90 and data2:
        sounding = active.setdefault(key, [])
        if sounding:
            _limit_notes(item, 'ambiguous-note')
            return
        sounding.append((tick, data2))
    elif kind in (0x80, 0x90):
        sounding = active.get(key) or []
        if not sounding:
            _limit_notes(item, 'unmatched-note')
            return
        start, velocity = sounding.pop(0)
        item['notes'].append(dict(
            pitch=data1, channel=channel, velocity=velocity, start=start, end=tick))
    elif kind == 0xB0 and data1 in (0x78, 0x7B):
        for (ch, pitch), sounding in list(active.items()):
            if ch != channel:
                continue
            while sounding:
                start, velocity = sounding.pop(0)
                item['notes'].append(dict(
                    pitch=pitch, channel=ch, velocity=velocity, start=start, end=tick))


def _close_midi(item, state):
    if item['notes_limit']:
        item['notes'] = None
        return
    if state['pooled'] and not state['events']:
        _limit_notes(item, 'pooled')
    elif state['events'] and item['ppq'] is None:
        _limit_notes(item, 'timing')
    elif any(state['active'].values()):
        _limit_notes(item, 'unmatched-note')
    else:
        item['notes'].sort(key=lambda note: (
            note['start'], note['end'], note['channel'], note['pitch']))


def _arrangement(raw):
    """Tempo lines, markers, track names and item placement. Plugins are ignored."""
    stack, tracks, track_stack = [], [], []
    item = None
    iguid_seen = False
    sources = []
    midi = None
    midi_seen = 0
    tempo, markers, section_markers, region_starts = [], [], [], []
    region_ids = set()
    region_lines = {}
    tempo_envelope, tempo_envelope_lines = False, []
    envelope_depth = 0
    closed = False
    for number, line in enumerate(raw.decode('utf-8-sig', 'surrogateescape').splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        error = f'Invalid RPP chunk at line {number}'
        if closed or '\0' in line:
            raise ValueError(error)
        if envelope_depth:
            # Nested chunks are uninterpreted; only the envelope's own closer ends it.
            # A self-closing line opens nothing.
            if not (line.startswith('<') and line.endswith('>')):
                envelope_depth += line.startswith('<') - (line == '>')
            if envelope_depth:
                tempo_envelope_lines.append(line)  # Compared only; never returned.
                continue
        fields = line.split(maxsplit=1)
        key, rest = fields[0], fields[1] if len(fields) == 2 else ''
        if key.startswith('<'):
            tag = key[1:]
            if line.endswith('>') or not re.fullmatch(r'[A-Za-z0-9_:.+-]+', tag):
                raise ValueError(error)
            if (not stack) != (tag == 'REAPER_PROJECT'):
                raise ValueError(error)
            if tag in _PARENTS and stack[-1] not in _PARENTS[tag]:
                raise ValueError(f'{error}: misplaced {tag} in {stack[-1]}')
            if tag == 'TEMPOENVEX':
                tempo_envelope, envelope_depth = True, 1
                if rest:
                    # Uninterpreted header tokens; a tuple never equals an inner line.
                    tempo_envelope_lines.append(('header', rest))
            if tag == 'TRACK':
                track_stack.append(dict(name='', items=[]))
                tracks.append(track_stack[-1])
                item, sources, midi, midi_seen = None, [], None, 0
                iguid_seen = False
            elif tag == 'ITEM':
                item = dict(position=None, length=None, name='', mute=0, sources=[],
                            notes=[], notes_limit=None, ppq=None, iguid=None)
                track_stack[-1]['items'].append(item)
                sources, midi, midi_seen = [], None, 0
                iguid_seen = False
            elif tag == 'SOURCE':
                source_type = rest.split(maxsplit=1)[0] if rest else ''
                sources.append(dict(type=source_type, file=''))
                if item is not None:
                    item['sources'].append(sources[-1])
                    if source_type == 'MIDI':
                        midi_seen += 1
                if midi is not None and item is not None:
                    _limit_notes(item, 'nested')
                    midi = None
                elif source_type == 'SECTION' and item is not None:
                    _limit_notes(item, 'section')
                    midi = None
                elif source_type == 'MIDI' and item is not None and item['notes_limit'] is None:
                    if midi_seen > 1 or item['notes'] or item['ppq'] is not None:
                        _limit_notes(item, 'multiple-sources')
                    else:
                        midi = dict(tick=0, active={}, events=0, pooled=False)
                else:
                    midi = None
            elif tag in {'X', 'x'} and midi is not None and item is not None:
                _limit_notes(item, 'sysex')
            stack.append(tag)
        elif not stack:
            raise ValueError(error)
        elif key.startswith('>'):
            if line != '>':
                raise ValueError(error)
            tag = stack.pop()
            closed = not stack
            if tag == 'TRACK' and track_stack:
                track_stack.pop()
                item, sources, midi, midi_seen = None, [], None, 0
            elif tag == 'ITEM':
                # Timing flags can precede the source, including MIDI inside SECTION.
                if item is not None and not midi_seen and item['notes_limit']:
                    item.update(notes=[], notes_limit=None)
                item, sources, midi, midi_seen = None, [], None, 0
            elif tag == 'SOURCE' and sources:
                if midi is not None and item is not None:
                    _close_midi(item, midi)
                sources.pop()
                midi = None
        elif key == 'FILE':
            if stack[-1] != 'SOURCE' or not rest or not sources or sources[-1]['file']:
                raise ValueError(error)
            sources[-1]['file'] = _file_name(rest)
            if midi is not None and item is not None:
                _limit_notes(item, 'external-file')
        elif midi is not None and item is not None and stack[-1] == 'SOURCE' and key in {'E', 'e'}:
            _midi_event(item, midi, rest)
        elif midi is not None and item is not None and stack[-1] == 'SOURCE' and key == 'HASDATA':
            tokens = rest.split()
            if (len(tokens) < 3 or tokens[2] != 'QN' or tokens[0] not in {'0', '1'}
                    or not re.fullmatch(r'\d+', tokens[1]) or int(tokens[1]) <= 0
                    or item['ppq'] is not None):
                _limit_notes(item, 'timing')
            else:
                item['ppq'] = int(tokens[1])
        elif midi is not None and stack[-1] == 'SOURCE' and key == 'POOLEDEVTS':
            midi['pooled'] = True
        elif item is not None and stack[-1] in {'ITEM', 'TAKE'} and key == 'SOFFS':
            if not rest or float(rest.split(maxsplit=1)[0]) != 0:
                _limit_notes(item, 'offset')
        elif item is not None and stack[-1] in {'ITEM', 'TAKE'} and key == 'PLAYRATE':
            if not rest or float(rest.split(maxsplit=1)[0]) != 1:
                _limit_notes(item, 'rate')
        elif stack[-1] == 'REAPER_PROJECT' and key == 'TEMPO':
            tempo.append(_tempo_line(rest))
        elif stack[-1] == 'REAPER_PROJECT' and key == 'MARKER':
            marker, region, tailed = _marker_line(rest)
            markers.append(marker)
            if not region:
                section_markers.append(marker)
            else:
                region_ids.add(marker['id'])
                region_lines.setdefault(marker['id'], []).append((marker, tailed))
                if marker['name']:
                    region_starts.append(marker)
        elif stack[-1] == 'TRACK' and key == 'NAME':
            track_stack[-1]['name'] = _file_name(rest) if rest else ''
        elif item is not None and stack[-1] == 'ITEM' and key == 'NAME':
            item['name'] = _file_name(rest) if rest else ''
        elif item is not None and stack[-1] == 'ITEM' and key == 'IGUID':
            tokens = rest.split()
            if iguid_seen:
                item['iguid'] = None
            else:
                iguid_seen = True
                item['iguid'] = (tokens[0].upper()
                                 if len(tokens) == 1 and _GUID.fullmatch(tokens[0]) else None)
        elif item is not None and stack[-1] == 'ITEM' and key in {'POSITION', 'LENGTH'}:
            if not rest:
                raise ValueError(error)
            item[key.lower()] = float(rest.split(maxsplit=1)[0])
        elif item is not None and stack[-1] == 'ITEM' and key == 'MUTE':
            if not rest:
                raise ValueError(error)
            item['mute'] = _whole_number(rest.split(maxsplit=1)[0])
    if not closed:
        raise ValueError('Missing or unclosed REAPER_PROJECT chunk')
    item_iguids = []
    for track in tracks:
        track_iguids = []
        for entry in track['items']:
            track_iguids.append(entry.pop('iguid', None))
        item_iguids.append(track_iguids)
    return dict(tempo=tempo, tempo_envelope=tempo_envelope,
                tempo_envelope_lines=tempo_envelope_lines, markers=markers,
                section_markers=section_markers, region_starts=region_starts,
                region_ids=region_ids, region_lines=region_lines, tracks=tracks, item_iguids=item_iguids)


def _replace(path, left, right, diffs):
    diffs.append(dict(path=path, left=left, right=right))


def _diff_entries(path, left, right, diffs, fields):
    shared = []
    for index in range(max(len(left), len(right))):
        here = f'{path}[{index}]'
        if index >= len(left) or index >= len(right):
            _replace(here, left[index] if index < len(left) else None,
                     right[index] if index < len(right) else None, diffs)
            continue
        shared.append(index)
        for field in fields:
            if left[index][field] != right[index][field]:
                _replace(f'{here}.{field}', left[index][field], right[index][field], diffs)
    return shared


def _arrangement_diff(left, right):
    diffs = []
    if left['tempo'] != right['tempo']:
        _replace('tempo', left['tempo'], right['tempo'], diffs)
    if left['tempo_envelope'] != right['tempo_envelope']:
        _replace('tempo_envelope', left['tempo_envelope'], right['tempo_envelope'], diffs)
    elif left['tempo_envelope_lines'] != right['tempo_envelope_lines']:
        diffs.append(dict(path='tempo_envelope_contents', left=None, right=None, limit='unlisted'))
    _diff_entries('markers', left['markers'], right['markers'], diffs, ('id', 'position', 'name'))
    for index in _diff_entries('tracks', left['tracks'], right['tracks'], diffs, ('name',)):
        _diff_entries(f'tracks[{index}].items', left['tracks'][index]['items'],
                      right['tracks'][index]['items'], diffs,
                      ('position', 'length', 'name', 'mute', 'sources', 'notes', 'notes_limit', 'ppq'))
    return diffs


def _number(token):
    if not re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)', token):
        return None
    return float(token)


def _track_mix(raw):
    """Fader, mute and track FX chain. Plugin bodies are hashed, never returned."""
    stack = []
    tracks: list[dict] = []
    track = None
    chain = None
    plugin: dict | None = None
    last = None
    closed = False
    for number, line in enumerate(raw.decode('utf-8-sig', 'surrogateescape').splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        error = f'Invalid RPP chunk at line {number}'
        if closed or '\0' in line:
            raise ValueError(error)
        if stack[1:2] == ['TEMPOENVEX'] and line.startswith('<') and line.endswith('>'):
            continue  # One uninterpreted envelope line; it opens nothing.
        fields = line.split(maxsplit=1)
        key, rest = fields[0], fields[1] if len(fields) == 2 else ''
        if key.startswith('<'):
            tag = key[1:]
            if line.endswith('>') or not re.fullmatch(r'[A-Za-z0-9_:.+-]+', tag):
                raise ValueError(error)
            if tag == 'TRACK' and stack == ['REAPER_PROJECT']:
                token = rest.split(maxsplit=1)[0] if rest else ''
                track = dict(name='', guid=token.upper() if _GUID.fullmatch(token) else None,
                             level=1.0, level_ok=True, mute=0, mute_ok=True,
                             volpan=False, mutesolo=False, fx_bypass=False,
                             fx_bypass_ok=True, fx_seen=False, fx=[], fx_limit=None)
                tracks.append(track)
                chain = plugin = last = None
            elif (tag == 'FXCHAIN' and track is not None and chain is None and plugin is None
                    and stack == ['REAPER_PROJECT', 'TRACK']):
                chain = dict(pending=None, plugins=[], limit=None, extra=[], capture=None)
            elif (tag in _PLUGINS and chain is not None and plugin is None
                    and chain.get('capture') is None
                    and stack == ['REAPER_PROJECT', 'TRACK', 'FXCHAIN']):
                pending = chain['pending']
                # JS headers identify a script file, not a display name.
                reference = _plugin_reference(rest, tag)
                plugin = dict(name=tag if tag == 'JS' else reference, fxid=None,
                              lines=[reference] if tag == 'JS' else [],
                              bypass=False, offline=False, bypass_ok=pending != 'invalid')
                if isinstance(pending, dict):
                    plugin['bypass'] = pending['bypass']
                    plugin['offline'] = pending['offline']
                chain['pending'] = None
                last = None
            elif (chain is not None and plugin is None and chain.get('capture') is None
                    and stack == ['REAPER_PROJECT', 'TRACK', 'FXCHAIN']):
                chain['capture'] = tag
                chain['capture_lines'] = [line]
                chain['capture_extra'] = tag not in {'PARMENV', 'COMMENT'}
            elif chain is not None and chain.get('capture') and plugin is None:
                chain['capture_lines'].append(line)
            elif plugin is not None:
                plugin['lines'].append(line)
            stack.append(tag)
        elif not stack:
            raise ValueError(error)
        elif key.startswith('>'):
            if line != '>':
                raise ValueError(error)
            tag = stack.pop()
            if (chain is not None and chain.get('capture') == tag
                    and stack == ['REAPER_PROJECT', 'TRACK', 'FXCHAIN']):
                text = '\n'.join(chain['capture_lines'])
                if chain.get('capture_extra') or last is None:
                    chain['extra'].append(text)
                else:
                    last['lines'].append(text)
                chain['capture'] = None
            elif chain is not None and chain.get('capture') and plugin is None:
                chain['capture_lines'].append('>')
            elif (plugin is not None and tag in _PLUGINS
                    and stack == ['REAPER_PROJECT', 'TRACK', 'FXCHAIN']):
                plugin['index'] = len(chain['plugins'])
                chain['plugins'].append(plugin)
                last = plugin
                plugin = None
            elif tag == 'FXCHAIN' and chain is not None and stack == ['REAPER_PROJECT', 'TRACK']:
                if chain['pending'] is not None:
                    chain['limit'] = chain['limit'] or 'bypass'
                for item in chain['plugins']:
                    item['state'] = hashlib.sha256(
                        '\n'.join(item['lines']).encode('utf-8', 'surrogateescape')).hexdigest()
                track['fx'] = chain['plugins']
                track['fx_extra'] = None
                if chain['extra']:
                    track['fx_extra'] = hashlib.sha256(
                        '\n'.join(chain['extra']).encode('utf-8', 'surrogateescape')).hexdigest()
                track['fx_limit'] = chain['limit']
                chain = None
                last = None
            if tag == 'TRACK' and stack == ['REAPER_PROJECT']:
                track = chain = plugin = last = None
            closed = not stack
        elif chain is not None and chain.get('capture') and plugin is None:
            chain['capture_lines'].append(line)
        elif plugin is not None:
            if stack[-1] in _PLUGINS and key == 'FLOATPOS':
                continue
            if stack[-1] in _PLUGINS and key == 'FXID' and rest:
                token = _file_name(rest)
                if plugin['fxid'] is None and _GUID.fullmatch(token):
                    plugin['fxid'] = token.upper()
                    continue
            plugin['lines'].append(line)
        elif chain is not None and plugin is None and stack[-1] == 'FXCHAIN' and key == 'FLOATPOS':
            pass
        elif (chain is not None and plugin is None and stack[-1] == 'FXCHAIN'
                and key == 'FXID' and rest):
            token = _file_name(rest)
            if last is not None and last['fxid'] is None and _GUID.fullmatch(token):
                last['fxid'] = token.upper()
            elif last is not None:
                last['lines'].append(line)
            else:
                chain['extra'].append(line)
        elif (chain is not None and plugin is None and stack[-1] == 'FXCHAIN'
                and key in {'WAK', 'PARM_TCP'}):
            if last is not None:
                last['lines'].append(line)
            else:
                chain['extra'].append(line)
        elif chain is not None and stack[-1] == 'FXCHAIN' and key == 'BYPASS':
            last = None
            parts = rest.split()
            valid = (len(parts) == 3 and parts[0] in {'0', '1'} and parts[1] in {'0', '1'}
                     and re.fullmatch(r'[+-]?\d+', parts[2]))
            if chain['pending'] is not None or not valid:
                chain['pending'] = 'invalid'
            else:
                chain['pending'] = dict(bypass=parts[0] == '1', offline=parts[1] == '1')
        elif track is not None and stack == ['REAPER_PROJECT', 'TRACK']:
            if key == 'NAME':
                track['name'] = _file_name(rest) if rest else ''
            elif key == 'TRACKID' and track['guid'] is None and rest:
                token = _file_name(rest)
                if _GUID.fullmatch(token):
                    track['guid'] = token.upper()
            elif key == 'VOLPAN':
                if track['volpan']:
                    track['level_ok'] = False
                else:
                    track['volpan'] = True
                    parts = rest.split()
                    value = _number(parts[0]) if parts else None
                    if value is None:
                        track['level_ok'] = False
                    else:
                        track['level'] = value
            elif key == 'MUTESOLO':
                if track['mutesolo']:
                    track['mute_ok'] = False
                else:
                    track['mutesolo'] = True
                    parts = rest.split()
                    if not parts or parts[0] not in {'0', '1'}:
                        track['mute_ok'] = False
                    else:
                        track['mute'] = int(parts[0])
            elif key == 'FX':
                if track['fx_seen']:
                    track['fx_bypass_ok'] = False
                else:
                    track['fx_seen'] = True
                    flag = rest.split()[:1]
                    if flag == ['0']:
                        track['fx_bypass'] = True
                    elif flag != ['1']:
                        track['fx_bypass_ok'] = False
    if not closed:
        raise ValueError('Missing or unclosed REAPER_PROJECT chunk')
    for index, item in enumerate(tracks):
        item['index'] = index
        for plugin in item['fx']:
            plugin.pop('lines', None)
    return tracks


def _unique(items, key_of):
    grouped = {}
    for item in items:
        key = key_of(item)
        if key is not None:
            grouped.setdefault(key, []).append(item)
    return {key: group[0] for key, group in grouped.items() if len(group) == 1}


def _classify(left, right, identity, sig):
    """Pair matches, then separate definite endpoints from changed ambiguous groups."""
    used_l, used_r, pairs = set(), set(), []

    def take(pool_l, pool_r, key_of):
        found_l, found_r = _unique(pool_l, key_of), _unique(pool_r, key_of)
        for key, src in found_l.items():
            dst = found_r.get(key)
            if dst is None:
                continue
            pairs.append((src, dst))
            used_l.add(id(src))
            used_r.add(id(dst))

    take(left, right, lambda item: item.get(identity))
    remain_l = [item for item in left if id(item) not in used_l]
    remain_r = [item for item in right if id(item) not in used_r]
    take(remain_l, remain_r, lambda item: item.get('name') or None)
    # Count before filtering: a name match must not make a repeated ID unique.
    unique_ids = _unique(left + right, lambda item: item.get(identity))
    groups = {}
    for side, items, used in ((0, remain_l, used_l), (1, remain_r, used_r)):
        for item in items:
            if id(item) not in used:
                groups.setdefault(item['name'], ([], []))[side].append(item)

    endpoints, conflicts = [], []
    for name, (before, after) in groups.items():
        if before and after:
            if list(map(sig, before)) != list(map(sig, after)):
                conflicts.append(name)
            continue
        group = before or after
        change = 'removed' if before else 'added'
        unresolved = False
        for item in group:
            if len(group) == 1 or item.get(identity) in unique_ids:
                endpoints.append((item, change))
            else:
                unresolved = True
        if unresolved:
            conflicts.append(name)
    return pairs, endpoints, conflicts


def _fx_sig(plugin):
    bypass = plugin['bypass'] if plugin['bypass_ok'] else None
    offline = plugin['offline'] if plugin['bypass_ok'] else None
    # Grouping unmatched inserts by name must not erase their chain positions.
    return (plugin['index'], plugin['name'], bypass, offline, plugin['state'])


def _track_sig(track):
    return (
        track['index'], track['name'],
        track['level'] if track['level_ok'] else None,
        track['mute'] if track['mute_ok'] else None,
        track['fx_bypass'] if track['fx_bypass_ok'] else None,
        track['fx_limit'],
        tuple(_fx_sig(plugin) for plugin in track['fx']),
    )


def _fx_changes(left, right):
    changes = []
    pairs, endpoints, conflicts = _classify(left, right, 'fxid', _fx_sig)
    for src, dst in pairs:
        item = dict(name=src['name'] or dst['name'])
        if src['name'] != dst['name']:
            item['display_name'] = dict(left=src['name'], right=dst['name'])
        if src['index'] != dst['index']:
            item['order'] = dict(left=src['index'], right=dst['index'])
        if not src['bypass_ok'] or not dst['bypass_ok']:
            item['limit'] = 'bypass'
        else:
            if src['bypass'] != dst['bypass']:
                item['bypass'] = dict(left=src['bypass'], right=dst['bypass'])
            if src['offline'] != dst['offline']:
                item['offline'] = dict(left=src['offline'], right=dst['offline'])
        if src['state'] != dst['state']:
            item['state_changed'] = True
        if set(item) - {'name'}:
            changes.append(item)
    changes.extend(_endpoint(item, change) for item, change in endpoints)
    return changes, conflicts


def _endpoint(item, change):
    return dict(name=item['name'], change=change, order=dict(
        left=item['index'] if change == 'removed' else None,
        right=None if change == 'removed' else item['index']))


def _one_track(item, change):
    """A track that exists on only one side. Plugin bodies are not copied."""
    entry = _endpoint(item, change)
    if item['level_ok']:
        entry['level'] = dict(left=item['level'] if change == 'removed' else None,
                              right=None if change == 'removed' else item['level'])
    else:
        entry['limit'] = 'level'
    if item['mute_ok']:
        entry['mute'] = dict(left=item['mute'] if change == 'removed' else None,
                             right=None if change == 'removed' else item['mute'])
    else:
        entry['limit'] = 'mute' if 'limit' not in entry else 'level-mute'
    if item['fx_limit']:
        entry['fx_limit'] = item['fx_limit']
    elif item['fx']:
        plugins = item['fx']
        unique_ids = _unique(plugins, lambda plugin: plugin.get('fxid'))
        _, endpoints, conflicts = _classify(
            plugins if change == 'removed' else [],
            plugins if change == 'added' else [], 'fxid', _fx_sig)
        definite = [(plugin, side) for plugin, side in endpoints
                    if not plugin.get('fxid') or plugin['fxid'] in unique_ids]
        if conflicts or len(definite) != len(endpoints):
            entry['fx_limit'] = 'ambiguous-identity'
        if definite:
            entry['fx'] = [_endpoint(plugin, side) for plugin, side in definite]
    return entry


def _mix_diff(left, right):
    """Level, mute and FX for tracks paired by unique GUID, otherwise unique name."""
    pairs, endpoints, conflicts = _classify(left, right, 'guid', _track_sig)
    changes = [_one_track(item, change) for item, change in endpoints]
    for name in conflicts:
        changes.append(dict(name=name, limit='ambiguous-identity'))
    for src, dst in pairs:
        entry = dict(name=src['name'] or dst['name'])
        if src['index'] != dst['index']:
            entry['order'] = dict(left=src['index'], right=dst['index'])
        if not src['level_ok'] or not dst['level_ok']:
            entry['limit'] = 'level'
        elif src['level'] != dst['level']:
            entry['level'] = dict(left=src['level'], right=dst['level'])
        if not src['mute_ok'] or not dst['mute_ok']:
            entry['limit'] = 'mute' if 'limit' not in entry else 'level-mute'
        elif src['mute'] != dst['mute']:
            entry['mute'] = dict(left=src['mute'], right=dst['mute'])
        if not src['fx_bypass_ok'] or not dst['fx_bypass_ok']:
            entry['fx_limit'] = 'fx-flag'
        elif src['fx_bypass'] != dst['fx_bypass']:
            entry['fx_bypass'] = dict(left=src['fx_bypass'], right=dst['fx_bypass'])
        if src['fx_limit'] or dst['fx_limit']:
            entry['fx_limit'] = src['fx_limit'] or dst['fx_limit']
        if src.get('fx_extra') != dst.get('fx_extra'):
            entry['fx_limit'] = entry.get('fx_limit') or 'unsupported-fx'
        fx_changes, fx_conflicts = _fx_changes(src['fx'], dst['fx'])
        if fx_conflicts:
            entry['fx_limit'] = 'ambiguous-identity'
        if fx_changes:
            entry['fx'] = fx_changes
        if set(entry) - {'name'}:
            changes.append(entry)
    return dict(identical=not changes, tracks=changes)


def _quarter_metre(tempo):
    """One shared x/4 tempo with no extra map fields. Anything else is not a bar."""
    if len(tempo) != 1 or len(tempo[0]) != 3:
        return None
    bpm, beats, denom = tempo[0]
    if (denom != 4 or isinstance(beats, bool) or not isinstance(beats, int) or beats <= 0
            or isinstance(bpm, bool) or not isinstance(bpm, (int, float))):
        return None
    try:
        bpm = float(bpm)
    except (OverflowError, TypeError, ValueError):
        return None
    if not math.isfinite(bpm) or bpm <= 0:
        return None
    return bpm, beats


# Exact rational beat arithmetic keeps a large float position from rounding to
# an integer beat. The 2**52 ceiling is a conservative limit above which the
# original position may already have lost whole-beat precision as a float.
_MAX_EXACT_BEATS = 2 ** 52
_BEAT_TOLERANCE = Fraction(1, 1000000)


def _source_error(value):
    """Maximum source rounding error for one parsed number, in its own units.

    A correctly rounded float is within half a ULP of the source decimal value.
    Integers are exact. Bool, non-numeric, non-finite and values that overflow a
    float have no usable bound and return None.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if not math.isfinite(value):
            return None
        float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    if isinstance(value, int):
        return Fraction(0)
    return Fraction(math.ulp(value)) / 2


def _source_beat_error(seconds, bpm):
    """Conservative source rounding error in beats, as an exact Fraction.

    Position seconds and BPM are each uncertain by at most their own source
    error. Propagate both through beats = seconds * bpm / 60, including the
    product term, so an on-grid claim is made only when the source precision
    can support it.
    """
    seconds_error = _source_error(seconds)
    bpm_error = _source_error(bpm)
    if seconds_error is None or bpm_error is None:
        return None
    try:
        return (seconds_error * abs(Fraction(bpm))
                + bpm_error * abs(Fraction(seconds))
                + seconds_error * bpm_error) / 60
    except (OverflowError, TypeError, ValueError, ZeroDivisionError):
        return None


def _on_bar(seconds, bpm, beats_per_bar):
    if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
            or seconds < 0):
        return None
    try:
        if not math.isfinite(seconds):
            return None
        beat_seconds = 60.0 / bpm
        if not math.isfinite(beat_seconds) or beat_seconds <= 0:
            return None
        beats = Fraction(seconds) * Fraction(bpm) / 60
    except (OverflowError, TypeError, ValueError, ZeroDivisionError):
        return None
    if abs(beats) > _MAX_EXACT_BEATS:
        return None
    nearest = round(beats)
    remainder = abs(beats - nearest)
    source_error = _source_beat_error(seconds, bpm)
    if source_error is None or remainder + source_error > _BEAT_TOLERANCE:
        return None
    nearest = int(nearest)
    return dict(bar=nearest // beats_per_bar + 1, beat=nearest % beats_per_bar + 1)


def _section_at(markers, seconds):
    eligible = [marker for marker in markers
                if _known_position(marker['position'])
                and marker['position'] <= seconds]
    if not eligible:
        return None
    at = max(marker['position'] for marker in eligible)
    names = {marker['name'] for marker in eligible if marker['position'] == at}
    if len(names) != 1 or '' in names:
        return None
    return names.pop()


def _place_text(place):
    return f"bar {place['bar']} beat {place['beat']}"


def _plain_number(value):
    return format(value, 'g')


def _known_length(value):
    """A finite duration in seconds. Missing or unusable lengths are not guessed."""
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and value >= 0)


def _known_position(value):
    """A finite position in seconds. Missing or unusable positions are not guessed."""
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def _mix_summary(mix):
    """Fader, mute, whole-chain bypass, insert bypass, offline, order, state and an added or removed insert have no bar.

    One-sided fader or mute values stay in the mix report. Whole-chain bypass,
    an insert bypass with both sides known, `state_changed`, offline, a chain
    reorder, or an added or removed insert is summarized. The plugin body is
    not copied. A one-sided chain slot is not called a reorder. An unreadable
    fader and mute together are named `level-mute` with no number and no bar.
    An unreadable mute alone says the mute could not be read, with no number.
    """
    lines = []
    for track in mix['tracks']:
        name = track.get('name') or ''
        if not name:
            continue
        if track.get('limit') == 'level':
            lines.append(dict(
                track=name, change='level', limit='unreadable',
                text=f'{name} level could not be read; this is the track fader, not a bar'))
        elif track.get('limit') == 'level-mute':
            lines.append(dict(
                track=name, change='level-mute', limit='level-mute',
                text=f'{name} level and mute could not be read; this is not a bar'))
        elif track.get('limit') == 'mute':
            lines.append(dict(
                track=name, change='mute', limit='unreadable',
                text=f'{name} mute could not be read; this is the track mute, not a bar'))
        level = track.get('level')
        if isinstance(level, dict) and None not in (level.get('left'), level.get('right')):
            if level['left'] != level['right']:
                lines.append(dict(
                    track=name, change='level', limit='no-position',
                    text=(f"{name} level {_plain_number(level['left'])} to "
                          f"{_plain_number(level['right'])}; this is the track fader, not a bar")))
        mute = track.get('mute')
        if isinstance(mute, dict) and None not in (mute.get('left'), mute.get('right')):
            if mute['left'] != mute['right']:
                lines.append(dict(
                    track=name, change='mute', limit='no-position',
                    text=(f"{name} mute {_plain_number(mute['left'])} to "
                          f"{_plain_number(mute['right'])}; this is the track mute, not a bar")))
        chain = track.get('fx_bypass')
        if (isinstance(chain, dict) and isinstance(chain.get('left'), bool)
                and isinstance(chain.get('right'), bool) and chain['left'] != chain['right']):
            lines.append(dict(
                track=name, change='fx-bypass', limit='no-position',
                text=(f"{name} whole-chain bypass "
                      f"{'on' if chain['left'] else 'off'} to "
                      f"{'on' if chain['right'] else 'off'}; this is not a bar")))
        for plugin in track.get('fx') or []:
            plugin_name = plugin.get('name') or ''
            if not plugin_name:
                continue
            bypass = plugin.get('bypass')
            if (isinstance(bypass, dict)
                    and None not in (bypass.get('left'), bypass.get('right'))
                    and bypass['left'] != bypass['right']
                    and isinstance(bypass['left'], bool) and isinstance(bypass['right'], bool)):
                lines.append(dict(
                    track=name, fx=plugin_name, change='bypass', limit='no-position',
                    text=(f"{name}, {plugin_name} bypass "
                          f"{'on' if bypass['left'] else 'off'} to "
                          f"{'on' if bypass['right'] else 'off'}; "
                          'this is a track insert, not a bar')))
            offline = plugin.get('offline')
            if (isinstance(offline, dict)
                    and None not in (offline.get('left'), offline.get('right'))
                    and offline['left'] != offline['right']
                    and isinstance(offline['left'], bool) and isinstance(offline['right'], bool)):
                lines.append(dict(
                    track=name, fx=plugin_name, change='offline', limit='no-position',
                    text=(f"{name}, {plugin_name} offline "
                          f"{'on' if offline['left'] else 'off'} to "
                          f"{'on' if offline['right'] else 'off'}; "
                          'this is a track insert, not a bar')))
            order = plugin.get('order')
            left_slot, right_slot = (order or {}).get('left'), (order or {}).get('right')
            if (isinstance(left_slot, int) and isinstance(right_slot, int)
                    and not isinstance(left_slot, bool) and not isinstance(right_slot, bool)
                    and left_slot != right_slot):
                lines.append(dict(
                    track=name, fx=plugin_name, change='order', limit='no-position',
                    text=(f"{name}, {plugin_name} order {left_slot} to {right_slot}; "
                          'this is the insert chain, not a bar')))
            if plugin.get('state_changed') is True:
                lines.append(dict(
                    track=name, fx=plugin_name, change='state', limit='no-position',
                    text=(f"{name}, {plugin_name} state changed; "
                          'this is a track insert, not a bar')))
            change = plugin.get('change')
            if change in {'added', 'removed'}:
                lines.append(dict(
                    track=name, fx=plugin_name, change=change, limit='no-position',
                    text=(f"{name}, {plugin_name} {change}; "
                          'this is a track insert, not a bar')))
    return lines


def _one_sided_item_lines(track_name, items, change, markers, metre):
    """Name an item only when the other side of this track has none.

    A bar is stated only for one shared x/4 metre, an on-beat position and one
    named marker on the side that has the item. A different tempo map names the
    item in seconds with `tempo-map`. An off-beat position uses `off-grid`.
    No single marker uses `section`. A non-finite position uses `unreadable`
    and states no number or bar. This is not a move.
    """
    lines = []
    for item in items:
        name = item.get('name') or ''
        position = item.get('position')
        if not name or position is None:
            continue
        entry = dict(track=track_name, item=name, change=change)
        label = f'{track_name}, {name}'
        if not _known_position(position):
            entry.update(
                limit='unreadable',
                text=f'{label} {change}: position could not be read')
            lines.append(entry)
            continue
        if metre is None:
            entry.update(
                limit='tempo-map',
                text=f'{label} {change}: {position} s; musical position was not calculated')
            lines.append(entry)
            continue
        at = _on_bar(position, *metre)
        if at is None:
            entry.update(
                limit='off-grid',
                text=f'{label} {change}: {position} s; musical position was not calculated')
            lines.append(entry)
            continue
        section = _section_at(markers, position)
        if not section:
            entry.update(
                limit='section',
                text=(f'{label} {change}: {position} s; '
                      'no single section marker covers the position'))
            lines.append(entry)
            continue
        entry.update(
            section=section, position=at,
            text=f'{label} {change}, {section}: {_place_text(at)}')
        lines.append(entry)
    return lines


def _iguid_item_lines(ltrack, rtrack, liguids, riguids, left, right, metre):
    """Name added/removed items only when unique valid matching IGUIDs establish identity.

    Every item on both sides needs one valid IGUID, each side's IGUIDs must be
    unique, and at least one IGUID must match across the snapshots. Otherwise
    the caller keeps the conservative item-count line. A matched item's changed
    length follows those lines, in left-side file order.
    """
    if len(liguids) != len(ltrack['items']) or len(riguids) != len(rtrack['items']):
        return None
    if any(iguid is None for iguid in liguids + riguids):
        return None
    if len(set(liguids)) != len(liguids) or len(set(riguids)) != len(riguids):
        return None
    left_ids, right_ids = set(liguids), set(riguids)
    if not left_ids & right_ids:
        return None
    removed = [item for item, iguid in zip(ltrack['items'], liguids)
               if iguid not in right_ids]
    added = [item for item, iguid in zip(rtrack['items'], riguids)
             if iguid not in left_ids]
    if any(not item['name'] or item['position'] is None for item in removed + added):
        return None
    lines = (_one_sided_item_lines(ltrack['name'], removed, 'removed', left['section_markers'], metre)
             + _one_sided_item_lines(ltrack['name'], added, 'added', right['section_markers'], metre))
    right_items = dict(zip(riguids, rtrack['items']))
    for litem, iguid in zip(ltrack['items'], liguids):
        ritem = right_items.get(iguid)
        if ritem is None or not litem['name'] or litem['name'] != ritem['name']:
            continue
        if litem['length'] == ritem['length']:
            continue
        if not litem['sources'] or litem['sources'] != ritem['sources']:
            lines.append(dict(
                track=ltrack['name'], item=litem['name'], change='length', limit='item-identity',
                text=(f"{ltrack['name']}, {litem['name']} length was not compared; "
                      'item identity is uncertain')))
        elif _known_length(litem['length']) and _known_length(ritem['length']):
            lines.append(dict(
                track=ltrack['name'], item=litem['name'], change='length', limit='duration',
                text=(f"{ltrack['name']}, {litem['name']} length {litem['length']} s "
                      f"to {ritem['length']} s; this is a duration, not a bar")))
        else:
            lines.append(dict(
                track=ltrack['name'], item=litem['name'], change='length', limit='unreadable',
                text=(f"{ltrack['name']}, {litem['name']} length could not be read; "
                      'this is a duration, not a bar')))
    return lines


def _one_sided_region_lines(regions, other_ids, change):
    """Name each region start whose id is not in other_ids, in seconds if readable."""
    seen = set(other_ids)
    lines = []
    for region in regions:
        if region['id'] in seen:
            continue
        seen.add(region['id'])
        if not _known_position(region['position']):
            lines.append(dict(
                region=region['name'], change=change, limit='unreadable',
                text=f"{region['name']} region {change}: position could not be read; this is not a bar"))
            continue
        lines.append(dict(
            region=region['name'], change=change, limit='region',
            text=f"{region['name']} region {change}: {region['position']} s; this is not a bar"))
    return lines


def _region_names(regions):
    """Map each region id to its distinct non-empty names, in file order."""
    names = {}
    for region in regions:
        known = names.setdefault(region['id'], [])
        if region['name'] not in known:
            known.append(region['name'])
    return names


def _renamed_region_lines(left_regions, right_regions):
    """Name each region id with one name per side when those names differ."""
    right_names = _region_names(right_regions)
    lines = []
    for region_id, names in _region_names(left_regions).items():
        others = right_names.get(region_id, [])
        if len(names) != 1 or len(others) != 1 or names == others:
            continue
        lines.append({
            'region': others[0], 'from': names[0], 'change': 'renamed', 'limit': 'region',
            'text': f'{names[0]} region renamed to {others[0]}; this is not a bar'})
    return lines


def _paired_region_ends(region_lines):
    """Map each paired region id to its name and end position, in file order.

    A pair is exactly one line with a tail (the start) and one line with an
    empty name and no tail (the end), and no other region line with that id.
    """
    pairs = {}
    for region_id, entries in region_lines.items():
        starts = [marker for marker, tailed in entries if tailed]
        ends = [marker for marker, tailed in entries if not tailed and not marker['name']]
        if len(entries) == 2 and len(starts) == len(ends) == 1:
            pairs[region_id] = starts[0]['name'], ends[0]['position']
    return pairs


def _region_end_lines(left_lines, right_lines):
    """Name a changed end position, in seconds, for each region id paired on both
    sides under one shared non-empty name."""
    right_pairs = _paired_region_ends(right_lines)
    lines = []
    for region_id, (name, before) in _paired_region_ends(left_lines).items():
        other, after = right_pairs.get(region_id, ('', None))
        if not name or name != other:
            continue
        if before == after:
            continue
        if not (_known_position(before) and _known_position(after)):
            lines.append(dict(
                region=name, change='end', limit='unreadable',
                text=f'{name} region end: position could not be read; this is not a bar'))
            continue
        lines.append(dict(
            region=name, change='end', limit='region',
            text=f'{name} region end: before {before} s; after {after} s; this is not a bar'))
    return lines


def _musician_summary(left, right, mix):
    """Positions observed at corresponding file-order slots. A bar is stated only for one shared x/4 metre; other maps are named, not guessed.

    File order is not item identity. Unequal item counts produce no zipped
    file-order position or length lines at all: only IGUID-established
    added/removed and matched-length lines, or the conservative `item-count`
    line, are reported.
    A named item is added, not a move, when the left side of that track has no items.
    It is removed, not a move, when the right side has no items. A one-sided or
    IGUID-named item with a non-finite position is named with `limit`
    `unreadable` and no number or bar. An equal-count same-named pair with a
    non-finite position is also `unreadable` and states no number or bar.
    A length change with the same sources and item count is seconds, not a bar, even if the position changed.
    A missing or unusable length in that same case says it could not be read and states no number.
    Unequal sources do not state a length; the line says identity is uncertain.
    A longer list, when the other side still has items, names the inserted or
    removed item only when unique valid matching IGUIDs establish identity;
    otherwise it states both counts and does not name the item.
    With that identity, a same-named matched item whose length changed is named
    in seconds with `limit` `duration`, after the added/removed lines, when both
    sources match and both lengths are known. A missing, non-finite or negative
    length there is `unreadable` and states no number. Unequal or empty sources
    there are `item-identity`, even when a length is unusable: the line says the
    length was not compared and states no number.
    """
    metre = (_quarter_metre(left['tempo'])
             if left['tempo'] == right['tempo']
             and not left['tempo_envelope'] and not right['tempo_envelope'] else None)
    lines = []
    if left['tempo_envelope'] != right['tempo_envelope']:
        before, after = ('present' if side['tempo_envelope'] else 'absent'
                         for side in (left, right))
        lines.append(dict(
            change='tempo-envelope', limit='tempo-map',
            text=(f'tempo envelope before {before}; after {after}; '
                  'envelope points are not listed; this is not a bar')))
    elif left['tempo_envelope_lines'] != right['tempo_envelope_lines']:
        lines.append(dict(
            change='tempo-envelope', limit='tempo-map',
            text=('tempo envelope contents differ; '
                  'envelope points are not listed; this is not a bar or a bpm')))
    for index, (ltrack, rtrack) in enumerate(zip(left['tracks'], right['tracks'])):
        if ltrack['name'] != rtrack['name'] or not ltrack['name']:
            continue
        if len(ltrack['items']) == len(rtrack['items']):
            for litem, ritem in zip(ltrack['items'], rtrack['items']):
                if litem['name'] != ritem['name'] or not litem['name']:
                    continue
                label = f"{ltrack['name']}, {litem['name']}"
                if litem['position'] != ritem['position']:
                    entry = dict(track=ltrack['name'], item=litem['name'], change='position')
                    before, after = litem['position'], ritem['position']
                    placed = False
                    if any(p is not None and not _known_position(p)
                           for p in (before, after)):
                        entry.update(
                            limit='unreadable',
                            text=f'{label}: position could not be read')
                        lines.append(entry)
                        placed = True
                    elif not litem['sources'] or litem['sources'] != ritem['sources']:
                        limit, reason = 'item-identity', 'item identity is uncertain'
                    elif metre is None:
                        limit, reason = 'tempo-map', 'musical position was not calculated'
                    else:
                        left_at, right_at = _on_bar(before, *metre), _on_bar(after, *metre)
                        if left_at is None or right_at is None:
                            limit, reason = 'off-grid', 'musical position was not calculated'
                        else:
                            section = _section_at(left['section_markers'], before)
                            if section and section == _section_at(right['section_markers'], after):
                                entry.update(section=section, left=left_at, right=right_at,
                                             text=f"{label}, {section}: before {_place_text(left_at)}; "
                                                  f"after {_place_text(right_at)}")
                                lines.append(entry)
                                placed = True
                            else:
                                limit, reason = 'section', 'no single section marker covers both positions'
                    if not placed:
                        before_text = 'unknown' if before is None else f'{before} s'
                        after_text = 'unknown' if after is None else f'{after} s'
                        entry.update(limit=limit, text=f"{label}: before {before_text}; after {after_text}; {reason}")
                        lines.append(entry)
                if litem['length'] != ritem['length']:
                    same_sources = bool(litem['sources']) and litem['sources'] == ritem['sources']
                    if same_sources and _known_length(litem['length']) and _known_length(ritem['length']):
                        lines.append(dict(
                            track=ltrack['name'], item=litem['name'], change='length', limit='duration',
                            text=(f"{label} length {litem['length']} s to {ritem['length']} s; "
                                  'this is a duration, not a bar')))
                    elif same_sources:
                        lines.append(dict(
                            track=ltrack['name'], item=litem['name'], change='length', limit='unreadable',
                            text=(f'{label} length could not be read; this is a duration, not a bar')))
                    else:
                        lines.append(dict(
                            track=ltrack['name'], item=litem['name'], change='length', limit='item-identity',
                            text=(f'{label} length was not compared; item identity is uncertain')))
        if (ltrack['items'] and rtrack['items']
                and len(ltrack['items']) != len(rtrack['items'])):
            left_n, right_n = len(ltrack['items']), len(rtrack['items'])
            which = ('inserted' if right_n > left_n else 'removed')
            named = _iguid_item_lines(
                ltrack, rtrack, left['item_iguids'][index],
                right['item_iguids'][index], left, right, metre)
            if named is not None:
                lines.extend(named)
            else:
                lines.append(dict(
                    track=ltrack['name'], change='item-count', limit='item-count',
                    left=left_n, right=right_n,
                    text=(f"{ltrack['name']} item count {left_n} to {right_n}; "
                          f'which item was {which} is not named')))
        elif not ltrack['items'] and rtrack['items']:
            lines.extend(_one_sided_item_lines(
                ltrack['name'], rtrack['items'], 'added', right['section_markers'], metre))
        elif ltrack['items'] and not rtrack['items']:
            lines.extend(_one_sided_item_lines(
                ltrack['name'], ltrack['items'], 'removed', left['section_markers'], metre))
    # An empty-name region line still holds its id, so an id on both sides is
    # neither added nor removed. An empty name is never one side of a rename.
    lines.extend(_one_sided_region_lines(left['region_starts'], right['region_ids'], 'removed'))
    lines.extend(_renamed_region_lines(left['region_starts'], right['region_starts']))
    lines.extend(_region_end_lines(left['region_lines'], right['region_lines']))
    lines.extend(_one_sided_region_lines(right['region_starts'], left['region_ids'], 'added'))
    lines.extend(_mix_summary(mix))
    return lines


def compare_versions(left_path: str, right_path: str) -> dict:
    """Report arrangement differences between two saved .rpp files.

    Reads those files only. Does not render audio, open referenced media,
    write a directory, or start REAPER. Embedded MIDI notes are compared by
    pitch, zero-based channel, note-on velocity and start/end ticks. Ticks are
    accumulated from each event delta. A note-on with velocity 0 ends a note.
    Non-zero source offset or playback rate on the item or a take, an external MIDI
    file, sysex (selected or not), a pool with no inline events, a section source,
    overlapping notes on one key, another MIDI source, or a missing note-off sets
    notes to null and names the limit. Those timings are not guessed. Other MIDI
    messages and media bytes are not compared. Arrangement tracks and items are
    matched in file order, not by name or GUID. `mix` reports fader level
    (VOLPAN field 1), mute (MUTESOLO field 1) and track FX changes. FX identity
    is a unique FXID, otherwise a unique displayed name. A reported change is
    the name, chain order, bypass, offline flag, whole-chain FX bypass, or
    `state_changed`. Plugin bodies, window positions and raw bytes are not
    emitted. `FXID` and `FLOATPOS` may follow the plugin block. `FXID` is identity.
    `PARMENV`, `COMMENT` and `WAK` belong to that plugin's state and are not
    returned. Duplicate names without an id set `ambiguous-identity` and are
    not paired. On one-sided tracks, duplicate FX IDs are also ambiguous.
    A track or plugin present on only one side is added or removed.
    A missing VOLPAN is unity, a missing MUTESOLO is unmuted, and
    a missing BYPASS or FX flag is not bypassed. Pan and solo are not compared.
    `summary` does not replace `differences` or `mix`. Before/after positions name the
    track, item, section, bar and beat only when both projects share one TEMPO
    line (bpm, beats per bar, denominator 4), both positions land on a beat, and
    one named marker covers each position. File-order pairing does not establish identity or movement. When the
    item count differs, `limit` is `item-count` and the change is not called a
    move or given a bar. Missing or differing source descriptions instead set
    `item-identity`; matching descriptions do not prove identity or media equality.
    A tempo envelope on either side, a different tempo map, or a shared bpm that is not
    finite, sets `limit` to `tempo-map`. Beat positions are checked with exact
    rational arithmetic, and an on-grid claim also requires the source rounding
    uncertainty of position and tempo to fit inside the 1e-6 beat tolerance, so
    a large finite off-beat position is not rounded onto a beat. An off-beat
    position sets `off-grid`, and no single marker sets `section`. Only markers
    with finite numeric positions can supply a section name; `nan`, `inf` and
    `-inf` markers are ignored. A region (MARKER flags bit 0 set) is not a
    section marker. Those cases do not
    invent a bar. A changed fader or mute names the track and sets `limit` to
    `no-position`.
    An unreadable fader names the track, sets `limit` to `unreadable`, and does
    not invent a number or a bar. An unreadable mute names the track, sets
    `limit` to `unreadable`, and does not invent a number or a bar. When the fader and the mute are both
    unreadable, the line is named `level-mute` and still states no number and
    no bar. Whole-chain bypass names the track with
    `no-position` and does not name a bar. An insert bypass
    with both sides known names the track and plugin and sets `limit` to
    `no-position`. Offline uses that same limit and does not give a bar.
    A chain reorder names both zero-based slots and is not a bar. `state_changed`
    uses the same limit and the word state, not the plugin body. An added or
    removed insert is named the same way. A named item is summarized as added
    when that same-named track has no items on the left, and as removed when it
    has no items on the right. Its section, bar and
    beat are stated only when both projects share one x/4 tempo, the position
    lands on a beat, and one named marker on the side with the item covers it.
    Otherwise `limit` is `tempo-map`, `off-grid` or `section`, the position is
    in seconds, and no bar is invented. A one-sided or IGUID-named item with a
    non-finite position uses `limit` `unreadable` and states no number or bar.
    An equal-count same-named pair with a non-finite position is also
    `unreadable` and states no number or bar.
    The source file is not copied and the line is not a move. A same-named pair
    with the same item count and the same source description reports a changed
    length in seconds, whether or not the position changed. `limit` is
    `duration`. That line is not a bar and not a move.
    A missing, non-finite or negative length in that same case is named with
    `limit` `unreadable` and no number. Unequal sources get no duration: the line
    says item identity is uncertain and states no number. A different item count
    produces no zipped file-order position or length line. When both sides of a
    same-named track still have items and the counts differ, the summary names
    the inserted or removed item only when every item has a valid IGUID, each
    side's IGUIDs are unique, and at least one IGUID matches across the
    snapshots. Otherwise it states both counts and does not name which item was
    inserted or removed. That line is not a move and not a bar. Under the same
    IGUID rules, an item matched on both sides with the same name and the same
    non-empty source description reports a changed length in seconds with
    `limit` `duration`, after any added or removed lines and in left-side file
    order. Its position change is not reported. If either length is missing,
    non-finite or negative, that line has `limit` `unreadable` and no number.
    If the source descriptions are unequal or empty, that line instead has
    `limit` `item-identity`, says the length was not compared because item
    identity is uncertain, and states no number, even when a length is unusable.
    A region start (a region line with a non-empty name) whose id is not on
    any region line on the left, including an empty-name line, is named as
    added, in seconds, with `limit` `region`, after any item lines and in
    right-side file order. A region start on the left whose id is not on any
    region line on the right is named as removed in the same way, in left-side
    file order and before the added lines. Those lines are not a bar, a section
    or a move. A non-finite region start has `limit` `unreadable` instead and
    states no number. An empty name on a shared id is not added, not removed
    and not renamed, and `summary` states nothing for it unless it is the
    paired end below. A region id with
    exactly one distinct non-empty name on each side is named as renamed when
    those names differ, with `from` as the left name and `limit` `region`,
    after the removed lines and before the added lines, in left-side file
    order. That line states no position and is not a bar. The same name on both
    sides, or two different non-empty names for the id on either side, gives
    no rename line. A region end is named, with `change` `end` and `limit`
    `region`, as its before and after positions in seconds only when both
    sides have the documented pair for that id and the same single non-empty
    name, and the end positions differ. The pair is exactly one region line
    with tokens after its flags (the start) and one region line with an empty
    name and nothing after its flags (the end), with no other region line for
    that id. The tokens after the flags are not interpreted or returned.
    Equal end positions state nothing: `inf` and `-inf` compare equal to
    themselves and state nothing. If the end positions are not equal and either
    is missing or non-finite, `limit` is `unreadable` and no number is stated.
    `nan` does not equal `nan`, so two `nan` ends are not equal, `limit` is
    `unreadable`, no number is stated, and the projects are not identical. End lines come after the renamed lines and before the
    added lines, in left-side file order, and no bar is invented. A region
    end is not stated when the names differ: the rename line, if any, states
    no position and no end, and is not a bar. A region end is not stated when
    the named line has no tokens after its flags, including when both sides
    share that single non-empty name and the empty-name line's position
    changed: `summary` states no end, no number and no bar, and the position
    change remains in `differences`. A region end is not stated when only one
    side has the documented pair, whether that pair is on the left or the
    right: `summary` states no end, no number and no bar, and the one-sided
    marker remains in `differences`. A TEMPOENVEX chunk on only one side is
    named first, with `change` `tempo-envelope` and `limit` `tempo-map`, as
    absent or present before and after, and `differences` gains a
    `tempo_envelope` entry holding only booleans. That line is not a bar, and
    envelope points are never copied. When both sides have a chunk, any tokens
    after the tag on its opening line are one uninterpreted header, compared
    apart from its non-blank stripped inner lines, in file order. The same text
    in a header and in an inner line is contents that differ. The opening-line
    tokens are not a bar or a bpm, and an opening line with none adds nothing.
    A nested closer inside TEMPOENVEX does not end the
    envelope, and the following line is not a project tempo or a bpm. The
    envelope's own closer still ends it. A self-closing line inside TEMPOENVEX
    does not keep the envelope open, and a TEMPO line after the envelope's own
    closer remains a project tempo. Equal lines add nothing. Different lines are named
    first, with the same `change` and `limit`, as contents that differ and as
    not a bar or a bpm, and `differences` gains a `tempo_envelope_contents` entry with null
    sides and `limit` `unlisted`. The lines are not listed or hashed, and no
    bar or bpm is invented. Not yet: reading a tempo envelope as bars or bpm.
    """
    left, right = _saved_project(left_path), _saved_project(right_path)
    left_raw, right_raw = _read_saved(left), _read_saved(right)
    left_arr, right_arr = _arrangement(left_raw), _arrangement(right_raw)
    differences = _arrangement_diff(left_arr, right_arr)
    mix = _mix_diff(_track_mix(left_raw), _track_mix(right_raw))
    return dict(left_path=str(left), right_path=str(right), identical=not differences,
                differences=differences, mix=mix,
                summary=_musician_summary(left_arr, right_arr, mix))


def _checkpoint_project(name):
    if (not isinstance(name, str) or Path(name).name != name or ':' in name
            or '\\' in name or Path(name).suffix.lower() != '.rpp'):
        raise ValueError('Invalid checkpoint project')
    return Path(name)


def _alias_key(name: str):
    path = Path(name.replace('\\', '/'))
    return tuple(unicodedata.normalize('NFC', part).casefold() for part in path.parts)


def _reject_aliases(names):
    """Reject spellings that are not identical but match by case or normalization."""
    seen = {}
    for name in names:
        key = _alias_key(name)
        prior = seen.get(key)
        if prior is not None and prior != name:
            raise ValueError(f'Ambiguous path alias: {prior} and {name}')
        seen.setdefault(key, name)


def _discard_created(parent, name, root):
    """Roll back only recorded entries, children first, without scanning the tree."""
    _check_entry(parent, name, os.fstat(root))
    for path, expected in reversed(root.created.items()):
        with _directory(path.parent, root) as folder:
            _check_entry(folder, path.name, expected)
            remove = os.rmdir if stat.S_ISDIR(expected.st_mode) else os.unlink
            remove(path.name, dir_fd=folder)
    _check_entry(parent, name, os.fstat(root))
    os.rmdir(name, dir_fd=parent)


def _copy_into_new(parent, name, write):
    """Keep the new directory pinned through publication and rollback."""
    ready = False
    made = False
    try:
        os.mkdir(name, 0o700, dir_fd=parent)
        made = True
        created = os.stat(name, dir_fd=parent, follow_symlinks=False)
        with _directory(Path(name), parent) as fd:
            if not os.path.samestat(created, os.fstat(fd)):
                raise OSError(f'Copy destination changed: {name}')
            root = _CopyRoot(fd)
            ready = True
            try:
                write(root)
                _check_entry(parent, name, created)
            except BaseException as original:
                try:
                    _discard_created(parent, name, root)
                except BaseException as cleanup:
                    raise OSError(f'Incomplete directory remains: {name}: {cleanup}') from original
                raise
    except BaseException as original:
        if not ready and not (isinstance(original, FileExistsError) and not made):
            raise OSError(f'Incomplete directory may remain: {name}; setup interrupted') from original
        raise


def checkpoint_song(project_path: str, output_dir: str, execute: bool = False) -> dict:
    """Plan an offline archive of a saved RPP. External files and plugins are reported only.

    The default dry run creates nothing and does not open absolute or traversing paths.
    Paths that differ only by case or Unicode normalization are rejected.
    Execute copies relative media into a new directory and writes the project last.
    Rollback removes only known entries; substitution can leave an incomplete directory.
    """
    project, out = _saved_target(project_path, output_dir, execute)
    name = _checkpoint_project(project.name)
    with _directory(project.parent) as src, _directory(out.parent) as parent:
        _absent(parent, out)
        with _reader(src, name) as saved:
            raw = saved.read()
        media, external = _inventory(raw)
        _reject_aliases([name.name, 'checkpoint.json', *(str(path) for path in media)])
        hashes = {str(name): hashlib.sha256(raw).hexdigest()}
        for path in media:
            if path == name or path.parts[0].casefold() == 'checkpoint.json':
                raise ValueError('FILE conflicts with checkpoint metadata or project')
            with _reader(src, path) as stream:
                hashes[str(path)] = hashlib.file_digest(stream, 'sha256').hexdigest()
        if execute:
            def publish(root):
                for path in media:
                    with _reader(src, path) as stream:
                        _write_verified(root, path, stream, bytes.fromhex(hashes[str(path)]))
                receipt = json.dumps(dict(version=1, project=name.name, sha256=hashes,
                                          external=external), sort_keys=True).encode()
                _write_verified(root, Path('checkpoint.json'), io.BytesIO(receipt),
                                hashlib.sha256(receipt).digest())
                with _reader(src, name) as saved:
                    if saved.read() != raw:
                        raise ValueError('Source changed during copy; plan again')
                for path in media:
                    with _reader(src, path) as stream:
                        if hashlib.file_digest(stream, 'sha256').hexdigest() != hashes[str(path)]:
                            raise ValueError('Source changed during copy; plan again')
                _write_verified(root, name, io.BytesIO(raw), bytes.fromhex(hashes[str(name)]))

            _copy_into_new(parent, out.name, publish)
    return dict(archive_path=str(out / name), media=list(map(str, media)),
                external=external, executed=execute, verified=execute)


def _plain_dir(path):
    folder = Path(path)
    if not folder.name or '..' in folder.parts:
        raise ValueError('No path traversal')
    return folder


def _checkpoint_file(name):
    # Manifest paths are literal: normalizing './~take.wav' drops the './'.
    if not isinstance(name, str) or not name or name.endswith(('/', '\\')) or ':' in name:
        raise ValueError('Invalid checkpoint path')
    path = Path(name.replace('\\', '/'))
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Invalid checkpoint path')
    return path


def _verified_manifest(root):
    with _reader(root, Path('checkpoint.json')) as stream:
        try:
            manifest = json.loads(stream.read().decode('utf-8'))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError('Invalid checkpoint') from exc
    project, hashes, external = (manifest.get(key) if isinstance(manifest, dict) else None
                                 for key in ('project', 'sha256', 'external'))
    if not isinstance(manifest, dict) or manifest.get('version') != 1 or not isinstance(hashes, dict):
        raise ValueError('Invalid checkpoint')
    project_file = _checkpoint_project(project)
    if project not in hashes or not isinstance(external, list):
        raise ValueError('Invalid checkpoint')
    for item in external:
        if (not isinstance(item, dict) or not isinstance(item.get('kind'), str)
                or not isinstance(item.get('reference'), str)):
            raise ValueError('Invalid checkpoint')
    media = []
    _reject_aliases(list(hashes))
    for name, digest in hashes.items():
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('Invalid checkpoint checksum')
        with _reader(root, project_file if name == project else _checkpoint_file(name)) as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if actual != digest:
            raise ValueError('Checkpoint checksum mismatch')
        if name != project:
            media.append(name)
    return project, sorted(media), external, hashes


def _require_outside_archive(root, parent):
    # Walk from the pinned output parent, independent of spelling and cwd.
    archive = os.fstat(root)
    fd = os.dup(parent)
    try:
        while True:
            current = os.fstat(fd)
            if os.path.samestat(current, archive):
                raise ValueError('Cannot restore inside the archive')
            ancestor = os.open('..', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = ancestor
            if os.path.samestat(current, os.fstat(fd)):
                return
    finally:
        os.close(fd)


def restore_version(archive_dir: str, output_dir: str, execute: bool = False) -> dict:
    """Verify a checkpoint and optionally copy it into a new directory.

    The default dry run writes nothing and does not open external dependencies.
    The archive is not modified. Media is copied before the project. Paths that
    differ only by case or Unicode normalization are rejected. Symlinks are not
    followed. Rollback removes only known entries; substitution can leave an incomplete directory.
    """
    archive, out = _plain_dir(archive_dir), _plain_dir(output_dir)
    if not isinstance(execute, bool):
        raise ValueError('execute must be boolean')
    with _directory(archive) as root, _directory(out.parent) as parent:
        _require_outside_archive(root, parent)
        _absent(parent, out)
        project, media, external, hashes = _verified_manifest(root)
        if execute:
            def publish(copied):
                for copied_name in media:
                    with _reader(root, Path(copied_name)) as stream:
                        _write_verified(copied, Path(copied_name), stream,
                                        bytes.fromhex(hashes[copied_name]))
                for copied_name in media:
                    with _reader(root, Path(copied_name)) as stream:
                        if hashlib.file_digest(stream, 'sha256').hexdigest() != hashes[copied_name]:
                            raise ValueError('Checkpoint changed during copy')
                with _reader(root, Path(project)) as stream:
                    raw = stream.read()
                if hashlib.sha256(raw).hexdigest() != hashes[project]:
                    raise ValueError('Checkpoint changed during copy')
                _write_verified(copied, Path(project), io.BytesIO(raw),
                                bytes.fromhex(hashes[project]))

            _copy_into_new(parent, out.name, publish)
    return dict(project_path=str(out / project), media=media, external=external,
                executed=execute, verified=True)
