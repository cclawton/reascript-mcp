import shutil

import pytest

from reascript_mcp.preview import branch_song, clone_preview


def project(tmp_path, ref='"Audio/take one.wav" 1'):
    path = tmp_path / 'song.RPP'
    item = f'<ITEM\n<SOURCE SECTION\n<SOURCE WAVE\nFILE {ref}\n>\n>\n>\n'
    text = '<REAPER_PROJECT 0.1 "7" 1\n<TRACK\n' + item * 2 + '>\n>'
    path.write_bytes(text.replace('\n', '\r\n').encode('utf-8-sig'))
    return path


def test_plan_and_clone(tmp_path):
    src = project(tmp_path)
    raw = src.read_bytes().replace(b'<TRACK', b'<TRACK\r\nNAME "\xff"')
    src.write_bytes(raw)
    media = tmp_path / 'Audio/take one.wav'
    media.parent.mkdir()
    media.write_bytes(b'\0synthetic')
    out = tmp_path / 'preview'
    plan = clone_preview(str(src), str(out))
    assert not plan['executed'] and not out.exists()
    assert plan['media'] == ['Audio/take one.wav']
    result = clone_preview(str(src), str(out), execute=True)
    assert result['verified'] and result['executed']
    assert result['preview_path'] == str(out / 'Preview.RPP')
    assert (out / 'Preview.RPP').read_bytes() == src.read_bytes() == raw
    copy = out / 'Audio/take one.wav'
    assert copy.read_bytes() == media.read_bytes() == b'\0synthetic'
    assert not copy.samefile(media)


@pytest.mark.parametrize('body', [
    '<ITEM\n>', '<FXCHAIN\n<ITEM\n>\n>', '<TRACK\n<TRACK\n>\n>',
    '<SOURCE MIDI\n>', '<TRACK', '>\n<REAPER_PROJECT', '>\nBAD',
    '<REAPER_PROJECT\n>', '<TRACK\n>junk', 'FILE "other.wav"',
])
def test_invalid_chunks(tmp_path, body):
    src = project(tmp_path)
    src.write_text(f'<REAPER_PROJECT 0.1\n{body}\n>')
    out = tmp_path / 'out'
    with pytest.raises(ValueError):
        clone_preview(str(src), str(out), True)
    assert not out.exists()


@pytest.mark.parametrize('ref', [
    '"../outside"', '"sub/../song.RPP"', r'"..\outside"', '"/absolute"',
    r'"C:\file"', '""', '"unfinished', '"song.RPP"', '"missing.wav"',
])
def test_bad_media_preflight(tmp_path, ref):
    src = project(tmp_path, ref)
    out = tmp_path / 'out'
    with pytest.raises((ValueError, FileNotFoundError)):
        clone_preview(str(src), str(out), True)
    assert not out.exists()


@pytest.mark.parametrize('link', ['song.RPP', 'Audio', 'Audio/a.wav', 'out', 'parent'])
def test_no_symlinks(tmp_path, link):
    src = project(tmp_path, 'Audio/a.wav')
    (tmp_path / 'Audio').mkdir()
    (tmp_path / 'Audio/a.wav').write_bytes(b'media')
    out = tmp_path / 'out'
    target = tmp_path / link
    real = tmp_path / 'real'
    if target.exists():
        target.rename(real)
    else:
        real.mkdir()
    target.symlink_to(real)
    if link == 'parent':
        out = target / 'out'
    with pytest.raises((ValueError, OSError)):
        clone_preview(str(src), str(out), True)
    assert not (real / 'out').exists()
    assert not (out / 'Preview.RPP').exists()


def test_no_overwrite(tmp_path):
    src = project(tmp_path, 'a.wav')
    (tmp_path / 'a.wav').write_bytes(b'a')
    out = tmp_path / 'out'
    out.mkdir()
    (out / 'Preview.RPP').write_bytes(b'existing')
    with pytest.raises(FileExistsError):
        clone_preview(str(src), str(out), True)
    assert (out / 'Preview.RPP').read_bytes() == b'existing'


def test_verify_media_before_publishing_project(tmp_path, monkeypatch):
    src = project(tmp_path, 'a.wav')
    (tmp_path / 'a.wav').write_bytes(b'a')
    out = tmp_path / 'out'
    monkeypatch.setattr(shutil, 'copyfileobj', lambda source, dest: dest.write(b'b'))
    with pytest.raises(OSError, match='verification'):
        clone_preview(str(src), str(out), True)
    assert not (out / 'Preview.RPP').exists()


def test_failed_preview_verification_does_not_publish_project(tmp_path, monkeypatch):
    src = project(tmp_path, 'a.wav')
    (tmp_path / 'a.wav').write_bytes(b'a')
    out = tmp_path / 'out'

    def corrupt_project(source, dest):
        data = source.read()
        dest.write(b'not-the-project' if b'<REAPER_PROJECT' in data[:40] else data)

    monkeypatch.setattr(shutil, 'copyfileobj', corrupt_project)
    with pytest.raises(OSError, match='verification'):
        clone_preview(str(src), str(out), True)
    assert not (out / 'Preview.RPP').exists()


@pytest.mark.parametrize('filename', ['song.txt', '../song.rpp'])
def test_bad_project_path(tmp_path, filename):
    with pytest.raises(ValueError):
        clone_preview(str(tmp_path / filename), str(tmp_path / 'preview'))


def test_no_media_clone(tmp_path):
    src = project(tmp_path)
    src.write_bytes(b'<REAPER_PROJECT 0.1\n<TRACK\n<ITEM\n<SOURCE MIDI\n>\n>\n>\n>')
    out = tmp_path / 'preview'
    assert clone_preview(str(src), str(out), True)['media'] == []
    assert (out / 'Preview.RPP').read_bytes() == src.read_bytes()


def test_invalid_inline_closer(tmp_path):
    src = project(tmp_path)
    src.write_text('<REAPER_PROJECT 0.1\n<TRACK >\n>\n>')
    with pytest.raises(ValueError):
        clone_preview(str(src), str(tmp_path / 'out'))


@pytest.mark.parametrize('fn', [clone_preview, branch_song])
@pytest.mark.parametrize('project_name, output, execute', [
    ('song.txt', 'out', False),
    ('../song.rpp', 'out', False),
    ('song.RPP', '../out', False),
    ('song.RPP', 'out', 'yes'),
    ('song.RPP', '', False),
])
def test_destination_rules_match(tmp_path, fn, project_name, output, execute):
    with pytest.raises(ValueError):
        fn(str(tmp_path / project_name), output, execute)
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('fn', [clone_preview, branch_song])
def test_existing_output_rejected_before_copy(tmp_path, fn):
    out = tmp_path / 'out'
    out.mkdir()
    with pytest.raises(FileExistsError):
        fn(str(tmp_path / 'missing.RPP'), str(out), True)
    assert list(out.iterdir()) == []
