"""Offline, byte-preserving preview clones of saved REAPER projects."""
import hashlib
import io
import json
import os
import re
import shutil
import stat
import unicodedata
from contextlib import contextmanager
from pathlib import Path


_PARENTS = {
    'TRACK': {'REAPER_PROJECT'},
    'ITEM': {'TRACK'},
    'TAKE': {'ITEM'},
    'SOURCE': {'ITEM', 'TAKE', 'SOURCE'},
}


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


@contextmanager
def _directory(path: Path, base=None, *, create=False):
    """Pin each ancestor without following links, including during copying."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor or '.', flags, dir_fd=base)
    try:
        for part in path.parts[1:] if path.anchor else path.parts:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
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
            shutil.copyfileobj(source, dest)
    with _reader(root, path) as copied:
        matched = hashlib.file_digest(copied, 'sha256').digest() == digest
    if not matched:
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
    fields = rest.split(maxsplit=2)
    if len(fields) < 2:
        raise ValueError('Invalid MARKER')
    name = _file_name(fields[2]) if len(fields) == 3 else ''
    return dict(id=_whole_number(fields[0]), position=float(fields[1]), name=name)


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
    if len(tokens) != 4 or not re.fullmatch(r'\d+', tokens[0]):
        _limit_notes(item, 'event')
        return
    try:
        status, data1, data2 = (_hex_byte(token) for token in tokens[1:])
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
    elif any(state['active'].values()):
        _limit_notes(item, 'unmatched-note')
    else:
        item['notes'].sort(key=lambda note: (
            note['start'], note['end'], note['channel'], note['pitch']))


def _arrangement(raw):
    """Tempo lines, markers, track names and item placement. Plugins are ignored."""
    stack, tracks, track_stack = [], [], []
    item = None
    sources = []
    midi = None
    midi_seen = 0
    tempo, markers = [], []
    closed = False
    for number, line in enumerate(raw.decode('utf-8-sig', 'surrogateescape').splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        error = f'Invalid RPP chunk at line {number}'
        if closed or '\0' in line:
            raise ValueError(error)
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
            if tag == 'TRACK':
                track_stack.append(dict(name='', items=[]))
                tracks.append(track_stack[-1])
                item, sources, midi, midi_seen = None, [], None, 0
            elif tag == 'ITEM':
                item = dict(position=None, length=None, name='', mute=0, sources=[],
                            notes=[], notes_limit=None, ppq=None)
                track_stack[-1]['items'].append(item)
                sources, midi, midi_seen = [], None, 0
            elif tag == 'SOURCE':
                source_type = rest.split(maxsplit=1)[0] if rest else ''
                sources.append(dict(type=source_type, file=''))
                if item is not None:
                    item['sources'].append(sources[-1])
                if midi is not None and item is not None:
                    _limit_notes(item, 'nested')
                    midi = None
                elif source_type == 'SECTION' and item is not None:
                    _limit_notes(item, 'section')
                    midi = None
                elif source_type == 'MIDI' and item is not None and item['notes_limit'] is None:
                    midi_seen += 1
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
                    or not re.fullmatch(r'\d+', tokens[1]) or item['ppq'] is not None):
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
            markers.append(_marker_line(rest))
        elif stack[-1] == 'TRACK' and key == 'NAME':
            track_stack[-1]['name'] = _file_name(rest) if rest else ''
        elif item is not None and stack[-1] == 'ITEM' and key == 'NAME':
            item['name'] = _file_name(rest) if rest else ''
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
    return dict(tempo=tempo, markers=markers, tracks=tracks)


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
    _diff_entries('markers', left['markers'], right['markers'], diffs, ('id', 'position', 'name'))
    for index in _diff_entries('tracks', left['tracks'], right['tracks'], diffs, ('name',)):
        _diff_entries(f'tracks[{index}].items', left['tracks'][index]['items'],
                      right['tracks'][index]['items'], diffs,
                      ('position', 'length', 'name', 'mute', 'sources', 'notes', 'notes_limit', 'ppq'))
    return diffs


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
    messages, plugins, track volume and media bytes are not compared. Tracks and
    items are matched in file order, not by name or GUID.
    """
    left, right = _saved_project(left_path), _saved_project(right_path)
    differences = _arrangement_diff(_arrangement(_read_saved(left)), _arrangement(_read_saved(right)))
    return dict(left_path=str(left), right_path=str(right), identical=not differences,
                differences=differences)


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


def _clear_directory(fd):
    """Unlink entries of an fd-pinned directory. Never follow a symlink."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    for entry in os.listdir(fd):
        try:
            child = os.open(entry, flags, dir_fd=fd)
        except NotADirectoryError:
            os.unlink(entry, dir_fd=fd)
            continue
        except OSError:
            os.unlink(entry, dir_fd=fd)
            continue
        try:
            _clear_directory(child)
        finally:
            os.close(child)
        os.rmdir(entry, dir_fd=fd)


def _discard_created(parent, name):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(name, flags, dir_fd=parent)
    try:
        _clear_directory(fd)
    finally:
        os.close(fd)
    os.rmdir(name, dir_fd=parent)


def _copy_into_new(parent, name, write):
    """Create a new directory and remove it if write does not finish."""
    os.mkdir(name, 0o700, dir_fd=parent)
    try:
        with _directory(Path(name), parent) as root:
            write(root)
    except Exception as original:
        try:
            _discard_created(parent, name)
        except Exception as cleanup:
            raise OSError(f'Incomplete directory remains: {name}: {cleanup}') from original
        raise


def checkpoint_song(project_path: str, output_dir: str, execute: bool = False) -> dict:
    """Plan an offline archive of a saved RPP. External files and plugins are reported only.

    The default dry run creates nothing and does not open absolute or traversing paths.
    Paths that differ only by case or Unicode normalization are rejected.
    Execute copies relative media into a new directory and writes the project last.
    A failed copy removes that directory and does not publish the project.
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
    followed. A failed copy removes the new directory and does not publish the project.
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
