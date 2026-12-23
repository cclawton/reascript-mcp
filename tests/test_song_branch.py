import json
import shutil
from pathlib import Path

import pytest

from reascript_mcp import preview


@pytest.fixture
def song(tmp_path):
    src = tmp_path / 'Demo.RPP'
    media = tmp_path / 'Media' / 'one.wav'
    media.parent.mkdir()
    media.write_bytes(b'first take')
    src.write_bytes(b'<REAPER_PROJECT 0.1\r\nRECORD_PATH "Media" ""\r\n'
                    b'<TRACK\n<ITEM\n<SOURCE WAVE\nFILE "Media/one.wav"\n>\n>\n>\n>')
    return src, media, tmp_path / 'alternate'


def test_branch_records_parent_and_has_independent_media(song):
    src, media, out = song
    plan = preview.branch_song(str(src), str(out))
    assert not out.exists() and not plan['executed']
    result = preview.branch_song(str(src), str(out), True, plan['parent_revision'])
    assert result['verified'] and Path(result['branch_path']) == out / src.name
    assert (out / src.name).read_bytes() == src.read_bytes()
    receipt = json.loads((out / 'branch.json').read_text())
    assert receipt['parent_revision'] == plan['parent_revision']
    assert str(src.parent) not in json.dumps(receipt)
    copy = out / 'Media/one.wav'
    assert copy.read_bytes() == media.read_bytes()
    copy.write_bytes(b'another take')
    assert media.read_bytes() == b'first take'
    with pytest.raises(FileExistsError):
        preview.branch_song(str(src), str(out), True, plan['parent_revision'])


def test_media_free_midi_project_needs_no_audio(tmp_path):
    src = tmp_path / 'Midi.RPP'
    out = tmp_path / 'alternate'
    src.write_bytes(b'<REAPER_PROJECT 0.1\nRECORD_PATH "Media" ""\n'
                    b'<TRACK\n<ITEM\n<SOURCE MIDI\n>\n>\n>\n>')
    plan = preview.branch_song(str(src), str(out))
    assert plan['media'] == []
    result = preview.branch_song(str(src), str(out), True, plan['parent_revision'])
    assert result['media'] == [] and result['verified']
    assert (out / src.name).read_bytes() == src.read_bytes()
    receipt = json.loads((out / 'branch.json').read_text())
    assert list(receipt['sha256']) == [src.name]
    assert not [p for p in out.rglob('*') if p.suffix.lower() in {'.wav', '.mp3', '.flac', '.aif', '.aiff', '.ogg'}]


def test_repeated_media_reference_is_copied_once(tmp_path):
    src = tmp_path / 'Demo.RPP'
    media = tmp_path / 'Media' / 'one.wav'
    out = tmp_path / 'alternate'
    media.parent.mkdir()
    media.write_bytes(b'first take')
    src.write_bytes(b'<REAPER_PROJECT 0.1\nRECORD_PATH "Media" ""\n'
                    b'<TRACK\n<ITEM\n<SOURCE WAVE\nFILE "Media/one.wav"\n>\n>\n'
                    b'<ITEM\n<SOURCE WAVE\nFILE "Media/one.wav"\n>\n>\n>\n>')
    plan = preview.branch_song(str(src), str(out))
    assert plan['media'] == ['Media/one.wav']
    result = preview.branch_song(str(src), str(out), True, plan['parent_revision'])
    assert result['media'] == ['Media/one.wav']
    assert (out / src.name).read_bytes().count(b'FILE "Media/one.wav"') == 2
    copies = list(out.rglob('*.wav'))
    assert copies == [out / 'Media/one.wav']
    assert copies[0].read_bytes() == media.read_bytes()
    copies[0].write_bytes(b'another take')
    assert media.read_bytes() == b'first take'


@pytest.mark.parametrize('target', ['project', 'media', 'missing'])
def test_refuse_stale_or_missing_revision(song, target):
    src, media, out = song
    rev = preview.branch_song(src, out)['parent_revision']
    if target == 'project':
        src.write_bytes(src.read_bytes() + b'\n')
    elif target == 'media':
        media.write_bytes(b'new take')
    else:
        rev = ''
    with pytest.raises(ValueError, match='revision'):
        preview.branch_song(src, out, True, rev)
    assert not out.exists()


@pytest.mark.parametrize('record', [b'"../original"', b'"Media" "/shared"', b'C:\\pool', b'"Media" bad'])
def test_recording_destination_confined(song, record):
    src, _, out = song
    src.write_bytes(src.read_bytes().replace(b'"Media" ""', record))
    with pytest.raises(ValueError, match='RECORD_PATH'):
        preview.branch_song(src, out)
    assert not out.exists()


def test_source_change_during_copy_never_publishes_project(song, monkeypatch):
    src, media, out = song
    rev = preview.branch_song(src, out)['parent_revision']
    copy = preview._write_verified

    def change(*args):
        copy(*args)
        media.write_bytes(b'recorded while copying')

    monkeypatch.setattr(preview, '_write_verified', change)
    with pytest.raises(ValueError, match='changed'):
        preview.branch_song(src, out, True, rev)
    assert not (out / src.name).exists()


def test_failed_project_verification_does_not_publish_branch(song, monkeypatch):
    src, _, out = song
    rev = preview.branch_song(str(src), str(out))['parent_revision']

    def corrupt_project(source, dest):
        data = source.read()
        dest.write(b'not-the-project' if data.startswith(b'<REAPER_PROJECT') else data)

    monkeypatch.setattr(shutil, 'copyfileobj', corrupt_project)
    with pytest.raises(OSError, match='verification'):
        preview.branch_song(str(src), str(out), True, rev)
    assert not (out / src.name).exists()


@pytest.mark.parametrize('ref', ['../take.wav', '/take.wav', 'branch.json', 'Demo.RPP', 'link.wav'])
def test_reject_unsafe_or_reserved_media(song, ref):
    src, media, out = song
    (src.parent / 'link.wav').symlink_to(media)
    src.write_bytes(src.read_bytes().replace(b'Media/one.wav', ref.encode()))
    with pytest.raises((ValueError, OSError)):
        preview.branch_song(src, out)
    assert not out.exists()


def test_branch_tool_through_mcp(song):
    import asyncio
    from reascript_mcp.server import mcp

    src, _, out = song
    args = dict(project_path=str(src), output_dir=str(out))

    async def exercise():
        response = await mcp.call_tool('branch_song', args)
        plan = json.loads(response[0].text)
        assert not out.exists()
        args.update(execute=True, expected_revision=plan['parent_revision'])
        response = await mcp.call_tool('branch_song', args)
        result = json.loads(response[0].text)
        assert Path(result['branch_path']).read_bytes() == src.read_bytes()

    asyncio.run(exercise())
