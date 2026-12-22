import json
from pathlib import Path

import pytest

from reascript_mcp import preview


def _archived(tmp_path):
    media = tmp_path / 'Media' / 'one.wav'
    media.parent.mkdir()
    media.write_bytes(b'first take')
    src = tmp_path / 'Demo.RPP'
    src.write_bytes(
        b'<REAPER_PROJECT 0.1\nRECORD_PATH "/shared"\n<TRACK\n<FXCHAIN\n'
        b'<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\n>\n>\n'
        b'<ITEM\n<SOURCE WAVE\nFILE "Media/one.wav"\n>\n>\n>\n>'
    )
    archive = tmp_path / 'archive'
    preview.checkpoint_song(str(src), str(archive), True)
    return src, media, archive, tmp_path / 'restored'


def test_dry_run_verifies_archive_and_writes_nothing(tmp_path):
    src, media, archive, dest = _archived(tmp_path)
    before = {path.relative_to(archive).as_posix(): path.read_bytes()
              for path in archive.rglob('*') if path.is_file()}
    plan = preview.restore_version(str(archive), str(dest))
    assert plan['executed'] is False and plan['verified'] is True
    assert plan['project_path'] == str(dest / src.name)
    assert plan['media'] == ['Media/one.wav']
    assert plan['external'][0]['kind'] == 'record_path'
    assert not dest.exists()
    assert media.read_bytes() == b'first take'
    after = {path.relative_to(archive).as_posix(): path.read_bytes()
             for path in archive.rglob('*') if path.is_file()}
    assert after == before


def test_execute_restores_into_a_new_directory_without_changing_archive(tmp_path):
    src, media, archive, dest = _archived(tmp_path)
    archive_before = (archive / 'Media' / 'one.wav').read_bytes()
    result = preview.restore_version(str(archive), str(dest), True)
    assert result['executed'] is True and result['verified'] is True
    assert result['media'] == ['Media/one.wav']
    assert (dest / src.name).read_bytes() == src.read_bytes()
    restored = dest / 'Media' / 'one.wav'
    assert restored.read_bytes() == b'first take'
    media.write_bytes(b'later take')
    assert restored.read_bytes() == b'first take'
    assert archive_before == b'first take'
    names = sorted(path.name for path in dest.rglob('*') if path.is_file())
    assert names == sorted(['one.wav', src.name])
    with pytest.raises(FileExistsError):
        preview.restore_version(str(archive), str(dest), True)


def test_missing_media_does_not_create_restore(tmp_path):
    _src, media, archive, dest = _archived(tmp_path)
    media_copy = archive / 'Media' / 'one.wav'
    media_copy.unlink()
    with pytest.raises(FileNotFoundError):
        preview.restore_version(str(archive), str(dest), True)
    assert not dest.exists()
    assert media.read_bytes() == b'first take'


def test_tampered_archive_is_not_restored(tmp_path):
    _src, _media, archive, dest = _archived(tmp_path)
    (archive / 'Media' / 'one.wav').write_bytes(b'tampered')
    with pytest.raises(ValueError, match='mismatch'):
        preview.restore_version(str(archive), str(dest))
    assert not dest.exists()


def test_interrupted_restore_does_not_publish_project(tmp_path, monkeypatch):
    import shutil
    src, _media, archive, dest = _archived(tmp_path)

    def corrupt(source, target):
        data = source.read()
        target.write(b'not-the-project' if data.startswith(b'<REAPER_PROJECT') else data)

    monkeypatch.setattr(shutil, 'copyfileobj', corrupt)
    with pytest.raises(OSError, match='verification'):
        preview.restore_version(str(archive), str(dest), True)
    assert not (dest / src.name).exists()
    assert (archive / src.name).read_bytes().startswith(b'<REAPER_PROJECT')


def test_restore_rejects_traversal(tmp_path):
    _src, _media, archive, dest = _archived(tmp_path)
    with pytest.raises(ValueError, match='traversal'):
        preview.restore_version(str(archive.parent / '..' / archive.name), str(dest))
    assert not dest.exists()


def test_restore_tool_through_mcp(tmp_path):
    import asyncio
    from reascript_mcp.server import mcp

    src, _media, archive, dest = _archived(tmp_path)
    assert mcp is not None

    async def exercise():
        response = await mcp.call_tool('restore_version', dict(
            archive_dir=str(archive), output_dir=str(dest)))
        plan = json.loads(response[0].text)
        assert plan['verified'] is True and plan['executed'] is False and not dest.exists()
        response = await mcp.call_tool('restore_version', dict(
            archive_dir=str(archive), output_dir=str(dest), execute=True))
        result = json.loads(response[0].text)
        assert Path(result['project_path']).read_bytes() == src.read_bytes()

    asyncio.run(exercise())
