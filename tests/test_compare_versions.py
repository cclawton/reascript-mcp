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


def test_embedded_note_uses_event_deltas(tmp_path):
    def body(pitch):
        return (
            '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n<TRACK\nNAME "Piano"\n'
            '<ITEM\nPOSITION 0\nLENGTH 4\n<SOURCE MIDI\nHASDATA 1 960 QN\n'
            f'E 100 90 {pitch} 60\n'
            'E 50 80 ' + pitch + ' 00\n'
            '>\n>\n>\n>'
        )
    left, right = _pair(tmp_path, body('3c'), body('3e'))
    result = preview.compare_versions(str(left), str(right))
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[0].notes']['left'] == [
        {'pitch': 60, 'channel': 0, 'velocity': 96, 'start': 100, 'end': 150}
    ]
    assert found['tracks[0].items[0].notes']['right'] == [
        {'pitch': 62, 'channel': 0, 'velocity': 96, 'start': 100, 'end': 150}
    ]
    assert 'tracks[0].items[0].position' not in found


def _midi_item(extra='', events='E 0 90 3c 60\nE 480 80 3c 00\n'):
    return (
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n<TRACK\nNAME "Piano"\n'
        '<ITEM\nPOSITION 0\nLENGTH 4\n' + extra +
        '<SOURCE MIDI\nHASDATA 1 960 QN\n' + events +
        '>\n>\n>\n>'
    )


def test_note_off_velocity_zero_and_channel_are_read(tmp_path):
    left, right = _pair(
        tmp_path,
        _midi_item(),
        _midi_item(events='e 0 9f 3c 40\nE 30 9f 3c 00\n'),
    )
    result = preview.compare_versions(str(left), str(right))
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[0].notes']['left'] == [
        {'pitch': 60, 'channel': 0, 'velocity': 96, 'start': 0, 'end': 480}
    ]
    assert found['tracks[0].items[0].notes']['right'] == [
        {'pitch': 60, 'channel': 15, 'velocity': 64, 'start': 0, 'end': 30}
    ]


def test_unsupported_midi_is_named_and_not_guessed(tmp_path):
    cases = {
        'ambiguous-note': _midi_item(events='E 0 90 3c 60\nE 10 90 3c 40\nE 10 80 3c 00\n'),
        'unmatched-note': _midi_item(events='E 0 90 3c 60\n'),
        'external-file': (
            '<REAPER_PROJECT 0.1\n<TRACK\n<ITEM\n<SOURCE MIDI\n'
            'FILE "notes.mid"\n>\n>\n>\n>'
        ),
        'offset': _midi_item(extra='SOFFS 0.25\n'),
        'rate': _midi_item(extra='PLAYRATE 1.5 1 0 -1 0 0\n'),
        'pooled': _midi_item(events='POOLEDEVTS {AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}\n'),
        'sysex': _midi_item(events='<x 1 0\n>\n'),
        'timing': _midi_item().replace('HASDATA 1 960 QN', 'HASDATA 1 960 SEC'),
        'nested': _midi_item(events='<SOURCE MIDI\nE 0 90 3c 40\nE 10 80 3c 00\n>\n'),
        'multiple-sources': (
            '<REAPER_PROJECT 0.1\n<TRACK\n<ITEM\n'
            '<SOURCE MIDI\n>\n'
            '<SOURCE MIDI\nHASDATA 1 960 QN\nE 0 90 3c 60\nE 10 80 3c 00\n>\n'
            '>\n>\n>'
        ),
        'section': (
            '<REAPER_PROJECT 0.1\n<TRACK\n<ITEM\n<SOURCE SECTION\nSTARTPOS 1\n'
            '<SOURCE MIDI\nHASDATA 1 960 QN\nE 0 90 3c 60\nE 10 80 3c 00\n>\n'
            '>\n>\n>\n>'
        ),
        'take-rate': (
            '<REAPER_PROJECT 0.1\n<TRACK\n<ITEM\n<TAKE\nPLAYRATE 2 1 0 -1 0 0\n'
            '<SOURCE MIDI\nHASDATA 1 960 QN\nE 0 90 3c 60\nE 10 80 3c 00\n>\n'
            '>\n>\n>\n>'
        ),
    }
    plain = _midi_item()
    for reason, body in cases.items():
        left, right = _pair(tmp_path, plain, body)
        found = {item['path']: item for item in preview.compare_versions(str(left), str(right))['differences']}
        expected = 'rate' if reason == 'take-rate' else reason
        assert found['tracks[0].items[0].notes']['right'] is None, reason
        assert found['tracks[0].items[0].notes_limit']['right'] == expected
        assert not (tmp_path / 'notes.mid').exists()


def test_default_offset_rate_and_ignored_control_changes_match(tmp_path):
    left = _midi_item(extra='SOFFS 0\nPLAYRATE 1 1 0 -1 0 0\n')
    right = _midi_item(events='E 0 90 3c 60\nE 0 b0 07 7f\nE 480 80 3c 00\n')
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['identical'] is True


def test_all_notes_off_ends_sounding_notes(tmp_path):
    body = _midi_item(events='E 0 90 3c 60\nE 100 b0 7b 00\n')
    left, right = _pair(tmp_path, body, body)
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    # A changed end must be visible when the other side uses a note-off later.
    other = _project(tmp_path / 'Other.RPP', _midi_item())
    found = {item['path']: item for item in preview.compare_versions(str(left), str(other))['differences']}
    assert found['tracks[0].items[0].notes']['left'][0]['end'] == 100
    assert found['tracks[0].items[0].notes']['right'][0]['end'] == 480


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
