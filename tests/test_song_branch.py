import json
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
