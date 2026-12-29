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


_IGUID_A = '{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}'
_IGUID_B = '{BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB}'
_IGUID_C = '{CCCCCCCC-CCCC-CCCC-CCCC-CCCCCCCCCCCC}'
_IGUID_D = '{DDDDDDDD-DDDD-DDDD-DDDD-DDDDDDDDDDDD}'
_IGUID_E = '{EEEEEEEE-EEEE-EEEE-EEEE-EEEEEEEEEEEE}'


def _wave_items(*items):
    body = ''
    for item in items:
        body += '<ITEM\n'
        if item.get('iguid') is not None:
            body += f"IGUID {item['iguid']}\n"
        file = item.get('file', f"Media/{item['name']}.wav")
        length = item.get('length', 1)
        length_line = '' if length is None else f'LENGTH {length}\n'
        body += (
            f"POSITION {item['position']}\n{length_line}NAME \"{item['name']}\"\n"
            f"<SOURCE WAVE\nFILE \"{file}\"\n>\n>\n"
        )
    return body


def _guitar_project(items, tempo='120 4 4'):
    return ('<REAPER_PROJECT 0.1\n'
            f'TEMPO {tempo}\nMARKER 1 0 "Intro" 0\n'
            '<TRACK\nNAME "Guitar"\n' + items + '>\n>')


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


def test_short_channel_events_preserve_deltas(tmp_path):
    body = _midi_item(events='E 10 c3 04\nE 5 90 3c 60\ne 20 df 1f\nE 7 80 3c 00\n')
    result = preview.compare_versions(*map(str, _pair(tmp_path, _midi_item(), body)))
    found = {item['path']: item['right'] for item in result['differences']}
    assert found['tracks[0].items[0].notes'] == [
        dict(start=15, end=42, pitch=60, velocity=96, channel=0)]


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


@pytest.mark.parametrize('header', ['', 'HASDATA 1 0 QN', 'HASDATA 1 -1 QN', 'HASDATA 1 QN'])
def test_notes_require_positive_qn_ppq(tmp_path, header):
    body = _midi_item().replace('HASDATA 1 960 QN', header)
    result = preview.compare_versions(*map(str, _pair(tmp_path, _midi_item(), body)))
    found = {item['path']: item['right'] for item in result['differences']}
    assert found['tracks[0].items[0].notes'] is None
    assert found['tracks[0].items[0].notes_limit'] == 'timing'
    assert found['tracks[0].items[0].ppq'] is None


@pytest.mark.parametrize('edit', ['SOFFS 1', 'PLAYRATE 2', 'SECTION'])
def test_wave_items_have_no_midi_limits(tmp_path, edit):
    wave = '<SOURCE WAVE\nFILE "riff.wav"\n>'
    body = '<REAPER_PROJECT 0.1\n<TRACK\n<ITEM\n{}\n>\n>\n>'
    changed = f'<SOURCE SECTION\n{wave}\n>' if edit == 'SECTION' else f'{edit}\n{wave}'
    paths = _pair(tmp_path, body.format(wave), body.format(changed))
    result = preview.compare_versions(*map(str, paths))
    assert [d['path'] for d in result['differences']] == (
        ['tracks[0].items[0].sources'] if edit == 'SECTION' else [])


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
    assert result['summary'] == []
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


def test_track_level_and_mute_are_compared_apart_from_arrangement(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\n'
        'VOLPAN 1 0 -1 -1 1\nMUTESOLO 0 0 0\n>\n>',
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\n'
        'VOLPAN 0.5 0 -1 -1 1\nMUTESOLO 1 2 0\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['differences'] == []
    assert result['mix']['identical'] is False
    guitar = {item['name']: item for item in result['mix']['tracks']}['Guitar']
    assert guitar['level'] == {'left': 1.0, 'right': 0.5}
    assert guitar['mute'] == {'left': 0, 'right': 1}
    assert 'fx' not in guitar
    assert set(guitar) == {'name', 'level', 'mute'}


def test_fx_bypass_and_state_hide_plugin_data(tmp_path):
    secret = 'SECRETPLUGINSTATE'
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\nFX 1\n<FXCHAIN\n'
        'BYPASS 0 0 0\n<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\n'
        f'{secret}\nFLOATPOS 1 2 3 4\n'
        'FXID {AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\nFX 0\n<FXCHAIN\n'
        'BYPASS 1 1 0\n<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\n'
        'OTHERSTATE\nFLOATPOS 9 9 9 9\n'
        'FXID {BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB}\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    guitar = result['mix']['tracks'][0]
    assert guitar['fx_bypass'] == {'left': False, 'right': True}
    assert guitar['fx'] == [{
        'name': 'VST: ReaEQ (Cockos)',
        'bypass': {'left': False, 'right': True},
        'offline': {'left': False, 'right': True},
        'state_changed': True,
    }]
    dumped = json.dumps(result)
    assert secret not in dumped
    assert 'OTHERSTATE' not in dumped
    assert 'reaeq.dylib' not in dumped


def _chain(plugins):
    body = ''.join(
        f'BYPASS 0 0 0\n<VST "{name}" plug.dylib 0 ""\n{state}\n>\n' for name, state in plugins)
    return '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\n<FXCHAIN\n' + body + '>\n>\n>'


def test_js_script_is_private_mix_state(tmp_path):
    def script(filename):
        return _chain([]).replace('<FXCHAIN\n', f'<FXCHAIN\n<JS "{filename}" ""\n0\n>\n')

    first = script('/private folder/hidden.jsfx')
    second = script('another.jsfx')
    for left, right, expected in [
        (first, second, {'state_changed': True}),
        (_chain([]), first, {'change': 'added'}),
        (first, _chain([]), {'change': 'removed'}),
    ]:
        result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
        dumped = json.dumps(result)
        assert 'private folder' not in dumped and '.jsfx' not in dumped
        fx, = result['mix']['tracks'][0]['fx']
        assert fx['name'] == 'JS'
        assert expected.items() <= fx.items()


def test_fx_reorder_matches_unique_names(tmp_path):
    left, right = _pair(tmp_path, _chain([
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
        ('VST: ReaComp (Cockos)', 'COMPSTATE'),
    ]), _chain([
        ('VST: ReaComp (Cockos)', 'COMPSTATE'),
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
    ]))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    found = {item['name']: item for item in result['mix']['tracks'][0]['fx']}
    assert found['VST: ReaEQ (Cockos)'] == {
        'name': 'VST: ReaEQ (Cockos)', 'order': {'left': 0, 'right': 1}}
    assert found['VST: ReaComp (Cockos)'] == {
        'name': 'VST: ReaComp (Cockos)', 'order': {'left': 1, 'right': 0}}
    dumped = json.dumps(result)
    assert 'EQSTATE' not in dumped and 'COMPSTATE' not in dumped
    assert 'state_changed' not in dumped


@pytest.mark.parametrize('names', ['AABB', 'BBAA'])
def test_reordered_duplicate_track_groups_are_ambiguous(tmp_path, names):
    def project(order):
        tracks = ''.join(f'<TRACK\nNAME "{name}"\n>\n' for name in order)
        return '<REAPER_PROJECT 0.1\n' + tracks + '>'

    left = project(names)
    same = preview.compare_versions(*map(str, _pair(tmp_path, left)))
    assert same['mix'] == {'identical': True, 'tracks': []}
    changed = preview.compare_versions(*map(str, _pair(tmp_path, left, project(names[::-1]))))
    assert changed['mix'] == {'identical': False, 'tracks': [
        {'name': name, 'limit': 'ambiguous-identity'} for name in dict.fromkeys(names)]}


def _duplicate_project(kind, ids):
    body = ''
    for key in ids:
        guid = f'{{00000000-0000-0000-0000-{key:012d}}}' if key else ''
        if kind == 'track':
            body += f'<TRACK {guid}\nNAME "A"\n>\n'
        else:
            body += 'BYPASS 0 0 0\n<VST "A" plug.dylib 0 ""\nPRIVATE\n>\n'
            if guid:
                body += f'FXID {guid}\n'
    if kind == 'fx':
        return _chain([]).replace('<FXCHAIN\n', '<FXCHAIN\n' + body)
    return '<REAPER_PROJECT 0.1\n' + body + '>'


@pytest.mark.parametrize('change', ['added', 'removed'])
@pytest.mark.parametrize('different_names', [False, True])
def test_one_sided_track_duplicate_fx_ids_are_ambiguous(tmp_path, change, different_names):
    full = _duplicate_project('fx', [1, 1, 2])
    if different_names:
        full = full.replace('<VST "A"', '<VST "B"', 1)
    empty = '<REAPER_PROJECT 0.1\n>'
    sides = (empty, full) if change == 'added' else (full, empty)
    result = preview.compare_versions(*map(str, _pair(tmp_path, *sides)))
    track, = result['mix']['tracks']
    assert track['change'] == change
    assert track['fx_limit'] == 'ambiguous-identity'
    assert [fx['order']['left' if change == 'removed' else 'right']
            for fx in track.get('fx', [])] == [2]
    assert 'PRIVATE' not in json.dumps(result)


@pytest.mark.parametrize('change', ['added', 'removed'])
def test_one_sided_track_duplicate_fx_id_does_not_make_idless_name_unique(tmp_path, change):
    full = _duplicate_project('fx', [1, 1, None])
    empty = '<REAPER_PROJECT 0.1\n>'
    sides = (empty, full) if change == 'added' else (full, empty)
    result = preview.compare_versions(*map(str, _pair(tmp_path, *sides)))
    track, = result['mix']['tracks']
    assert track['fx_limit'] == 'ambiguous-identity'
    assert not track.get('fx')


@pytest.mark.parametrize('kind', ['track', 'fx'])
@pytest.mark.parametrize('change', ['added', 'removed'])
@pytest.mark.parametrize('ids, expected', [((1, 2), [0, 1]), ((1, None), [0]), ((1, 2, 2), [0])])
def test_one_sided_duplicate_ids(tmp_path, kind, change, ids, expected):
    full = _duplicate_project(kind, ids)
    empty = _duplicate_project(kind, [])
    same = preview.compare_versions(*map(str, _pair(tmp_path, full)))
    assert same['mix'] == {'identical': True, 'tracks': []}
    sides = (empty, full) if change == 'added' else (full, empty)
    mix = preview.compare_versions(*map(str, _pair(tmp_path, *sides)))['mix']
    assert not mix['identical']
    tracks = mix['tracks']
    entries = tracks if kind == 'track' else tracks[0].get('fx', [])
    assert [(e['name'], e['change'], e['order']) for e in entries if 'change' in e] == [
        ('A', change, {'left': i if change == 'removed' else None,
                       'right': i if change == 'added' else None}) for i in expected]
    limits = [t.get('limit') or t.get('fx_limit') for t in tracks if 'limit' in t or 'fx_limit' in t]
    assert limits == ([] if len(expected) == len(ids) else ['ambiguous-identity'])
    assert 'PRIVATE' not in json.dumps(mix)


def test_reordered_duplicate_fx_groups_are_ambiguous(tmp_path):
    left = _chain([(name, 'STATE') for name in 'AABB'])
    right = _chain([(name, 'STATE') for name in 'BBAA'])
    same = preview.compare_versions(*map(str, _pair(tmp_path, left)))
    assert same['mix'] == {'identical': True, 'tracks': []}
    changed = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert changed['mix'] == {
        'identical': False, 'tracks': [{'name': 'Guitar', 'fx_limit': 'ambiguous-identity'}]}


def test_ambiguous_fx_identity_is_not_paired(tmp_path):
    left, right = _pair(tmp_path, _chain([
        ('VST: ReaEQ (Cockos)', 'STATEONE'),
        ('VST: ReaEQ (Cockos)', 'STATETWO'),
    ]), _chain([
        ('VST: ReaEQ (Cockos)', 'STATETWO'),
        ('VST: ReaEQ (Cockos)', 'STATEONE'),
    ]))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix']['identical'] is False
    assert result['mix']['tracks'] == [{
        'name': 'Guitar', 'fx_limit': 'ambiguous-identity'}]
    dumped = json.dumps(result)
    assert 'STATEONE' not in dumped and 'STATETWO' not in dumped
    assert 'state_changed' not in dumped and 'order' not in dumped


def test_reordered_tracks_keep_their_levels(tmp_path):
    def body(top, bottom):
        return (
            '<REAPER_PROJECT 0.1\n'
            f'<TRACK\nNAME "{top[0]}"\nVOLPAN {top[1]} 0 -1 -1 1\n>\n'
            f'<TRACK\nNAME "{bottom[0]}"\nVOLPAN {bottom[1]} 0 -1 -1 1\n>\n>'
        )
    left, right = _pair(
        tmp_path, body(('Guitar', '1'), ('Bass', '0.5')), body(('Bass', '0.5'), ('Guitar', '1')))
    result = preview.compare_versions(str(left), str(right))
    assert any(item['path'] == 'tracks[0].name' for item in result['differences'])
    found = {item['name']: item for item in result['mix']['tracks']}
    assert found == {
        'Guitar': {'name': 'Guitar', 'order': {'left': 0, 'right': 1}},
        'Bass': {'name': 'Bass', 'order': {'left': 1, 'right': 0}},
    }


def test_ambiguous_track_identity_is_not_paired(tmp_path):
    def body(top, bottom):
        return (
            '<REAPER_PROJECT 0.1\n'
            f'<TRACK\nNAME "Guitar"\nVOLPAN {top} 0 -1 -1 1\n>\n'
            f'<TRACK\nNAME "Guitar"\nVOLPAN {bottom} 0 -1 -1 1\n>\n>'
        )
    left, right = _pair(tmp_path, body('1', '0.5'), body('0.5', '1'))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix'] == {
        'identical': False,
        'tracks': [{'name': 'Guitar', 'limit': 'ambiguous-identity'}],
    }
    assert '0.5' not in json.dumps(result['mix'])


def test_added_fx_is_named_without_its_state(tmp_path):
    left, right = _pair(tmp_path, _chain([
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
    ]), _chain([
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
        ('VST: ReaComp (Cockos)', 'COMPSTATE'),
    ]))
    result = preview.compare_versions(str(left), str(right))
    assert result['mix']['tracks'] == [{
        'name': 'Guitar',
        'fx': [{
            'name': 'VST: ReaComp (Cockos)',
            'change': 'added',
            'order': {'left': None, 'right': 1},
        }],
    }]
    dumped = json.dumps(result)
    assert 'COMPSTATE' not in dumped and 'EQSTATE' not in dumped and 'plug.dylib' not in dumped


def test_plugin_window_and_bad_level_are_not_guessed(tmp_path):
    eq = (
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\n<FXCHAIN\nBYPASS 0 0 0\n'
        '<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\nSAMESTATE\nFLOATPOS {pos}\n'
        'FXID {fxid}\n>\n>\n>\n>'
    )
    left, right = _pair(
        tmp_path,
        eq.format(pos='1 2 3 4', fxid='{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}'),
        eq.format(pos='9 9 9 9', fxid='{BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB}'),
    )
    assert preview.compare_versions(str(left), str(right))['mix']['identical'] is True
    other = _project(tmp_path / 'Bad.RPP',
                     '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\nVOLPAN nope\n>\n>')
    found = preview.compare_versions(str(left), str(other))['mix']['tracks'][0]
    assert found['limit'] == 'level'
    assert 'level' not in found
    assert 'SAMESTATE' not in json.dumps(found)


def test_fx_metadata_after_the_plugin_is_state_not_a_chain_failure(tmp_path):
    def body(pos, env='ENVTEXT'):
        return (
            '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\n<FXCHAIN\n'
            'WNDRECT 0 0 1 1\nSHOW 0\nBYPASS 0 0 0\n'
            '<VST "VST: ReaEQ (Cockos)" plug.dylib 0 ""\nBODY\n>\n'
            f'FLOATPOS {pos}\nFXID {{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}}\n'
            f'<PARMENV 1 0\n{env}\n>\nWAK 0 0\n>\n>\n>'
        )
    left, right = _pair(tmp_path, body('1 2 3 4'), body('9 9 9 9'))
    result = preview.compare_versions(str(left), str(right))
    assert result['mix']['identical'] is True
    dumped = json.dumps(result)
    assert 'ENVTEXT' not in dumped and 'BODY' not in dumped and 'plug.dylib' not in dumped


def test_same_fxid_display_name_change(tmp_path):
    body = (
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\n<FXCHAIN\nBYPASS 0 0 0\n'
        '<VST "Old" plug.dylib 0 ""\nBODY\n>\nFXID {AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}\n>\n>\n>'
    )
    result = preview.compare_versions(*map(str, _pair(tmp_path, body, body.replace('Old', 'New'))))
    assert not result['mix']['identical']
    assert result['mix']['tracks'][0]['fx'] == [
        {'name': 'Old', 'display_name': {'left': 'Old', 'right': 'New'}}]


def test_fxid_after_the_plugin_pairs_a_reorder(tmp_path):
    def plug(fxid, state):
        return (
            'BYPASS 0 0 0\n<VST "VST: ReaEQ (Cockos)" plug.dylib 0 ""\n'
            f'{state}\n>\nFXID {fxid}\n'
        )
    left_fx = plug('{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}', 'ONE')
    right_fx = plug('{BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB}', 'TWO')
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\n<FXCHAIN\n' + left_fx + right_fx + '>\n>\n>',
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\n<FXCHAIN\n' + right_fx + left_fx + '>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    found = {item['order']['left']: item for item in result['mix']['tracks'][0]['fx']}
    assert found[0]['order'] == {'left': 0, 'right': 1}
    assert found[1]['order'] == {'left': 1, 'right': 0}
    assert result['mix']['tracks'][0].get('fx_limit') is None
    dumped = json.dumps(result)
    assert 'ONE' not in dumped and 'TWO' not in dumped and 'state_changed' not in dumped


def test_added_track_is_not_a_mix_match(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\nVOLPAN 1 0 -1 -1 1\n>\n>',
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\nVOLPAN 1 0 -1 -1 1\n>\n'
        '<TRACK\nNAME "Bass"\nVOLPAN 0.5 0 -1 -1 1\n<FXCHAIN\n'
        '<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\nSECRETTRACKFX\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['mix']['identical'] is False
    found = {item['name']: item for item in result['mix']['tracks']}
    assert 'Guitar' not in found
    assert found['Bass']['change'] == 'added'
    assert found['Bass']['level'] == {'left': None, 'right': 0.5}
    dumped = json.dumps(result)
    assert 'SECRETTRACKFX' not in dumped and 'reaeq.dylib' not in dumped


def test_unnamed_one_sided_track_is_not_a_mix_match(tmp_path):
    named = '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\nVOLPAN 1 0 -1 -1 1\n>\n>'
    added = (
        '<REAPER_PROJECT 0.1\n<TRACK\nNAME "Guitar"\nVOLPAN 1 0 -1 -1 1\n>\n'
        '<TRACK\nVOLPAN 0.25 0 -1 -1 1\n>\n>'
    )
    left, right = _pair(tmp_path, named, added)
    result = preview.compare_versions(str(left), str(right))
    assert result['mix']['identical'] is False
    blank = [item for item in result['mix']['tracks'] if item.get('name', 'x') == '']
    assert blank == [{
        'name': '',
        'change': 'added',
        'order': {'left': None, 'right': 1},
        'level': {'left': None, 'right': 0.25},
        'mute': {'left': None, 'right': 0},
    }]
    removed = _project(tmp_path / 'OnlyBlank.RPP', '<REAPER_PROJECT 0.1\n<TRACK\nVOLPAN 0.25 0 -1 -1 1\n>\n>')
    gone = preview.compare_versions(str(removed), str(left))
    assert gone['mix']['identical'] is False
    assert gone['mix']['tracks'][0]['change'] == 'removed'
    assert gone['mix']['tracks'][0]['name'] == ''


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


def test_summary_reports_positions_for_different_embedded_midi_in_same_slot(tmp_path):
    def project(position, velocity):
        return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
                '<TRACK\nNAME "Keys"\n<ITEM\nNAME "clip"\n'
                f'POSITION {position}\nLENGTH 1\n<SOURCE MIDI\nHASDATA 1 960 QN\n'
                f'E 0 90 3c {velocity}\nE 120 80 3c 00\n>\n>\n>\n>')

    result = preview.compare_versions(*map(str, _pair(
        tmp_path, project(0, '40'), project(2, '60'))))
    assert any('notes' in diff['path'] for diff in result['differences'])
    entry, = result['summary']
    assert entry['text'] == 'Keys, clip, Intro: before bar 1 beat 1; after bar 2 beat 1'


def test_summary_does_not_call_replaced_media_a_move(tmp_path):
    def project(filename, position):
        return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
                '<TRACK\nNAME "Guitar"\n<ITEM\n'
                f'POSITION {position}\nLENGTH 1\nNAME "riff"\n'
                f'<SOURCE WAVE\nFILE "{filename}"\n>\n>\n>\n>')

    result = preview.compare_versions(*map(str, _pair(
        tmp_path, project('old.wav', 0), project('new.wav', 2))))
    assert result['summary'] == [{
        'track': 'Guitar', 'item': 'riff', 'change': 'position',
        'limit': 'item-identity',
        'text': 'Guitar, riff: before 0.0 s; after 2.0 s; item identity is uncertain',
    }]
    assert not (tmp_path / 'old.wav').exists()


def test_summary_places_an_item_on_a_shared_bar(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 7 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 3.5\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 7 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 3.5\nLENGTH 3.5\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['differences']
    assert 'mix' in result
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'section': 'Intro',
        'change': 'position',
        'left': {'bar': 1, 'beat': 1},
        'right': {'bar': 2, 'beat': 1},
        'text': 'Guitar, riff, Intro: before bar 1 beat 1; after bar 2 beat 1',
    }]


@pytest.mark.parametrize('sides', [(True, True), (True, False), (False, True)])
@pytest.mark.parametrize('points', ['', 'PT 0 120 1\nPT 1 60 1\n'])
def test_summary_never_guesses_bars_with_tempo_envelope(tmp_path, sides, points):
    def project(position, envelope):
        chunk = f'<TEMPOENVEX\n{points}>\n' if envelope else ''
        return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n' + chunk +
                'MARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\n'
                f'POSITION {position}\nLENGTH 1\nNAME "riff"\n'
                '<SOURCE WAVE\nFILE "riff.wav"\n>\n>\n>\n>')

    result = preview.compare_versions(*map(str, _pair(
        tmp_path, project(0, sides[0]), project(2, sides[1]))))
    if sides[0] == sides[1]:
        entry, = result['summary']
    else:
        envelope, entry = result['summary']
        before, after = ('present' if side else 'absent' for side in sides)
        assert envelope == {
            'change': 'tempo-envelope',
            'limit': 'tempo-map',
            'text': f'tempo envelope before {before}; after {after}; '
                    'envelope points are not listed; this is not a bar',
        }
    assert entry['change'] == 'position'
    assert entry['limit'] == 'tempo-map'
    assert 'left' not in entry and 'right' not in entry and 'bar' not in entry['text']


def _envelope_project(points=None, position=0):
    chunk = '' if points is None else f'<TEMPOENVEX\n{points}\n>\n'
    return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n' + chunk +
            'MARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\n'
            f'POSITION {position}\nLENGTH 1\nNAME "riff"\n'
            '<SOURCE WAVE\nFILE "riff.wav"\n>\n>\n>\n>')


def test_summary_names_a_one_sided_tempo_envelope_without_its_points(tmp_path):
    result = preview.compare_versions(*map(str, _pair(
        tmp_path, _envelope_project(), _envelope_project('PT 8.25 137.5 1 SHAPE99'))))
    assert result['summary'] == [{
        'change': 'tempo-envelope',
        'limit': 'tempo-map',
        'text': 'tempo envelope before absent; after present; '
                'envelope points are not listed; this is not a bar',
    }]
    assert not any(character.isdigit() for character in result['summary'][0]['text'])
    assert result['differences'] == [{'path': 'tempo_envelope', 'left': False, 'right': True}]
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    dumped = json.dumps(result)
    for point in ('137.5', '8.25', 'SHAPE99', 'PT'):
        assert point not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_names_a_left_only_tempo_envelope_without_its_points(tmp_path):
    result = preview.compare_versions(*map(str, _pair(
        tmp_path, _envelope_project('PT 8.25 137.5 1 SHAPE99'), _envelope_project())))
    assert result['summary'] == [{
        'change': 'tempo-envelope',
        'limit': 'tempo-map',
        'text': 'tempo envelope before present; after absent; '
                'envelope points are not listed; this is not a bar',
    }]
    assert not any(character.isdigit() for character in result['summary'][0]['text'])
    assert result['differences'] == [{'path': 'tempo_envelope', 'left': True, 'right': False}]
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    dumped = json.dumps(result)
    for point in ('137.5', '8.25', 'SHAPE99', 'PT'):
        assert point not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_names_different_tempo_envelope_contents_without_listing_them(tmp_path):
    result = preview.compare_versions(*map(str, _pair(
        tmp_path, _envelope_project('PT 8.25 137.5 1 SHAPE99'),
        _envelope_project('PT 9.5 88.25 1 OTHER99'))))
    assert result['summary'] == [{
        'change': 'tempo-envelope',
        'limit': 'tempo-map',
        'text': 'tempo envelope contents differ; '
                'envelope points are not listed; this is not a bar or a bpm',
    }]
    assert not any(character.isdigit() for character in result['summary'][0]['text'])
    assert result['differences'] == [{
        'path': 'tempo_envelope_contents', 'left': None, 'right': None, 'limit': 'unlisted'}]
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    dumped = json.dumps(result)
    for point in ('137.5', '8.25', 'SHAPE99', '88.25', '9.5', 'OTHER99', 'PT'):
        assert point not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_does_not_turn_a_tempo_point_into_a_bar_or_a_bpm(tmp_path):
    result = preview.compare_versions(*map(str, _pair(
        tmp_path, _envelope_project('PT 2.0 90 1 262148'),
        _envelope_project('PT 2.0 140 1 196612'))))
    assert result['summary'] == [{
        'change': 'tempo-envelope',
        'limit': 'tempo-map',
        'text': 'tempo envelope contents differ; '
                'envelope points are not listed; this is not a bar or a bpm',
    }]
    text = result['summary'][0]['text']
    assert not any(character.isdigit() for character in text)
    assert 'bar 2' not in text
    assert 'beat' not in text
    assert result['differences'] == [{
        'path': 'tempo_envelope_contents', 'left': None, 'right': None, 'limit': 'unlisted'}]
    assert 'tempo' not in [entry['path'] for entry in result['differences']]
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    # The returned paths include pytest's numbered temp directory, such as pytest-90.
    dumped = json.dumps(result).replace(str(tmp_path), '')
    for point in ('90', '140', '262148', '196612', '2.0', 'PT'):
        assert point not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_does_not_turn_tempo_envelope_header_tokens_into_a_bar_or_a_bpm(tmp_path):
    left = _envelope_project('PT 4 100 1')
    right = left.replace('<TEMPOENVEX\n', '<TEMPOENVEX 9.25 7 HDR9\n')
    assert right != left
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'change': 'tempo-envelope',
        'limit': 'tempo-map',
        'text': 'tempo envelope contents differ; '
                'envelope points are not listed; this is not a bar or a bpm',
    }]
    text = result['summary'][0]['text']
    assert not any(character.isdigit() for character in text)
    assert 'bar' not in text.replace('not a bar', '')
    assert result['differences'] == [{
        'path': 'tempo_envelope_contents', 'left': None, 'right': None, 'limit': 'unlisted'}]
    assert 'tempo' not in [entry['path'] for entry in result['differences']]
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    dumped = json.dumps(result).replace(str(tmp_path), '')
    for token in ('9.25', 'HDR9', 'PT'):
        assert token not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_does_not_treat_a_tempo_envelope_header_as_an_inner_line(tmp_path):
    right = _envelope_project('PT 4 100 1')
    left = right.replace('<TEMPOENVEX\nPT 4 100 1\n', '<TEMPOENVEX PT 4 100 1\n')
    assert left != right
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['identical'] is False
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['summary'] == [{
        'change': 'tempo-envelope',
        'limit': 'tempo-map',
        'text': 'tempo envelope contents differ; '
                'envelope points are not listed; this is not a bar or a bpm',
    }]
    assert not any(character.isdigit() for character in result['summary'][0]['text'])
    assert result['differences'] == [{
        'path': 'tempo_envelope_contents', 'left': None, 'right': None, 'limit': 'unlisted'}]
    assert 'tempo' not in [entry['path'] for entry in result['differences']]
    dumped = json.dumps(result).replace(str(tmp_path), '')
    for token in ('PT', '100'):
        assert token not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_does_not_let_a_nested_tempo_envelope_closer_become_a_bpm(tmp_path):
    def project(position, inner, later):
        return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n<TEMPOENVEX\n<ITEM\n'
                f'POSITION {position}\n>\nTEMPO {inner}\n>\nTEMPO {later}\n'
                'MARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\n'
                'POSITION 0\nLENGTH 1\nNAME "riff"\n'
                '<SOURCE WAVE\nFILE "riff.wav"\n>\n>\n>\n>')

    result = preview.compare_versions(*map(str, _pair(
        tmp_path, project(0, '90 4 4', '100 4 4'), project(1, '140 7 8', '110 4 4'))))
    assert result['identical'] is False
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['summary'] == [{
        'change': 'tempo-envelope',
        'limit': 'tempo-map',
        'text': 'tempo envelope contents differ; '
                'envelope points are not listed; this is not a bar or a bpm',
    }]
    # The TEMPO line after the envelope's own closer is still a project tempo.
    assert result['differences'] == [
        {'path': 'tempo', 'left': [[120, 4, 4], [100, 4, 4]],
         'right': [[120, 4, 4], [110, 4, 4]]},
        {'path': 'tempo_envelope_contents', 'left': None, 'right': None, 'limit': 'unlisted'},
    ]
    dumped = json.dumps(result).replace(str(tmp_path), '')
    for token in ('90', '140', '7 8'):
        assert token not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_does_not_let_a_self_closing_envelope_line_swallow_a_tempo(tmp_path):
    def project(inner, later):
        return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n<TEMPOENVEX\n<ITEM>\n'
                f'TEMPO {inner}\n>\nTEMPO {later}\n'
                'MARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\n'
                'POSITION 0\nLENGTH 1\nNAME "riff"\n'
                '<SOURCE WAVE\nFILE "riff.wav"\n>\n>\n>\n>')

    result = preview.compare_versions(*map(str, _pair(
        tmp_path, project('90 4 4', '100 4 4'), project('140 7 8', '110 4 4'))))
    assert result['identical'] is False
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['summary'] == [{
        'change': 'tempo-envelope',
        'limit': 'tempo-map',
        'text': 'tempo envelope contents differ; '
                'envelope points are not listed; this is not a bar or a bpm',
    }]
    # The TEMPO line after the envelope's own closer is still a project tempo.
    assert result['differences'] == [
        {'path': 'tempo', 'left': [[120, 4, 4], [100, 4, 4]],
         'right': [[120, 4, 4], [110, 4, 4]]},
        {'path': 'tempo_envelope_contents', 'left': None, 'right': None, 'limit': 'unlisted'},
    ]
    dumped = json.dumps(result).replace(str(tmp_path), '')
    for token in ('90', '140', '7 8'):
        assert token not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_says_nothing_when_tempo_envelope_contents_match(tmp_path):
    result = preview.compare_versions(*map(str, _pair(
        tmp_path, _envelope_project('PT 8.25 137.5 1 SHAPE99\nPT 9.5 88.25 1 OTHER99'),
        _envelope_project('    PT 8.25 137.5 1 SHAPE99\n\n\tPT 9.5 88.25 1 OTHER99  '))))
    assert result['summary'] == []
    assert result['differences'] == []
    assert result['identical'] is True
    assert result['mix'] == {'identical': True, 'tracks': []}
    dumped = json.dumps(result)
    for point in ('137.5', '8.25', 'SHAPE99', '88.25', '9.5', 'OTHER99', 'PT'):
        assert point not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_says_nothing_when_tempo_envelope_header_tokens_match(tmp_path):
    project = _envelope_project('PT 4 100 1')
    left = project.replace('<TEMPOENVEX\n', '<TEMPOENVEX 9.25 7 HDR9\n')
    right = project.replace('<TEMPOENVEX\n', '<TEMPOENVEX   9.25 7 HDR9\n')
    assert len({project, left, right}) == 3
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == []
    assert result['differences'] == []
    assert result['identical'] is True
    assert result['mix'] == {'identical': True, 'tracks': []}
    dumped = json.dumps(result).replace(str(tmp_path), '')
    for token in ('9.25', 'HDR9', 'PT'):
        assert token not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_does_not_copy_tempo_envelope_points_when_both_sides_have_one(tmp_path):
    result = preview.compare_versions(*map(str, _pair(
        tmp_path, _envelope_project('PT 8.25 137.5 1 SHAPE99'),
        _envelope_project('PT 9.5 88.25 1 OTHER99', position=2))))
    assert result['summary'] == [{
        'change': 'tempo-envelope',
        'limit': 'tempo-map',
        'text': 'tempo envelope contents differ; '
                'envelope points are not listed; this is not a bar or a bpm',
    }, {
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'tempo-map',
        'text': 'Guitar, riff: before 0.0 s; after 2.0 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][1]['text']
    assert result['differences'] == [
        {'path': 'tempo_envelope_contents', 'left': None, 'right': None, 'limit': 'unlisted'},
        {'path': 'tracks[0].items[0].position', 'left': 0.0, 'right': 2.0},
    ]
    assert 'tempo_envelope' not in [entry['path'] for entry in result['differences']]
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    dumped = json.dumps(result)
    for point in ('137.5', '8.25', 'SHAPE99', '88.25', '9.5', 'OTHER99', 'PT'):
        assert point not in dumped
    assert not (tmp_path / 'riff.wav').exists()


def test_summary_does_not_guess_a_bar_when_the_tempo_map_changes(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 7 4\nMARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\nPOSITION 0\nLENGTH 3.5\nNAME "riff"\n<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 90 4 4\nMARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\nPOSITION 3.5\nLENGTH 3.5\nNAME "riff"\n<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['differences']
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'tempo-map',
        'text': 'Guitar, riff: before 0.0 s; after 3.5 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


def test_summary_does_not_round_an_off_grid_position(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\nPOSITION 0.25\nLENGTH 1\nNAME "riff"\n<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'off-grid',
        'text': 'Guitar, riff: before 0.0 s; after 0.25 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


@pytest.mark.parametrize('bpm', [120, 100, 1])
def test_on_bar_returns_none_when_beats_overflow_a_float(bpm):
    assert preview._on_bar(1e308, bpm, 4) is None
    assert preview._on_bar(2, 120, 4) == {'bar': 2, 'beat': 1}


def test_on_bar_returns_none_when_the_beat_duration_overflows():
    assert preview._on_bar(2.4, 1e-320, 4) is None


def test_quarter_metre_rejects_a_tempo_too_large_for_a_float():
    assert preview._quarter_metre([(10 ** 400, 4, 4)]) is None


@pytest.mark.parametrize('tempo', ['120 4 4', '100 4 4', '1 4 4'])
def test_summary_does_not_overflow_a_bar_for_a_huge_finite_position(tmp_path, tempo):
    def project(position):
        return ('<REAPER_PROJECT 0.1\n'
                f'TEMPO {tempo}\nMARKER 1 0 "Intro" 0\n'
                '<TRACK\nNAME "Guitar"\n<ITEM\n'
                f'POSITION {position}\nLENGTH 1\nNAME "riff"\n'
                '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>')

    result = preview.compare_versions(*map(str, _pair(
        tmp_path, project(0), project('1e308'))))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'off-grid',
        'text': 'Guitar, riff: before 0.0 s; after 1e+308 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


@pytest.mark.parametrize('tempo', ['120 4 4', '100 4 4', '1 4 4'])
@pytest.mark.parametrize('change', ['added', 'removed'])
def test_summary_one_sided_huge_finite_position_has_no_bar(tmp_path, tempo, change):
    full = _guitar_project(_wave_items(
        dict(name='riff', position='1e308'),
    ), tempo=tempo)
    empty = _guitar_project('', tempo=tempo)
    left, right = (empty, full) if change == 'added' else (full, empty)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': change,
        'limit': 'off-grid',
        'text': f'Guitar, riff {change}: 1e+308 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


def test_summary_does_not_invent_a_bar_for_a_tiny_tempo(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0),
    ), tempo='1e-320 4 4')
    right = _guitar_project(_wave_items(
        dict(name='riff', position=2.4),
    ), tempo='1e-320 4 4')
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'off-grid',
        'text': 'Guitar, riff: before 0.0 s; after 2.4 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


def test_summary_does_not_crash_or_invent_a_bar_for_a_huge_integer_tempo(tmp_path):
    tempo = '1' + '0' * 399 + ' 4 4'
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0),
    ), tempo=tempo)
    right = _guitar_project(_wave_items(
        dict(name='riff', position=2),
    ), tempo=tempo)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'tempo-map',
        'text': 'Guitar, riff: before 0.0 s; after 2.0 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


@pytest.mark.parametrize('tempo,position', [
    ('120 4 4', 2),
    ('100 4 4', 2.4),
    ('1 4 4', 240),
])
def test_summary_still_places_on_grid_positions_at_ordinary_tempos(tmp_path, tempo, position):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0),
    ), tempo=tempo)
    right = _guitar_project(_wave_items(
        dict(name='riff', position=position),
    ), tempo=tempo)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'section': 'Intro',
        'left': {'bar': 1, 'beat': 1},
        'right': {'bar': 2, 'beat': 1},
        'text': 'Guitar, riff, Intro: before bar 1 beat 1; after bar 2 beat 1',
    }]


def test_summary_names_a_missing_section(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n<TRACK\nNAME "Guitar"\n<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n<TRACK\nNAME "Guitar"\n<ITEM\nPOSITION 2\nLENGTH 1\nNAME "riff"\n<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'section',
        'text': 'Guitar, riff: before 0.0 s; after 2.0 s; no single section marker covers both positions',
    }]
    assert 'bar' not in result['summary'][0]['text']


def test_summary_does_not_invent_a_bar_for_a_fader(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 7 4\nMARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\nVOLPAN 1 0 -1 -1 1\nMUTESOLO 0 0 0\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 7 4\nMARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\nVOLPAN 0.5 0 -1 -1 1\nMUTESOLO 1 0 0\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix']['identical'] is False
    assert result['summary'] == [
        {
            'track': 'Guitar',
            'change': 'level',
            'limit': 'no-position',
            'text': 'Guitar level 1 to 0.5; this is the track fader, not a bar',
        },
        {
            'track': 'Guitar',
            'change': 'mute',
            'limit': 'no-position',
            'text': 'Guitar mute 0 to 1; this is the track mute, not a bar',
        },
    ]


def test_summary_does_not_guess_a_bar_for_an_infinite_tempo(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO inf 7 4\nMARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\nPOSITION 0\nLENGTH 3.5\nNAME "riff"\n<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO inf 7 4\nMARKER 1 0 "Intro" 0\n<TRACK\nNAME "Guitar"\n<ITEM\nPOSITION 3.5\nLENGTH 3.5\nNAME "riff"\n<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'tempo-map',
        'text': 'Guitar, riff: before 0.0 s; after 3.5 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


def test_summary_does_not_narrate_an_inserted_item_as_a_move(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 2\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert any(item['path'] == 'tracks[0].items[0].position' for item in result['differences'])
    assert result['summary'] == [
        {
            'track': 'Guitar',
            'change': 'item-count',
            'limit': 'item-count',
            'left': 1,
            'right': 2,
            'text': 'Guitar item count 1 to 2; which item was inserted is not named',
        },
    ]
    assert not any(item.get('change') == 'position' for item in result['summary'])
    assert 'before' not in result['summary'][0]['text']
    assert 'after' not in result['summary'][0]['text']
    assert 'bar' not in result['summary'][0]['text']
    assert 'moves' not in result['summary'][0]['text']
    assert ' moved' not in result['summary'][0]['text']


def test_summary_does_not_narrate_a_same_name_insertion_as_a_move(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=2, iguid=_IGUID_C),
        dict(name='solo', position=4, iguid=_IGUID_B),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='riff', position=2, iguid=_IGUID_C),
        dict(name='solo', position=4, iguid=_IGUID_B),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'added',
        'section': 'Intro',
        'position': {'bar': 1, 'beat': 1},
        'text': 'Guitar, riff added, Intro: bar 1 beat 1',
    }]
    assert not any(item.get('change') == 'position' for item in result['summary'])
    assert 'before' not in result['summary'][0]['text']
    assert 'after' not in result['summary'][0]['text']


def test_summary_does_not_narrate_a_same_name_removal_as_a_move(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='riff', position=2, iguid=_IGUID_C),
        dict(name='solo', position=4, iguid=_IGUID_B),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=2, iguid=_IGUID_C),
        dict(name='solo', position=4, iguid=_IGUID_B),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'removed',
        'section': 'Intro',
        'position': {'bar': 1, 'beat': 1},
        'text': 'Guitar, riff removed, Intro: bar 1 beat 1',
    }]
    assert not any(item.get('change') == 'position' for item in result['summary'])
    assert 'before' not in result['summary'][0]['text']
    assert 'after' not in result['summary'][0]['text']


def test_summary_names_an_insert_bypass_without_a_bar(tmp_path):
    secret = 'SECRETPLUGINSTATE'
    body = (
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n<FXCHAIN\n'
        'BYPASS {flag} 0 0\n<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\n'
        f'{secret}\n>\n>\n>\n>'
    )
    left, right = _pair(tmp_path, body.format(flag=0), body.format(flag=1))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix']['identical'] is False
    assert result['summary'] == [{
        'track': 'Guitar',
        'fx': 'VST: ReaEQ (Cockos)',
        'change': 'bypass',
        'limit': 'no-position',
        'text': 'Guitar, VST: ReaEQ (Cockos) bypass off to on; this is a track insert, not a bar',
    }]
    assert secret not in json.dumps(result['summary'])
    assert 'beat' not in result['summary'][0]['text']
    assert 'reaeq.dylib' not in json.dumps(result['summary'])


def test_summary_names_an_insert_state_change_without_its_body(tmp_path):
    secret = 'SECRETPLUGINSTATE'
    body = (
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n<FXCHAIN\n'
        'BYPASS 0 0 0\n<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\n'
        '{state}\n>\n>\n>\n>'
    )
    left, right = _pair(tmp_path, body.format(state=secret), body.format(state='OTHERSTATE'))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix']['identical'] is False
    assert result['summary'] == [{
        'track': 'Guitar',
        'fx': 'VST: ReaEQ (Cockos)',
        'change': 'state',
        'limit': 'no-position',
        'text': 'Guitar, VST: ReaEQ (Cockos) state changed; this is a track insert, not a bar',
    }]
    dumped = json.dumps(result['summary'])
    assert secret not in dumped and 'OTHERSTATE' not in dumped and 'reaeq.dylib' not in dumped
    assert 'beat' not in result['summary'][0]['text']


def test_summary_names_an_added_insert_without_its_body(tmp_path):
    left, right = _pair(tmp_path, _chain([
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
    ]), _chain([
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
        ('VST: ReaComp (Cockos)', 'COMPSTATE'),
    ]))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix']['identical'] is False
    assert result['summary'] == [{
        'track': 'Guitar',
        'fx': 'VST: ReaComp (Cockos)',
        'change': 'added',
        'limit': 'no-position',
        'text': 'Guitar, VST: ReaComp (Cockos) added; this is a track insert, not a bar',
    }]
    dumped = json.dumps(result['summary'])
    assert 'COMPSTATE' not in dumped and 'EQSTATE' not in dumped and 'plug.dylib' not in dumped
    assert 'beat' not in result['summary'][0]['text']


def test_summary_names_a_removed_insert_without_its_body(tmp_path):
    left, right = _pair(tmp_path, _chain([
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
        ('VST: ReaComp (Cockos)', 'COMPSTATE'),
    ]), _chain([
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
    ]))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix']['identical'] is False
    assert result['summary'] == [{
        'track': 'Guitar',
        'fx': 'VST: ReaComp (Cockos)',
        'change': 'removed',
        'limit': 'no-position',
        'text': 'Guitar, VST: ReaComp (Cockos) removed; this is a track insert, not a bar',
    }]
    dumped = json.dumps(result['summary'])
    assert 'COMPSTATE' not in dumped and 'EQSTATE' not in dumped and 'plug.dylib' not in dumped
    assert 'beat' not in result['summary'][0]['text']


def test_summary_names_an_insert_offline_change_without_a_bar(tmp_path):
    body = (
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n<FXCHAIN\n'
        'BYPASS 0 {flag} 0\n<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\n'
        'SAMESTATE\n>\n>\n>\n>'
    )
    left, right = _pair(tmp_path, body.format(flag=0), body.format(flag=1))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix']['identical'] is False
    assert result['summary'] == [{
        'track': 'Guitar',
        'fx': 'VST: ReaEQ (Cockos)',
        'change': 'offline',
        'limit': 'no-position',
        'text': 'Guitar, VST: ReaEQ (Cockos) offline off to on; this is a track insert, not a bar',
    }]
    dumped = json.dumps(result['summary'])
    assert 'SAMESTATE' not in dumped and 'reaeq.dylib' not in dumped
    assert 'beat' not in result['summary'][0]['text']


def test_summary_names_an_insert_reorder_without_a_bar(tmp_path):
    left, right = _pair(tmp_path, _chain([
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
        ('VST: ReaComp (Cockos)', 'COMPSTATE'),
    ]), _chain([
        ('VST: ReaComp (Cockos)', 'COMPSTATE'),
        ('VST: ReaEQ (Cockos)', 'EQSTATE'),
    ]))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix']['identical'] is False
    assert result['summary'] == [
        {
            'track': 'Guitar',
            'fx': 'VST: ReaEQ (Cockos)',
            'change': 'order',
            'limit': 'no-position',
            'text': 'Guitar, VST: ReaEQ (Cockos) order 0 to 1; this is the insert chain, not a bar',
        },
        {
            'track': 'Guitar',
            'fx': 'VST: ReaComp (Cockos)',
            'change': 'order',
            'limit': 'no-position',
            'text': 'Guitar, VST: ReaComp (Cockos) order 1 to 0; this is the insert chain, not a bar',
        },
    ]
    dumped = json.dumps(result['summary'])
    assert 'EQSTATE' not in dumped and 'COMPSTATE' not in dumped and 'plug.dylib' not in dumped
    assert 'beat' not in dumped


def test_summary_names_whole_chain_bypass_without_a_bar(tmp_path):
    secret = 'SECRETPLUGINSTATE'
    body = (
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\nFX {flag}\n<FXCHAIN\n'
        'BYPASS 0 0 0\n<VST "VST: ReaEQ (Cockos)" reaeq.dylib 0 ""\n'
        f'{secret}\n>\n>\n>\n>'
    )
    left, right = _pair(tmp_path, body.format(flag=1), body.format(flag=0))
    result = preview.compare_versions(str(left), str(right))
    assert result['identical'] is True
    assert result['mix']['identical'] is False
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'fx-bypass',
        'limit': 'no-position',
        'text': 'Guitar whole-chain bypass off to on; this is not a bar',
    }]
    dumped = json.dumps(result['summary'])
    assert secret not in dumped and 'reaeq.dylib' not in dumped
    assert 'beat' not in result['summary'][0]['text']


def test_summary_names_an_added_item_on_a_shared_bar_without_calling_it_a_move(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 2\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[0]']['left'] is None
    assert found['tracks[0].items[0]']['right']['name'] == 'riff'
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'added',
        'section': 'Intro',
        'position': {'bar': 2, 'beat': 1},
        'text': 'Guitar, riff added, Intro: bar 2 beat 1',
    }]
    assert 'moved' not in result['summary'][0]['text']
    assert 'Media/riff.wav' not in json.dumps(result['summary'])
    assert not (tmp_path / 'Media' / 'riff.wav').exists()


def test_summary_names_an_added_item_in_seconds_when_the_tempo_map_changes(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 90 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 2\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'added',
        'limit': 'tempo-map',
        'text': 'Guitar, riff added: 2.0 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']
    assert 'moved' not in result['summary'][0]['text']


def test_summary_names_an_added_off_grid_item_in_seconds(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0.25\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'added',
        'limit': 'off-grid',
        'text': 'Guitar, riff added: 0.25 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


def test_summary_names_an_added_item_when_no_section_covers_it(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n<TRACK\nNAME "Guitar"\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 2\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'added',
        'limit': 'section',
        'text': 'Guitar, riff added: 2.0 s; no single section marker covers the position',
    }]
    assert 'bar' not in result['summary'][0]['text']


def test_summary_names_a_removed_item_on_a_shared_bar_without_calling_it_a_move(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 2\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[0]']['right'] is None
    assert found['tracks[0].items[0]']['left']['name'] == 'riff'
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'removed',
        'section': 'Intro',
        'position': {'bar': 2, 'beat': 1},
        'text': 'Guitar, riff removed, Intro: bar 2 beat 1',
    }]
    assert ' moved' not in result['summary'][0]['text']
    assert 'moves' not in result['summary'][0]['text']
    assert 'Media/riff.wav' not in json.dumps(result['summary'])
    assert not (tmp_path / 'Media' / 'riff.wav').exists()


def test_summary_names_a_removed_item_in_seconds_when_the_tempo_map_changes(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 2\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 90 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'removed',
        'limit': 'tempo-map',
        'text': 'Guitar, riff removed: 2.0 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']
    assert ' moved' not in result['summary'][0]['text']
    assert 'moves' not in result['summary'][0]['text']


def test_summary_names_an_item_length_in_seconds_without_a_bar(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 2\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[0].length'] == {
        'path': 'tracks[0].items[0].length', 'left': 1.0, 'right': 2.0,
    }
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'length',
        'limit': 'duration',
        'text': 'Guitar, riff length 1.0 s to 2.0 s; this is a duration, not a bar',
    }]
    assert 'bar ' not in result['summary'][0]['text']
    assert ' moved' not in result['summary'][0]['text']
    assert 'Media/riff.wav' not in json.dumps(result['summary'])
    assert not (tmp_path / 'Media' / 'riff.wav').exists()


def test_summary_names_a_length_and_a_position_without_turning_length_into_a_bar(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 2\nLENGTH 2\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['summary'] == [
        {
            'track': 'Guitar',
            'item': 'riff',
            'section': 'Intro',
            'change': 'position',
            'left': {'bar': 1, 'beat': 1},
            'right': {'bar': 2, 'beat': 1},
            'text': 'Guitar, riff, Intro: before bar 1 beat 1; after bar 2 beat 1',
        },
        {
            'track': 'Guitar',
            'item': 'riff',
            'change': 'length',
            'limit': 'duration',
            'text': 'Guitar, riff length 1.0 s to 2.0 s; this is a duration, not a bar',
        },
    ]
    assert 'bar ' not in result['summary'][1]['text']


def test_summary_does_not_guess_an_unreadable_fader(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\nVOLPAN 1 0 -1 -1 1\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\nVOLPAN nope\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['mix']['tracks'][0]['limit'] == 'level'
    assert 'level' not in result['mix']['tracks'][0]
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'level',
        'limit': 'unreadable',
        'text': 'Guitar level could not be read; this is the track fader, not a bar',
    }]
    assert 'nope' not in json.dumps(result['summary'])
    assert 'bar ' not in result['summary'][0]['text']


def test_summary_counts_a_longer_list_without_naming_the_inserted_item(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n'
        '<ITEM\nPOSITION 2\nLENGTH 1\nNAME "extra"\n'
        '<SOURCE WAVE\nFILE "Media/extra.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[1]']['left'] is None
    assert found['tracks[0].items[1]']['right']['name'] == 'extra'
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'item-count',
        'limit': 'item-count',
        'left': 1,
        'right': 2,
        'text': 'Guitar item count 1 to 2; which item was inserted is not named',
    }]
    dumped = json.dumps(result['summary'])
    assert 'extra' not in dumped
    assert 'Media/extra.wav' not in dumped
    assert 'Media/riff.wav' not in dumped
    assert ' moved' not in result['summary'][0]['text']
    assert 'moves' not in result['summary'][0]['text']
    assert 'bar' not in result['summary'][0]['text']
    assert not (tmp_path / 'Media' / 'extra.wav').exists()


def test_summary_names_level_mute_without_a_number(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\nVOLPAN 1 0 -1 -1 1\nMUTESOLO 0 0 0\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\nVOLPAN nope\nMUTESOLO nope\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    found = result['mix']['tracks'][0]
    assert found['limit'] == 'level-mute'
    assert 'level' not in found
    assert 'mute' not in found
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'level-mute',
        'limit': 'level-mute',
        'text': 'Guitar level and mute could not be read; this is not a bar',
    }]
    dumped = json.dumps(result['summary'])
    assert 'nope' not in dumped
    assert 'bar ' not in result['summary'][0]['text']
    assert not any(character.isdigit() for character in result['summary'][0]['text'])


def test_summary_counts_a_longer_left_list_without_naming_the_removed_item(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n'
        '<ITEM\nPOSITION 2\nLENGTH 1\nNAME "extra"\n'
        '<SOURCE WAVE\nFILE "Media/extra.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[1]']['right'] is None
    assert found['tracks[0].items[1]']['left']['name'] == 'extra'
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'item-count',
        'limit': 'item-count',
        'left': 2,
        'right': 1,
        'text': 'Guitar item count 2 to 1; which item was removed is not named',
    }]
    dumped = json.dumps(result['summary'])
    assert 'extra' not in dumped
    assert 'Media/extra.wav' not in dumped
    assert 'Media/riff.wav' not in dumped
    assert ' moved' not in result['summary'][0]['text']
    assert 'moves' not in result['summary'][0]['text']
    assert 'bar' not in result['summary'][0]['text']
    assert not (tmp_path / 'Media' / 'extra.wav').exists()


def test_summary_names_an_unreadable_mute_without_a_number(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\nVOLPAN 1 0 -1 -1 1\nMUTESOLO 0 0 0\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\nVOLPAN 1 0 -1 -1 1\nMUTESOLO nope\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    found = result['mix']['tracks'][0]
    assert found['limit'] == 'mute'
    assert 'mute' not in found
    assert 'level' not in found
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'mute',
        'limit': 'unreadable',
        'text': 'Guitar mute could not be read; this is the track mute, not a bar',
    }]
    dumped = json.dumps(result['summary'])
    assert 'nope' not in dumped
    assert 'bar ' not in result['summary'][0]['text']
    assert not any(character.isdigit() for character in result['summary'][0]['text'])


def test_summary_names_a_missing_length_without_a_number(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[0].length']['left'] == 1.0
    assert found['tracks[0].items[0].length']['right'] is None
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'length',
        'limit': 'unreadable',
        'text': 'Guitar, riff length could not be read; this is a duration, not a bar',
    }]
    assert 'Media/riff.wav' not in json.dumps(result['summary'])
    assert 'bar ' not in result['summary'][0]['text']
    assert not any(character.isdigit() for character in result['summary'][0]['text'])
    assert not (tmp_path / 'Media' / 'riff.wav').exists()


def test_summary_does_not_state_a_length_when_sources_differ(tmp_path):
    left, right = _pair(
        tmp_path,
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 1\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/old.wav"\n>\n>\n>\n>',
        '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
        '<TRACK\nNAME "Guitar"\n'
        '<ITEM\nPOSITION 0\nLENGTH 2\nNAME "riff"\n'
        '<SOURCE WAVE\nFILE "Media/new.wav"\n>\n>\n>\n>',
    )
    result = preview.compare_versions(str(left), str(right))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'length',
        'limit': 'item-identity',
        'text': 'Guitar, riff length was not compared; item identity is uncertain',
    }]
    dumped = json.dumps(result['summary'])
    assert 'old.wav' not in dumped
    assert 'new.wav' not in dumped
    assert ' moved' not in result['summary'][0]['text']
    assert 'bar' not in result['summary'][0]['text']
    assert not any(character.isdigit() for character in result['summary'][0]['text'])
    assert not (tmp_path / 'Media' / 'old.wav').exists()


def test_summary_names_an_inserted_item_with_matching_iguid(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid=_IGUID_B),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['identical'] is False
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[1].name'] == {
        'path': 'tracks[0].items[1].name', 'left': 'solo', 'right': 'extra'}
    assert found['tracks[0].items[2]']['left'] is None
    assert found['tracks[0].items[2]']['right']['name'] == 'solo'
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'extra',
        'change': 'added',
        'section': 'Intro',
        'position': {'bar': 2, 'beat': 1},
        'text': 'Guitar, extra added, Intro: bar 2 beat 1',
    }]
    assert 'which item' not in result['summary'][0]['text']


def test_summary_names_a_removed_item_with_matching_iguid(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid=_IGUID_B),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['identical'] is False
    found = {item['path']: item for item in result['differences']}
    assert found['tracks[0].items[1].name'] == {
        'path': 'tracks[0].items[1].name', 'left': 'extra', 'right': 'solo'}
    assert found['tracks[0].items[2]']['right'] is None
    assert found['tracks[0].items[2]']['left']['name'] == 'solo'
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'extra',
        'change': 'removed',
        'section': 'Intro',
        'position': {'bar': 2, 'beat': 1},
        'text': 'Guitar, extra removed, Intro: bar 2 beat 1',
    }]
    assert 'which item' not in result['summary'][0]['text']


@pytest.mark.parametrize('missing', ['inserted', 'matched'])
def test_summary_counts_when_an_item_iguid_is_missing(tmp_path, missing):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    right_items = [
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid=_IGUID_B),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ]
    del right_items[1 if missing == 'inserted' else 2]['iguid']
    right = _guitar_project(_wave_items(*right_items))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'item-count',
        'limit': 'item-count',
        'left': 2,
        'right': 3,
        'text': 'Guitar item count 2 to 3; which item was inserted is not named',
    }]
    assert 'extra' not in json.dumps(result['summary'])


def test_summary_counts_when_an_item_iguid_is_malformed(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid='{NOT-A-GUID}'),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'item-count',
        'limit': 'item-count',
        'left': 1,
        'right': 2,
        'text': 'Guitar item count 1 to 2; which item was inserted is not named',
    }]
    assert 'extra' not in json.dumps(result['summary'])


def test_summary_counts_when_item_iguids_are_duplicated(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'item-count',
        'limit': 'item-count',
        'left': 2,
        'right': 3,
        'text': 'Guitar item count 2 to 3; which item was inserted is not named',
    }]
    assert 'extra' not in json.dumps(result['summary'])


def test_summary_does_not_name_items_when_no_iguid_matches(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_B),
        dict(name='extra', position=2, iguid=_IGUID_D),
        dict(name='solo', position=4, iguid=_IGUID_E),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'item-count',
        'limit': 'item-count',
        'left': 2,
        'right': 3,
        'text': 'Guitar item count 2 to 3; which item was inserted is not named',
    }]
    assert 'extra' not in json.dumps(result['summary'])


def test_summary_names_an_inserted_item_in_seconds_without_a_shared_tempo(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
    ), tempo='120 4 4')
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid=_IGUID_B),
    ), tempo='90 4 4')
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'extra',
        'change': 'added',
        'limit': 'tempo-map',
        'text': 'Guitar, extra added: 2.0 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


@pytest.mark.parametrize('change', ['added', 'removed'])
@pytest.mark.parametrize('position', ['nan', 'inf', '-inf'])
def test_summary_names_an_iguid_item_with_an_unreadable_position(tmp_path, change, position):
    full = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=position, iguid=_IGUID_B),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    other = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    left, right = (other, full) if change == 'added' else (full, other)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'extra',
        'change': change,
        'limit': 'unreadable',
        'text': f'Guitar, extra {change}: position could not be read',
    }]
    line = result['summary'][0]['text']
    assert 'nan' not in line and 'inf' not in line and 'bar' not in line


@pytest.mark.parametrize('tempo', ['120 4 4', '100 4 4', '1 4 4'])
@pytest.mark.parametrize('change', ['added', 'removed'])
def test_summary_does_not_overflow_a_bar_for_a_huge_finite_iguid_position(tmp_path, change, tempo):
    full = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position='1e308', iguid=_IGUID_B),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ), tempo=tempo)
    other = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ), tempo=tempo)
    left, right = (other, full) if change == 'added' else (full, other)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'extra',
        'change': change,
        'limit': 'off-grid',
        'text': f'Guitar, extra {change}: 1e+308 s; musical position was not calculated',
    }]
    assert 'bar' not in result['summary'][0]['text']


@pytest.mark.parametrize('change', ['added', 'removed'])
@pytest.mark.parametrize('position', ['nan', 'inf'])
def test_summary_one_sided_item_with_an_unreadable_position(tmp_path, change, position):
    full = _guitar_project(_wave_items(
        dict(name='riff', position=position, iguid=_IGUID_A),
    ))
    empty = _guitar_project('')
    left, right = (empty, full) if change == 'added' else (full, empty)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': change,
        'limit': 'unreadable',
        'text': f'Guitar, riff {change}: position could not be read',
    }]
    line = result['summary'][0]['text']
    assert 'nan' not in line and 'inf' not in line and 'bar' not in line


@pytest.mark.parametrize('left_position,right_position', [
    ('nan', '0'),
    ('inf', '0'),
    ('-inf', '0'),
    ('0', 'nan'),
    ('0', 'inf'),
    ('0', '-inf'),
])
def test_summary_equal_count_item_with_an_unreadable_position(
        tmp_path, left_position, right_position):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=left_position),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=right_position),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'unreadable',
        'text': 'Guitar, riff: position could not be read',
    }]
    entry = result['summary'][0]
    assert 'left' not in entry and 'right' not in entry and 'position' not in entry
    line = entry['text']
    assert 'nan' not in line and 'inf' not in line and 'bar' not in line


def test_summary_counts_when_a_removed_item_iguid_is_malformed(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid='{NOT-A-GUID}'),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'item-count',
        'limit': 'item-count',
        'left': 3,
        'right': 2,
        'text': 'Guitar item count 3 to 2; which item was removed is not named',
    }]
    assert 'extra' not in json.dumps(result['summary'])


def test_summary_counts_when_removed_item_iguids_are_duplicated(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'change': 'item-count',
        'limit': 'item-count',
        'left': 3,
        'right': 2,
        'text': 'Guitar item count 3 to 2; which item was removed is not named',
    }]
    assert 'extra' not in json.dumps(result['summary'])


_LARGE_OFF_BEAT_CASES = [
    ('100 4 4', '100000000000000.21'),
    ('100 4 4', '100000000000002.001'),
    ('1 4 4', '149332396332567914'),
]


@pytest.mark.parametrize('tempo,position', _LARGE_OFF_BEAT_CASES)
@pytest.mark.parametrize('change', ['added', 'removed'])
def test_summary_one_sided_large_off_beat_position_has_no_bar(
        tmp_path, tempo, position, change):
    full = _guitar_project(_wave_items(
        dict(name='riff', position=position),
    ), tempo=tempo)
    empty = _guitar_project('', tempo=tempo)
    left, right = (empty, full) if change == 'added' else (full, empty)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': change,
        'limit': 'off-grid',
        'text': (f'Guitar, riff {change}: {float(position)} s; '
                 'musical position was not calculated'),
    }]
    assert 'section' not in result['summary'][0]
    assert 'bar' not in result['summary'][0]['text']


@pytest.mark.parametrize('tempo,position', _LARGE_OFF_BEAT_CASES)
def test_summary_equal_count_large_off_beat_position_has_no_bar(
        tmp_path, tempo, position):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0),
    ), tempo=tempo)
    right = _guitar_project(_wave_items(
        dict(name='riff', position=position),
    ), tempo=tempo)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'off-grid',
        'text': (f'Guitar, riff: before 0.0 s; after {float(position)} s; '
                 'musical position was not calculated'),
    }]
    entry = result['summary'][0]
    assert 'section' not in entry and 'left' not in entry and 'right' not in entry
    assert 'bar' not in entry['text']


@pytest.mark.parametrize('tempo,position', _LARGE_OFF_BEAT_CASES)
@pytest.mark.parametrize('change', ['added', 'removed'])
def test_summary_iguid_large_off_beat_position_has_no_bar(
        tmp_path, tempo, position, change):
    full = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=position, iguid=_IGUID_B),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ), tempo=tempo)
    other = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ), tempo=tempo)
    left, right = (other, full) if change == 'added' else (full, other)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'extra',
        'change': change,
        'limit': 'off-grid',
        'text': (f'Guitar, extra {change}: {float(position)} s; '
                 'musical position was not calculated'),
    }]
    entry = result['summary'][0]
    assert 'section' not in entry and 'position' not in entry
    assert 'bar' not in entry['text']


def test_summary_lower_magnitude_off_grid_literal_is_still_off_grid(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0),
    ), tempo='100 4 4')
    right = _guitar_project(_wave_items(
        dict(name='riff', position='100.001'),
    ), tempo='100 4 4')
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'off-grid',
        'text': ('Guitar, riff: before 0.0 s; after 100.001 s; '
                 'musical position was not calculated'),
    }]
    assert 'bar' not in result['summary'][0]['text']


@pytest.mark.parametrize('seconds,bpm', [
    (100000000000000.21, 100),
    (100000000000002.001, 100),
    (149332396332567914, 1),
])
def test_on_bar_rejects_large_finite_off_beat_positions(seconds, bpm):
    assert preview._on_bar(seconds, bpm, 4) is None


def test_on_bar_exact_beat_ceiling():
    assert preview._on_bar(2 ** 52, 60, 4) == {
        'bar': 2 ** 52 // 4 + 1, 'beat': 1}
    assert preview._on_bar(2 ** 52 + 1, 60, 4) is None


@pytest.mark.parametrize('seconds,bpm', [
    (2.4, 100),
    (2, 120),
    (240, 1),
])
def test_on_bar_keeps_ordinary_bars(seconds, bpm):
    assert preview._on_bar(seconds, bpm, 4) == {'bar': 2, 'beat': 1}


def test_on_bar_accepts_a_position_inside_the_tolerance():
    assert preview._on_bar(2.4000001, 100, 4) == {'bar': 2, 'beat': 1}


def test_source_error_grows_with_magnitude():
    assert preview._source_error(2) == 0
    assert preview._source_error(2.0) > 0
    assert preview._source_error(1.0e14) > preview._source_error(2.4)
    assert (preview._source_beat_error(float('100000000000002.001'), 100)
            > preview._source_beat_error(2.4, 100))
    assert (preview._source_beat_error(float('100000000000002.001'), 100)
            > preview._BEAT_TOLERANCE)


@pytest.mark.parametrize('value', [
    True, '100', None, float('nan'), float('inf'), float('-inf'), 10 ** 400,
])
def test_source_error_rejects_unusable_values(value):
    assert preview._source_error(value) is None
    assert preview._source_beat_error(value, 100) is None
    assert preview._source_beat_error(2.4, value) is None


@pytest.mark.parametrize('marker', ['nan', 'inf', '-inf'])
def test_summary_non_finite_marker_does_not_supply_a_section(tmp_path, marker):
    def project(position):
        return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n'
                f'MARKER 1 {marker} "Bad" 0\n'
                '<TRACK\nNAME "Guitar"\n<ITEM\n'
                f'POSITION {position}\nLENGTH 1\nNAME "riff"\n'
                '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>')

    result = preview.compare_versions(*map(str, _pair(
        tmp_path, project(0), project(2))))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': 'position',
        'limit': 'section',
        'text': ('Guitar, riff: before 0.0 s; after 2.0 s; '
                 'no single section marker covers both positions'),
    }]
    entry = result['summary'][0]
    assert 'section' not in entry and 'left' not in entry and 'right' not in entry
    assert 'Bad' not in entry['text'] and 'bar' not in entry['text']


@pytest.mark.parametrize('marker', ['nan', 'inf', '-inf'])
@pytest.mark.parametrize('change', ['added', 'removed'])
def test_summary_one_sided_non_finite_marker_does_not_supply_a_section(
        tmp_path, marker, change):
    def project(items):
        return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n'
                f'MARKER 1 {marker} "Bad" 0\n'
                '<TRACK\nNAME "Guitar"\n' + items + '>\n>')

    full = project(_wave_items(dict(name='riff', position=2)))
    empty = project('')
    left, right = (empty, full) if change == 'added' else (full, empty)
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'change': change,
        'limit': 'section',
        'text': (f'Guitar, riff {change}: 2.0 s; '
                 'no single section marker covers the position'),
    }]
    entry = result['summary'][0]
    assert 'section' not in entry and 'position' not in entry
    assert 'Bad' not in entry['text'] and 'bar' not in entry['text']


@pytest.mark.parametrize('position', [
    float('nan'), float('inf'), float('-inf'), True, '0', None,
])
def test_section_at_ignores_unusable_marker_positions(position):
    assert preview._section_at([
        dict(id=1, position=position, name='Bad')], 2) is None


def test_section_at_keeps_finite_negative_marker_semantics():
    assert preview._section_at([
        dict(id=1, position=-1.0, name='Pickup')], 0) == 'Pickup'


def test_summary_names_simultaneous_iguid_additions_and_removals(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid=_IGUID_B),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, iguid=_IGUID_A),
        dict(name='solo', position=4, iguid=_IGUID_C),
        dict(name='encore', position=6, iguid=_IGUID_D),
        dict(name='outro', position=8, iguid=_IGUID_E),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [
        {
            'track': 'Guitar',
            'item': 'extra',
            'change': 'removed',
            'section': 'Intro',
            'position': {'bar': 2, 'beat': 1},
            'text': 'Guitar, extra removed, Intro: bar 2 beat 1',
        },
        {
            'track': 'Guitar',
            'item': 'encore',
            'change': 'added',
            'section': 'Intro',
            'position': {'bar': 4, 'beat': 1},
            'text': 'Guitar, encore added, Intro: bar 4 beat 1',
        },
        {
            'track': 'Guitar',
            'item': 'outro',
            'change': 'added',
            'section': 'Intro',
            'position': {'bar': 5, 'beat': 1},
            'text': 'Guitar, outro added, Intro: bar 5 beat 1',
        },
    ]
    assert not any(item.get('change') == 'position' for item in result['summary'])
    assert all('before' not in item['text'] and 'after' not in item['text']
               for item in result['summary'])


def test_summary_names_a_matched_iguid_length_when_the_count_differs(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='solo', position=0, iguid=_IGUID_C),
        dict(name='riff', position=4, length=1, iguid=_IGUID_A),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, length=2, iguid=_IGUID_A),
        dict(name='extra', position=2, iguid=_IGUID_B),
        dict(name='solo', position=4, iguid=_IGUID_C),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    lengths = [item for item in result['differences'] if item['path'].endswith('.length')]
    assert len(lengths) == 1
    assert (lengths[0]['left'], lengths[0]['right']) == (1.0, 2.0)
    assert result['summary'] == [
        {
            'track': 'Guitar',
            'item': 'extra',
            'change': 'added',
            'section': 'Intro',
            'position': {'bar': 2, 'beat': 1},
            'text': 'Guitar, extra added, Intro: bar 2 beat 1',
        },
        {
            'track': 'Guitar',
            'item': 'riff',
            'change': 'length',
            'limit': 'duration',
            'text': 'Guitar, riff length 1.0 s to 2.0 s; this is a duration, not a bar',
        },
    ]
    assert 'bar ' not in result['summary'][1]['text']
    assert 'moved' not in json.dumps(result['summary'])
    assert 'Media/riff.wav' not in json.dumps(result['summary'])
    assert not (tmp_path / 'Media' / 'riff.wav').exists()


@pytest.mark.parametrize('length', [None, 'nan', 'inf', '-inf', -1])
def test_summary_names_an_unreadable_matched_iguid_length_when_the_count_differs(tmp_path, length):
    left = _guitar_project(_wave_items(
        dict(name='solo', position=0, length=1, iguid=_IGUID_C),
        dict(name='riff', position=4, length=1, iguid=_IGUID_A),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, length=length, iguid=_IGUID_A),
        dict(name='extra', position=2, length=1, iguid=_IGUID_B),
        dict(name='solo', position=4, length=1, iguid=_IGUID_C),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    if length is None:
        lengths = [item for item in result['differences'] if item['path'].endswith('.length')]
        assert len(lengths) == 1
        assert lengths[0]['left'] == 1.0
        assert lengths[0]['right'] is None
    assert result['summary'] == [
        {
            'track': 'Guitar',
            'item': 'extra',
            'change': 'added',
            'section': 'Intro',
            'position': {'bar': 2, 'beat': 1},
            'text': 'Guitar, extra added, Intro: bar 2 beat 1',
        },
        {
            'track': 'Guitar',
            'item': 'riff',
            'change': 'length',
            'limit': 'unreadable',
            'text': 'Guitar, riff length could not be read; this is a duration, not a bar',
        },
    ]
    text = result['summary'][1]['text']
    assert not any(character.isdigit() for character in text)
    assert 'bar ' not in text
    assert 'moved' not in json.dumps(result['summary'])
    assert 'Media/riff.wav' not in json.dumps(result['summary'])
    assert not (tmp_path / 'Media' / 'riff.wav').exists()


def test_summary_does_not_state_a_matched_iguid_length_when_sources_differ(tmp_path):
    left = _guitar_project(_wave_items(
        dict(name='solo', position=0, length=1, iguid=_IGUID_C),
        dict(name='riff', position=4, length=1, iguid=_IGUID_A, file='Media/old.wav'),
    ))
    right = _guitar_project(_wave_items(
        dict(name='riff', position=0, length=2, iguid=_IGUID_A, file='Media/new.wav'),
        dict(name='extra', position=2, length=1, iguid=_IGUID_B),
        dict(name='solo', position=4, length=1, iguid=_IGUID_C),
    ))
    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [
        {
            'track': 'Guitar',
            'item': 'extra',
            'change': 'added',
            'section': 'Intro',
            'position': {'bar': 2, 'beat': 1},
            'text': 'Guitar, extra added, Intro: bar 2 beat 1',
        },
        {
            'track': 'Guitar',
            'item': 'riff',
            'change': 'length',
            'limit': 'item-identity',
            'text': 'Guitar, riff length was not compared; item identity is uncertain',
        },
    ]
    text = result['summary'][1]['text']
    assert not any(character.isdigit() for character in text)
    assert 'bar' not in text
    summary = json.dumps(result['summary'])
    assert 'moved' not in summary
    assert 'old.wav' not in summary
    assert 'new.wav' not in summary
    assert not (tmp_path / 'Media' / 'old.wav').exists()


@pytest.mark.parametrize('flags', [1, 9])
def test_summary_does_not_use_a_region_as_a_section(tmp_path, flags):
    def project(position):
        return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\n'
                'MARKER 1 0 "Intro" 0\n'
                f'MARKER 2 0 "Chorus" {flags}\n'
                '<TRACK\nNAME "Guitar"\n<ITEM\n'
                f'POSITION {position}\nLENGTH 1\nNAME "riff"\n'
                '<SOURCE WAVE\nFILE "Media/riff.wav"\n>\n>\n>\n>')

    result = preview.compare_versions(*map(str, _pair(
        tmp_path, project(0), project(2))))
    assert result['summary'] == [{
        'track': 'Guitar',
        'item': 'riff',
        'section': 'Intro',
        'change': 'position',
        'left': {'bar': 1, 'beat': 1},
        'right': {'bar': 2, 'beat': 1},
        'text': 'Guitar, riff, Intro: before bar 1 beat 1; after bar 2 beat 1',
    }]
    assert 'Chorus' not in json.dumps(result['summary'])
    assert not (tmp_path / 'Media' / 'riff.wav').exists()


def test_summary_names_an_added_region_in_seconds_without_a_bar(tmp_path):
    left = '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n>'
    right = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
             'MARKER 2 0 "Chorus" 1\n>')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'region': 'Chorus',
        'change': 'added',
        'limit': 'region',
        'text': 'Chorus region added: 0.0 s; this is not a bar',
    }]
    summary = json.dumps(result['summary'])
    assert 'bar ' not in summary
    assert 'moved' not in summary
    assert 'Intro' not in summary
    assert result['identical'] is False
    assert any('Chorus' in json.dumps(entry) for entry in result['differences'])


@pytest.mark.parametrize('position', ['nan', 'inf', '-inf'])
def test_summary_names_an_added_region_with_an_unreadable_start(tmp_path, position):
    left = '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n>'
    right = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
             f'MARKER 2 {position} "Chorus" 1\n>')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    summary = json.dumps(result['summary'])
    assert not any(character.isdigit() for character in summary)
    assert 'nan' not in summary.lower()
    assert 'inf' not in summary.lower()
    assert 'bar ' not in summary
    assert 'Intro' not in summary
    assert result['summary'] == [{
        'region': 'Chorus',
        'change': 'added',
        'limit': 'unreadable',
        'text': 'Chorus region added: position could not be read; this is not a bar',
    }]
    assert result['identical'] is False
    assert any('Chorus' in json.dumps(entry) for entry in result['differences'])


@pytest.mark.parametrize('position', ['0', 'nan', 'inf', '-inf'])
def test_summary_names_a_removed_region_without_a_bar(tmp_path, position):
    left = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
            f'MARKER 2 {position} "Chorus" 1\n>')
    right = '<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n>'

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    summary = json.dumps(result['summary'])
    if position == '0':
        limit, text = 'region', 'Chorus region removed: 0.0 s; this is not a bar'
    else:
        limit = 'unreadable'
        text = 'Chorus region removed: position could not be read; this is not a bar'
        assert not any(character.isdigit() for character in summary)
        assert 'nan' not in summary.lower()
        assert 'inf' not in summary.lower()
    assert 'bar ' not in summary
    assert 'Intro' not in summary
    assert result['summary'] == [{
        'region': 'Chorus',
        'change': 'removed',
        'limit': limit,
        'text': text,
    }]
    assert result['identical'] is False
    assert any('Chorus' in json.dumps(entry) for entry in result['differences'])


def _assert_shared_region_id_is_silent(result, position):
    assert result['summary'] == []
    summary = json.dumps(result['summary'])
    if position != '0':
        assert not any(character.isdigit() for character in summary)
        assert 'nan' not in summary.lower()
        assert 'inf' not in summary.lower()
    for word in ('added', 'removed', 'renamed', 'bar ', 'end'):
        assert word not in summary
    assert result['identical'] is False
    assert any('Chorus' in json.dumps(entry) for entry in result['differences'])


@pytest.mark.parametrize('flags', [1, 9])
@pytest.mark.parametrize('position', ['0', 'nan', 'inf', '-inf'])
def test_summary_does_not_treat_an_empty_region_name_as_added_or_renamed(
        tmp_path, position, flags):
    left = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
            f'MARKER 2 0 "" {flags}\n>')
    right = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
             f'MARKER 2 {position} "Chorus" {flags}\n>')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    _assert_shared_region_id_is_silent(result, position)


@pytest.mark.parametrize('flags', [1, 9])
@pytest.mark.parametrize('position', ['0', 'nan', 'inf', '-inf'])
def test_summary_does_not_treat_a_cleared_region_name_as_removed_or_renamed(
        tmp_path, position, flags):
    left = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
            f'MARKER 2 {position} "Chorus" {flags}\n>')
    right = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
             f'MARKER 2 0 "" {flags}\n>')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    _assert_shared_region_id_is_silent(result, position)


def test_summary_still_names_an_added_region_when_the_id_is_new(tmp_path):
    left = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
            'MARKER 2 0 "" 1\n>')
    right = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
             'MARKER 2 0 "" 1\nMARKER 3 0 "Chorus" 1\n>')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'region': 'Chorus',
        'change': 'added',
        'limit': 'region',
        'text': 'Chorus region added: 0.0 s; this is not a bar',
    }]
    assert 'bar ' not in json.dumps(result['summary'])
    assert result['identical'] is False
    assert any('Chorus' in json.dumps(entry) for entry in result['differences'])


@pytest.mark.parametrize('flags', [1, 9])
@pytest.mark.parametrize('position', ['4', 'nan', 'inf', '-inf'])
def test_summary_names_a_renamed_region_without_a_bar_or_an_end(tmp_path, position, flags):
    left = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
            f'MARKER 2 0 "Verse" {flags}\n>')
    right = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
             f'MARKER 2 {position} "Chorus" {flags}\n>')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'region': 'Chorus',
        'from': 'Verse',
        'change': 'renamed',
        'limit': 'region',
        'text': 'Verse region renamed to Chorus; this is not a bar',
    }]
    summary = json.dumps(result['summary'])
    assert not any(character.isdigit() for character in summary)
    for word in ('nan', 'inf', 'bar ', 'end', 'moved'):
        assert word not in summary.lower()
    differences = json.dumps(result['differences'])
    assert 'Verse' in differences
    assert 'Chorus' in differences
    assert result['identical'] is False


def test_summary_does_not_rename_a_region_whose_name_is_unchanged(tmp_path):
    def body(position):
        return ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
                f'MARKER 2 {position} "Chorus" 1\n>')

    result = preview.compare_versions(*map(str, _pair(tmp_path, body(0), body(4))))
    assert result['summary'] == []
    summary = json.dumps(result['summary'])
    for word in ('renamed', 'moved', 'bar', 'end'):
        assert word not in summary
    assert any(
        'position' in json.dumps(entry) and entry['left'] != entry['right']
        for entry in result['differences'])
    assert result['identical'] is False


@pytest.mark.parametrize('two_names', ['left', 'right'])
def test_summary_does_not_rename_a_region_id_with_two_names(tmp_path, two_names):
    single = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
              'MARKER 2 0 "Chorus" 1\n>')
    double = ('<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n'
              'MARKER 2 0 "Verse" 1\nMARKER 2 0 "Bridge" 1\n>')
    left, right = (double, single) if two_names == 'left' else (single, double)

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == []
    summary = json.dumps(result['summary'])
    for word in ('renamed', 'added', 'removed'):
        assert word not in summary


_REGION_GUID = '{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}'
_REGION_TAIL = f'9 0 1 B {_REGION_GUID} 0'


def _region_project(*markers):
    lines = ''.join(f'MARKER {marker}\n' for marker in markers)
    return f'<REAPER_PROJECT 0.1\nTEMPO 120 4 4\nMARKER 1 0 "Intro" 0\n{lines}>'


@pytest.mark.parametrize('tail, end_flags', [(_REGION_TAIL, 9), ('1 0', 1)])
def test_summary_names_a_region_end_in_seconds_without_a_bar(tmp_path, tail, end_flags):
    def body(end):
        return _region_project(f'2 0 "Chorus" {tail}', f'2 {end} "" {end_flags}')

    result = preview.compare_versions(*map(str, _pair(tmp_path, body(4), body(8))))
    assert result['summary'] == [{
        'region': 'Chorus',
        'change': 'end',
        'limit': 'region',
        'text': 'Chorus region end: before 4.0 s; after 8.0 s; this is not a bar',
    }]
    summary = json.dumps(result['summary'])
    for word in ('bar ', 'moved', _REGION_GUID):
        assert word not in summary
    differences = json.dumps(result['differences'])
    assert '4.0' in differences
    assert '8.0' in differences
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    assert not (tmp_path / 'Media').exists()


@pytest.mark.parametrize('token', ['nan', 'inf', '-inf'])
@pytest.mark.parametrize('side', ['left', 'right'])
def test_summary_names_an_unreadable_region_end_without_a_number(tmp_path, side, token):
    def body(end):
        return _region_project(f'2 0 "Chorus" {_REGION_TAIL}', f'2 {end} "" 9')

    before, after = (token, 8) if side == 'left' else (4, token)
    result = preview.compare_versions(*map(str, _pair(tmp_path, body(before), body(after))))
    assert result['summary'] == [{
        'region': 'Chorus',
        'change': 'end',
        'limit': 'unreadable',
        'text': 'Chorus region end: position could not be read; this is not a bar',
    }]
    summary = json.dumps(result['summary'])
    assert not any(character.isdigit() for character in summary)
    for word in ('nan', 'inf', 'bar ', 'moved'):
        assert word not in summary.lower()
    assert _REGION_GUID not in summary
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    assert not (tmp_path / 'Media').exists()


def _assert_only_a_rename(result):
    assert result['summary'] == [{
        'region': 'Chorus',
        'from': 'Verse',
        'change': 'renamed',
        'limit': 'region',
        'text': 'Verse region renamed to Chorus; this is not a bar',
    }]
    summary = json.dumps(result['summary'])
    assert not any(character.isdigit() for character in summary)
    for word in ('end', 'bar ', 'moved', _REGION_GUID):
        assert word not in summary
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False


def test_summary_does_not_state_a_region_end_for_a_short_empty_line(tmp_path):
    left = _region_project('2 0 "Verse" 1', '2 4 "" 1')
    right = _region_project('2 0 "Chorus" 1', '2 8 "" 1')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    _assert_only_a_rename(result)
    assert not (tmp_path / 'Media').exists()


def test_summary_does_not_state_a_region_end_for_a_short_named_line(tmp_path):
    left = _region_project('2 0 "Chorus" 1', '2 4 "" 1')
    right = _region_project('2 0 "Chorus" 1', '2 8 "" 1')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == []
    summary = json.dumps(result['summary'])
    assert not any(character.isdigit() for character in summary)
    for word in ('end', 'bar', 'moved', 'nan'):
        assert word not in summary
    assert result['differences'] == [
        {'path': 'markers[2].position', 'left': 4.0, 'right': 8.0}]
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    assert not (tmp_path / 'Media').exists()


def test_summary_does_not_state_a_region_end_when_the_name_changed(tmp_path):
    left = _region_project(f'2 0 "Verse" {_REGION_TAIL}', '2 4 "" 9')
    right = _region_project(f'2 0 "Chorus" {_REGION_TAIL}', '2 8 "" 9')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    _assert_only_a_rename(result)
    assert not (tmp_path / 'Media').exists()


def test_summary_does_not_treat_a_tailed_empty_name_as_an_end(tmp_path):
    left = _region_project(f'2 0 "Chorus" {_REGION_TAIL}')
    right = _region_project(f'2 0 "" {_REGION_TAIL}')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == []
    summary = json.dumps(result['summary'])
    for word in ('end', 'added', 'removed', 'renamed', _REGION_GUID):
        assert word not in summary
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    assert not (tmp_path / 'Media').exists()


def test_summary_does_not_state_an_unchanged_region_end(tmp_path):
    def body(start):
        return _region_project(f'2 {start} "Chorus" {_REGION_TAIL}', '2 4 "" 9')

    result = preview.compare_versions(*map(str, _pair(tmp_path, body(0), body(2))))
    assert result['summary'] == []
    assert result['differences'] == [
        {'path': 'markers[1].position', 'left': 0.0, 'right': 2.0}]
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    assert not (tmp_path / 'Media').exists()


def test_summary_does_not_state_a_region_end_when_only_one_side_has_the_pair(tmp_path):
    left = _region_project(f'2 0 "Chorus" {_REGION_TAIL}', '2 4 "" 9')
    right = _region_project(f'2 0 "Chorus" {_REGION_TAIL}')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == []
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    assert not (tmp_path / 'Media').exists()


def test_summary_does_not_state_a_region_end_when_only_the_right_side_has_the_pair(
        tmp_path):
    left = _region_project(f'2 0 "Chorus" {_REGION_TAIL}')
    right = _region_project(f'2 0 "Chorus" {_REGION_TAIL}', '2 4 "" 9')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == []
    summary = json.dumps(result['summary'])
    assert not any(character.isdigit() for character in summary)
    for word in ('end', 'bar', 'moved', 'added', 'removed', 'renamed', _REGION_GUID):
        assert word not in summary
    assert result['differences']
    assert '4.0' in json.dumps(result['differences'])
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    assert not (tmp_path / 'Media').exists()


def test_summary_places_a_region_end_before_an_added_region(tmp_path):
    start = f'2 0 "Chorus" {_REGION_TAIL}'
    left = _region_project(start, '2 4 "" 9')
    right = _region_project(start, '2 8 "" 9', '3 0 "Bridge" 1')

    result = preview.compare_versions(*map(str, _pair(tmp_path, left, right)))
    assert result['summary'] == [{
        'region': 'Chorus',
        'change': 'end',
        'limit': 'region',
        'text': 'Chorus region end: before 4.0 s; after 8.0 s; this is not a bar',
    }, {
        'region': 'Bridge',
        'change': 'added',
        'limit': 'region',
        'text': 'Bridge region added: 0.0 s; this is not a bar',
    }]
    summary = json.dumps(result['summary'])
    for word in ('bar ', 'moved', _REGION_GUID):
        assert word not in summary
    assert result['mix'] == {'identical': True, 'tracks': []}
    assert result['identical'] is False
    assert not (tmp_path / 'Media').exists()


@pytest.mark.parametrize('token', ['inf', '-inf'])
def test_summary_does_not_state_an_equal_nonfinite_region_end(tmp_path, token):
    body = _region_project(f'2 0 "Chorus" {_REGION_TAIL}', f'2 {token} "" 9')

    result = preview.compare_versions(*map(str, _pair(tmp_path, body)))
    assert result['summary'] == []
    assert result['identical'] is True


def test_summary_names_two_nan_region_ends_as_unreadable_without_a_number(tmp_path):
    body = _region_project(f'2 0 "Chorus" {_REGION_TAIL}', '2 nan "" 9')

    result = preview.compare_versions(*map(str, _pair(tmp_path, body)))
    assert result['summary'] == [{
        'region': 'Chorus',
        'change': 'end',
        'limit': 'unreadable',
        'text': 'Chorus region end: position could not be read; this is not a bar',
    }]
    summary = json.dumps(result['summary'])
    assert not any(character.isdigit() for character in summary)
    for word in ('nan', 'inf'):
        assert word not in summary.lower()
    assert result['identical'] is False
    assert result['mix'] == {'identical': True, 'tracks': []}
