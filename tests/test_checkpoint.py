import hashlib
import json
import shutil
from pathlib import Path

import pytest

from reascript_mcp import preview


def _song(tmp_path, external='/does/not/exist/secret.wav'):
    media = tmp_path / 'Media' / 'one.wav'
    media.parent.mkdir()
    media.write_bytes(b'first take')
    src = tmp_path / 'Demo.RPP'
    body = (
        '<REAPER_PROJECT 0.1\n'
        'RECORD_PATH "/shared"\n'
        '<TRACK\n'
        '<FXCHAIN\n'
        '<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\n'
        '>\n'
        '>\n'
        '<ITEM\n<SOURCE WAVE\nFILE "Media/one.wav"\n>\n>\n'
        f'<ITEM\n<SOURCE WAVE\nFILE "{external}"\n>\n>\n'
        '>\n>'
    )
    src.write_bytes(body.encode())
    return src, media, tmp_path / 'archive'


def test_dry_run_reports_external_dependencies_without_copying(tmp_path):
    src, media, out = _song(tmp_path)
    plan = preview.checkpoint_song(str(src), str(out))
    assert plan['executed'] is False and plan['verified'] is False
    assert plan['media'] == ['Media/one.wav']
    assert plan['archive_path'] == str(out / src.name)
    assert plan['external'] == [
        {'kind': 'record_path', 'reference': '/shared'},
        {'kind': 'plugin', 'reference': 'VST: ReaEQ (Cockos)'},
        {'kind': 'file', 'reference': '/does/not/exist/secret.wav'},
    ]
    assert not out.exists()
    assert media.read_bytes() == b'first take'


def test_media_record_path_is_not_an_external_dependency(tmp_path):
    src, _, out = _song(tmp_path)
    src.write_bytes(src.read_bytes().replace(b'RECORD_PATH "/shared"', b'RECORD_PATH "Media" ""'))
    plan = preview.checkpoint_song(str(src), str(out))
    assert [item['kind'] for item in plan['external']] == ['plugin', 'file']
    assert not out.exists()


def test_execute_writes_verified_archive_without_external_files(tmp_path):
    src, media, out = _song(tmp_path)
    plan = preview.checkpoint_song(str(src), str(out))
    result = preview.checkpoint_song(str(src), str(out), True)
    assert result['executed'] and result['verified']
    assert result['media'] == plan['media'] == ['Media/one.wav']
    assert result['external'] == plan['external']
    assert (out / src.name).read_bytes() == src.read_bytes()
    copied = out / 'Media' / 'one.wav'
    assert copied.read_bytes() == b'first take'
    copied.write_bytes(b'another take')
    assert media.read_bytes() == b'first take'
    names = sorted(path.name for path in out.rglob('*') if path.is_file())
    assert names == sorted(['checkpoint.json', 'one.wav', src.name])
    manifest = json.loads((out / 'checkpoint.json').read_text())
    assert manifest['version'] == 1 and manifest['project'] == src.name
    assert manifest['external'] == plan['external']
    assert manifest['sha256'][src.name] == hashlib.sha256(src.read_bytes()).hexdigest()
    assert manifest['sha256']['Media/one.wav'] == hashlib.sha256(b'first take').hexdigest()
    assert '/does/not/exist/secret.wav' not in manifest['sha256']
    with pytest.raises(FileExistsError):
        preview.checkpoint_song(str(src), str(out), True)


@pytest.mark.parametrize('other', ['Media/One.wav', 'media/one.wav'])
@pytest.mark.parametrize('execute', [False, True])
def test_case_alias_media_creates_nothing(tmp_path, other, execute):
    src, media, out = _song(tmp_path)
    src.write_bytes(src.read_bytes().replace(
        b'FILE "Media/one.wav"',
        b'FILE "Media/one.wav"\n>\n>\n<ITEM\n<SOURCE WAVE\nFILE "' + other.encode() + b'"',
    ))
    with pytest.raises(ValueError, match='alias'):
        preview.checkpoint_song(str(src), str(out), execute)
    assert not out.exists()
    assert media.read_bytes() == b'first take'


def test_media_aliasing_the_project_name_creates_nothing(tmp_path):
    src = tmp_path / 'Demo.RPP'
    src.write_bytes(
        b'<REAPER_PROJECT 0.1\n<TRACK\n<ITEM\n<SOURCE WAVE\nFILE "demo.rpp"\n>\n>\n>\n>'
    )
    out = tmp_path / 'archive'
    for execute in (False, True):
        with pytest.raises(ValueError, match='alias'):
            preview.checkpoint_song(str(src), str(out), execute)
        assert not out.exists()
    assert src.read_bytes().startswith(b'<REAPER_PROJECT')


def test_unicode_alias_media_creates_nothing(tmp_path):
    folder = tmp_path / 'Media'
    folder.mkdir()
    nfc = 'caf\u00e9.wav'
    nfd = 'cafe\u0301.wav'
    (folder / nfc).write_bytes(b'first take')
    src = tmp_path / 'Demo.RPP'
    src.write_bytes(
        '<REAPER_PROJECT 0.1\n<TRACK\n'
        f'<ITEM\n<SOURCE WAVE\nFILE "Media/{nfc}"\n>\n>\n'
        f'<ITEM\n<SOURCE WAVE\nFILE "Media/{nfd}"\n>\n>\n'
        '>\n>'.encode()
    )
    out = tmp_path / 'archive'
    with pytest.raises(ValueError, match='alias'):
        preview.checkpoint_song(str(src), str(out))
    assert not out.exists()
    assert (folder / nfc).read_bytes() == b'first take'


def test_missing_relative_media_does_not_create_archive(tmp_path):
    src, media, out = _song(tmp_path)
    media.unlink()
    with pytest.raises(FileNotFoundError):
        preview.checkpoint_song(str(src), str(out), True)
    assert not out.exists()


def test_source_change_during_checkpoint_does_not_publish_project(tmp_path, monkeypatch):
    src, media, out = _song(tmp_path)
    copy = preview._write_verified

    def change(*args):
        copy(*args)
        media.write_bytes(b'recorded while copying')

    monkeypatch.setattr(preview, '_write_verified', change)
    with pytest.raises(ValueError, match='changed'):
        preview.checkpoint_song(str(src), str(out), True)
    assert not out.exists()
    assert media.read_bytes() == b'recorded while copying'


def test_traversal_file_is_reported_and_not_copied(tmp_path):
    src, _, out = _song(tmp_path, external='../secret.wav')
    plan = preview.checkpoint_song(str(src), str(out))
    assert {'kind': 'file', 'reference': '../secret.wav'} in plan['external']
    assert plan['media'] == ['Media/one.wav']
    result = preview.checkpoint_song(str(src), str(out), True)
    assert result['verified']
    names = sorted(path.name for path in out.rglob('*') if path.is_file())
    assert 'secret.wav' not in names
    assert not (out / 'secret.wav').exists()


def test_failed_checkpoint_verification_does_not_publish_project(tmp_path, monkeypatch):
    src, _, out = _song(tmp_path)

    def corrupt_project(source, dest):
        data = source.read()
        dest.write(b'not-the-project' if data.startswith(b'<REAPER_PROJECT') else data)

    monkeypatch.setattr(shutil, 'copyfileobj', corrupt_project)
    with pytest.raises(OSError, match='verification'):
        preview.checkpoint_song(str(src), str(out), True)
    assert not (out / src.name).exists()


@pytest.mark.parametrize('swap', ['archive', 'Media', 'one.wav', 'extra'])
def test_checkpoint_cleanup_preserves_foreign_entries(tmp_path, monkeypatch, swap):
    src, _, out = _song(tmp_path)

    def interrupt(source, dest):
        dest.write(source.read())
        if swap != 'extra':
            target = {'archive': out, 'Media': out / 'Media',
                      'one.wav': out / 'Media/one.wav'}[swap]
            target.rename(tmp_path / 'moved')
        (out / 'Media').mkdir(parents=True, exist_ok=True)
        (out / 'Media/one.wav' if swap != 'extra' else out / 'extra').write_bytes(b'keep')
        raise OSError('interrupted')

    monkeypatch.setattr(shutil, 'copyfileobj', interrupt)
    with pytest.raises(OSError):
        preview.checkpoint_song(str(src), str(out), True)
    assert (out / ('extra' if swap == 'extra' else 'Media/one.wav')).read_bytes() == b'keep'


@pytest.mark.parametrize('operation', ['checkpoint', 'restore'])
def test_keyboard_interrupt_rolls_back_copy(tmp_path, monkeypatch, operation):
    src, media, out = _song(tmp_path)
    if operation == 'restore':
        preview.checkpoint_song(str(src), str(out), True)
        target = tmp_path / 'restored'
    else:
        target = out

    def interrupt(source, dest):
        dest.write(source.read())
        raise KeyboardInterrupt()

    monkeypatch.setattr(shutil, 'copyfileobj', interrupt)
    with pytest.raises(KeyboardInterrupt):
        if operation == 'checkpoint':
            preview.checkpoint_song(str(src), str(target), True)
        else:
            preview.restore_version(str(out), str(target), True)
    assert not target.exists()
    assert media.read_bytes() == b'first take'
    if operation == 'restore':
        assert (out / 'Media/one.wav').read_bytes() == b'first take'


def test_setup_interrupt_warns_if_new_directory_may_remain(tmp_path, monkeypatch):
    src, _, out = _song(tmp_path)
    original_stat = preview.os.stat

    def interrupt(path, *args, **kwargs):
        result = original_stat(path, *args, **kwargs)
        if path == out.name and kwargs.get('dir_fd') is not None:
            raise KeyboardInterrupt()
        return result

    monkeypatch.setattr(preview.os, 'stat', interrupt)
    with pytest.raises(OSError, match='Incomplete directory.*archive') as error:
        preview.checkpoint_song(str(src), str(out), True)
    assert isinstance(error.value.__cause__, KeyboardInterrupt)
    assert out.is_dir()


def test_interrupted_checkpoint_removes_the_new_directory(tmp_path, monkeypatch):
    src, media, out = _song(tmp_path)
    sibling = tmp_path / 'keep.txt'
    sibling.write_bytes(b'keep')

    def corrupt_project(source, dest):
        data = source.read()
        dest.write(b'not-the-project' if data.startswith(b'<REAPER_PROJECT') else data)

    monkeypatch.setattr(shutil, 'copyfileobj', corrupt_project)
    with pytest.raises(OSError, match='verification'):
        preview.checkpoint_song(str(src), str(out), True)
    assert not out.exists()
    assert media.read_bytes() == b'first take'
    assert src.read_bytes().startswith(b'<REAPER_PROJECT')
    assert sibling.read_bytes() == b'keep'


def test_checkpoint_tool_through_mcp(tmp_path):
    import asyncio
    from reascript_mcp.server import mcp

    src, _, out = _song(tmp_path)
    args = dict(project_path=str(src), output_dir=str(out))
    assert mcp is not None

    async def exercise():
        response = await mcp.call_tool('checkpoint_song', args)
        plan = json.loads(response[0].text)
        assert plan['external'] and not out.exists()
        response = await mcp.call_tool(
            'checkpoint_song',
            dict(project_path=str(src), output_dir=str(out), execute=True),
        )
        result = json.loads(response[0].text)
        assert Path(result['archive_path']).read_bytes() == src.read_bytes()

    asyncio.run(exercise())


def test_midi_only_checkpoint_copies_no_audio(tmp_path):
    src = tmp_path / 'Midi.RPP'
    out = tmp_path / 'archive'
    src.write_bytes(b'<REAPER_PROJECT 0.1\nRECORD_PATH "Media" ""\n'
                    b'<TRACK\n<ITEM\n<SOURCE MIDI\n>\n>\n>\n>')
    result = preview.checkpoint_song(str(src), str(out), True)
    assert result['media'] == [] and result['external'] == [] and result['verified']
    assert (out / src.name).read_bytes() == src.read_bytes()
    manifest = json.loads((out / 'checkpoint.json').read_text())
    assert list(manifest['sha256']) == [src.name]
    assert not [path for path in out.rglob('*') if path.suffix.lower() in {'.wav', '.mp3', '.flac'}]
