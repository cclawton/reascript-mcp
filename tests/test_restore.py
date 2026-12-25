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


def test_restore_rejects_case_alias_paths(tmp_path):
    _src, _media, archive, dest = _archived(tmp_path)
    receipt = archive / 'checkpoint.json'
    manifest = json.loads(receipt.read_text())
    manifest['sha256']['Media/One.wav'] = manifest['sha256']['Media/one.wav']
    receipt.write_text(json.dumps(manifest))
    for execute in (False, True):
        with pytest.raises(ValueError, match='alias'):
            preview.restore_version(str(archive), str(dest), execute)
        assert not dest.exists()
    assert (archive / 'Media' / 'one.wav').read_bytes() == b'first take'


@pytest.mark.parametrize('foreign_link', [False, True])
def test_interrupted_restore_removes_only_created_entries(tmp_path, monkeypatch, foreign_link):
    import os
    import shutil
    src, _media, archive, dest = _archived(tmp_path)
    keep = tmp_path / 'keep'
    keep.mkdir()
    secret = keep / 'secret.txt'
    secret.write_bytes(b'keep')
    real = preview._write_verified

    def plant(root, path, source, digest):
        real(root, path, source, digest)
        if foreign_link and path.name == 'one.wav':
            os.symlink(keep, 'trapdir', dir_fd=root)

    def corrupt(source, target):
        data = source.read()
        target.write(b'not-the-project' if data.startswith(b'<REAPER_PROJECT') else data)

    monkeypatch.setattr(preview, '_write_verified', plant)
    monkeypatch.setattr(shutil, 'copyfileobj', corrupt)
    with pytest.raises(OSError, match='Incomplete directory' if foreign_link else 'verification'):
        preview.restore_version(str(archive), str(dest), True)
    if foreign_link:
        assert list(dest.iterdir()) == [dest / 'trapdir']
        assert (dest / 'trapdir').is_symlink()
    else:
        assert not dest.exists()
    assert secret.read_bytes() == b'keep'
    assert (archive / src.name).read_bytes().startswith(b'<REAPER_PROJECT')
    assert (archive / 'Media' / 'one.wav').read_bytes() == b'first take'


def test_symlink_checkpoint_paths_create_nothing(tmp_path):
    src, media, archive, dest = _archived(tmp_path)
    linked_media = tmp_path / 'linked.wav'
    linked_media.symlink_to(media)
    linked_project = tmp_path / 'Linked.RPP'
    linked_project.write_bytes(
        b'<REAPER_PROJECT 0.1\n<TRACK\n<ITEM\n<SOURCE WAVE\nFILE "linked.wav"\n>\n>\n>\n>'
    )
    out = tmp_path / 'archive-link'
    with pytest.raises(OSError):
        preview.checkpoint_song(str(linked_project), str(out), True)
    assert not out.exists()
    assert media.read_bytes() == b'first take'
    archive_link = tmp_path / 'via-link'
    archive_link.symlink_to(archive, target_is_directory=True)
    with pytest.raises(OSError):
        preview.restore_version(str(archive_link), str(dest), True)
    assert not dest.exists()
    assert (archive / src.name).read_bytes().startswith(b'<REAPER_PROJECT')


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


def test_literal_tilde_media_round_trip(tmp_path):
    src = tmp_path / 'Demo.RPP'
    src.write_bytes(b'<REAPER_PROJECT 0.1\n<TRACK\n<ITEM\n<SOURCE WAVE\nFILE "./~take.wav"\n>\n>\n>\n>')
    (tmp_path / '~take.wav').write_bytes(b'first take')
    archive, dest = tmp_path / 'archive', tmp_path / 'restored'
    preview.checkpoint_song(str(src), str(archive), True)
    plan = preview.restore_version(str(archive), str(dest))
    assert plan['media'] == ['~take.wav']
    preview.restore_version(str(archive), str(dest), True)
    assert (dest / '~take.wav').read_bytes() == b'first take'
    assert (dest / src.name).read_bytes() == src.read_bytes()


def test_literal_tilde_project_round_trip(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = Path('~Demo.RPP')
    src.write_bytes(b'<REAPER_PROJECT 0.1\n>')
    preview.checkpoint_song(str(src), 'archive', True)
    plan = preview.restore_version('archive', 'restored')
    assert plan['project_path'] == 'restored/~Demo.RPP'
    preview.restore_version('archive', 'restored', True)
    assert (Path('restored') / src).read_bytes() == src.read_bytes()


@pytest.mark.parametrize('name', ['bad:name.RPP', r'bad\name.RPP'])
@pytest.mark.parametrize('execute', [False, True])
def test_checkpoint_rejects_incompatible_project_name(tmp_path, name, execute):
    src = tmp_path / name
    src.write_bytes(b'<REAPER_PROJECT 0.1\n>')
    archive = tmp_path / 'archive'
    with pytest.raises(ValueError, match='project'):
        preview.checkpoint_song(str(src), str(archive), execute)
    assert not archive.exists()


@pytest.mark.parametrize('execute', [False, True])
@pytest.mark.parametrize('location', ['direct', 'nested', 'relative', 'case'])
def test_restore_rejects_output_inside_archive(tmp_path, monkeypatch, location, execute):
    _, _, archive, _ = _archived(tmp_path)
    parent = archive if location == 'direct' else archive / 'Media'
    if location == 'relative':
        monkeypatch.chdir(parent)
        parent = Path('.')
    elif location == 'case':
        parent = tmp_path / 'ARCHIVE' / 'Media'
        if not parent.exists():
            pytest.skip('case-sensitive filesystem')
    dest = parent / 'restored'
    with pytest.raises(ValueError, match='archive'):
        preview.restore_version(str(archive), str(dest), execute)
    assert not dest.exists()


def test_unquoted_plugin_identifiers_round_trip(tmp_path):
    src = tmp_path / 'Demo.RPP'
    src.write_bytes(
        b'<REAPER_PROJECT 0.1\n<TRACK\n<FXCHAIN\n'
        b'<JS utility/volume ""\n>\n<JS utility/phase_adjust ""\n>\n>\n>\n>'
    )
    archive = tmp_path / 'archive'
    saved = preview.checkpoint_song(str(src), str(archive), True)
    restored = preview.restore_version(str(archive), str(tmp_path / 'restored'), True)
    assert saved['external'] == restored['external'] == [
        {'kind': 'plugin', 'reference': 'utility/volume'},
        {'kind': 'plugin', 'reference': 'utility/phase_adjust'},
    ]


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
