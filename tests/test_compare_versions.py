import json

import pytest

from reascript_mcp import preview


def _project(path, body):
    path.write_bytes(body.encode())
    return path


def _pair(tmp_path, left, right=None):
    saved = _project(tmp_path / 'Left.RPP', left)
    other = _project(tmp_path / 'Right.RPP', right if right is not None else left)
    return saved, other


def test_identical_projects_report_no_differences_and_write_nothing(tmp_path):
    body = (
        '<REAPER_PROJECT 0.1\n'
        'TEMPO 120 7 4\n'
        'MARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 14\nMUTE 0 0\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "/does/not/exist/secret.wav"\n>\n>\n>\n>'
    )
    left, right = _pair(tmp_path, body)
    before = sorted(path.name for path in tmp_path.iterdir())
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['differences'] == []
    assert result['left_path'] == str(left) and result['right_path'] == str(right)
    assert sorted(path.name for path in tmp_path.iterdir()) == before
    assert left.read_bytes() == right.read_bytes()


def test_reports_tempo_item_and_marker_differences(tmp_path):
    shared = (
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 14\nMUTE 0 0\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n'
        '<ITEM\nPOSITION 14\nLENGTH 7\nNAME "answer"\n'
        '<SOURCE MIDI\n>\n>\n>\n>'
    )
    left, right = _pair(
        tmp_path,
        f'<REAPER_PROJECT 0.1\nTEMPO 120 7 4\nMARKER 1 0 "Intro" 0\n{shared}',
        f'<REAPER_PROJECT 0.1\nTEMPO 90 4 4\nMARKER 1 8 "Verse" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 4\nLENGTH 14\nMUTE 1 0\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "takes/riff.wav"\n>\n>\n>\n>',
    )
    missing = tmp_path / 'Media' / 'riff.wav'
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is False
    assert not missing.exists()
    found = {item['path']: item for item in result['differences']}
    assert found['tempo']['left'] == [[120, 7, 4]]
    assert found['tempo']['right'] == [[90, 4, 4]]
    assert found['markers[0].position'] == {'path': 'markers[0].position', 'left': 0.0, 'right': 8.0}
    assert found['markers[0].name']['left'] == 'Intro'
    assert found['markers[0].name']['right'] == 'Verse'
    assert found['tracks[0].items[0].position']['left'] == 0.0
    assert found['tracks[0].items[0].position']['right'] == 4.0
    assert found['tracks[0].items[0].mute'] == {'path': 'tracks[0].items[0].mute', 'left': 0, 'right': 1}
    assert found['tracks[0].items[0].sources']['left'] == [{'type': 'WAVE', 'file': 'Media/riff.wav'}]
    assert found['tracks[0].items[0].sources']['right'] == [{'type': 'WAVE', 'file': 'takes/riff.wav'}]
    assert found['tracks[0].items[1]']['left']['name'] == 'answer'
    assert found['tracks[0].items[1]']['right'] is None


def test_plugin_only_edits_are_not_arrangement_differences(tmp_path):
    base = (
        '<REAPER_PROJECT 0.1\nTEMPO 120 7 4\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 14\nNAME "riff"\n<SOURCE MIDI\n>\n>\n>\n>'
    )
    changed = base.replace(
        '<TRACK\nNAME "Guitar"\n',
        '<TRACK\nNAME "Guitar"\n<FXCHAIN\n<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\n>\n>\n',
    )
    left, right = _pair(tmp_path, base, changed)
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['differences'] == []


def test_added_track_later_tempo_and_take_source_are_reported(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 7 4\n<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 7\n<TAKE\n<SOURCE WAVE\nFILE "Media/a.wav"\n>\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 7 4\nTEMPO 120 4 4 0 1 28\n<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 8\n<TAKE\n<SOURCE WAVE\nFILE "Media/a.wav"\n>\n>\n>\n>\n'
        '<TRACK\nNAME "Drums"\n>\n>',
    )
    found = {item['path']: item for item in preview.compare_versions(str(left), str(right))['differences']}
    assert found['tempo']['right'][1] == [120, 4, 4, 0, 1, 28]
    assert found['tracks[0].items[0].length'] == {
        'path': 'tracks[0].items[0].length', 'left': 7.0, 'right': 8.0,
    }
    assert 'tracks[0].items[0].sources' not in found
    assert found['tracks[1]']['left'] is None
    assert found['tracks[1]']['right']['name'] == 'Drums'


def test_symlink_traversal_and_malformed_projects_are_rejected(tmp_path):
    left, right = _pair(tmp_path, '<REAPER_PROJECT 0.1\n>', '<REAPER_PROJECT 0.1\n<TRACK\n>')
    link = tmp_path / 'Link.RPP'
    link.symlink_to(left)
    before = sorted(path.name for path in tmp_path.iterdir())
    with pytest.raises(OSError):
        preview.compare_versions(str(link), str(left))
    with pytest.raises(ValueError, match='traversal'):
        preview.compare_versions(str(tmp_path / '..' / 'Left.RPP'), str(left))
    notes = tmp_path / 'notes.txt'
    notes.write_text('not a project')
    with pytest.raises(ValueError, match=r'\.rpp'):
        preview.compare_versions(str(notes), str(left))
    with pytest.raises(ValueError, match='unclosed'):
        preview.compare_versions(str(right), str(left))
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(before + ['notes.txt'])


def test_compare_tool_through_mcp(tmp_path):
    import asyncio
    from reascript_mcp.server import mcp

    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 7 4\n<TRACK\nNAME "Guitar"\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n<TRACK\nNAME "Guitar"\n>\n>',
    )
    assert mcp is not None

    async def exercise():
        response = await mcp.call_tool('compare_versions', dict(
            left_path=str(left), right_path=str(right)))
        result = json.loads(response[0].text)
        assert result['identical'] is False
        assert result['differences'][0]['path'] == 'tempo'

    asyncio.run(exercise())
