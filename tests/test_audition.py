import asyncio
import json
from pathlib import Path

import pytest
from reascript_mcp.server import mcp

np = pytest.importorskip('numpy')
sf = pytest.importorskip('soundfile')
pytest.importorskip('pyloudnorm')


def test_ab(tmp_path):
    tone = np.sin(np.arange(48000)*2*np.pi*440/48000)
    inputs = [tmp_path / f'{i}.wav' for i in range(3)]
    for path, gain in zip(inputs, [.2, .1, .4]):
        sf.write(path, tone*gain, 48000, subtype='FLOAT')
    original = [p.read_bytes() for p in inputs]
    args = dict(zip(('lead', 'a', 'b'), map(str, inputs)), output_dir=str(tmp_path/'out'),
                a_start=.25, b_start=.5, seconds=.5)
    def run():
        res = asyncio.run(mcp.call_tool('audition_ab', args))
        return json.loads(res[0].text)
    result = run()
    left, right = [sf.read(p)[0] for p in result['files']]
    assert len(left) == len(right) == 72000
    np.testing.assert_array_equal(left[:48000], right[:48000])
    np.testing.assert_allclose(left[48000:], right[48000:], atol=1e-6)
    assert result['start_frames'] == [12000, 24000]
    assert result['gain_db'][1] == pytest.approx(-12.04, abs=.02)
    with pytest.raises(Exception, match='exists'):
        run()
    assert original == [p.read_bytes() for p in inputs]
    assert all(Path(p).is_file() for p in result['files'])


def test_invalid_audio(tmp_path):
    from reascript_mcp.audition import audition_ab
    path = tmp_path/'silent.wav'
    sf.write(path, np.zeros(48000), 48000)
    out = tmp_path/'out'
    for seconds in (.2, 1, 2):
        with pytest.raises(ValueError):
            audition_ab(path, path, path, str(out), seconds)
        assert not out.exists()

@pytest.mark.parametrize('n,d,bpm', [(7, 4, 120), (3, 4, 101), (6, 8, 133)])
def test_guide(tmp_path, n, d, bpm):
    rate = 44100
    inputs = [tmp_path/'back.wav', tmp_path/'scratch.wav']
    for path, values in zip(inputs, ([.8, .2], [.5, -.1])):
        sf.write(path, np.tile(values, (rate, 1)), rate, subtype='FLOAT')
    original = [path.read_bytes() for path in inputs]
    args = dict(backing=str(inputs[0]), scratch=str(inputs[1]), output_dir=str(tmp_path/'pair'),
                bpm=bpm, numerator=n, denominator=d, bars=2)
    result = json.loads(asyncio.run(mcp.call_tool('guide_pair', args))[0].text)
    preview, backing = [sf.read(p)[0] for p in result['files']]
    frames = round(rate*60/bpm*4/d*n*2)
    assert result['music_start_frame'] == frames == len(preview)-rate
    np.testing.assert_array_equal(preview[:frames], backing[:frames])
    active = np.flatnonzero(np.abs(preview[:frames, 0]) > 1e-6)
    starts = active[np.r_[True, np.diff(active) > 100]]
    assert starts.tolist() == [round(i*(60/bpm*4/d)*rate)+1 for i in range(2*n)]
    gain = result['common_gain']
    assert 0 < gain < 1
    np.testing.assert_allclose(backing[frames:]/gain, np.tile([.8, .2], (rate, 1)), atol=1e-6)
    np.testing.assert_allclose(preview[frames:]/gain, np.tile([1.3, .1], (rate, 1)), atol=1e-6)
    assert original == [path.read_bytes() for path in inputs]


def test_guide_refuses_misalignment(tmp_path):
    from reascript_mcp.audition import guide_pair
    a, b, out = tmp_path/'a.wav', tmp_path/'b.wav', tmp_path/'out'
    sf.write(a, np.ones(48000), 48000)
    sf.write(b, np.ones(47999), 48000)
    for bpm, n, d in [(120, 4, 4), (0, 4, 4), (120, 7, 3)]:
        with pytest.raises(ValueError):
            guide_pair(a, b, str(out), bpm, n, d)
    assert not out.exists()


@pytest.fixture
def set_args(tmp_path):
    rate = 16000
    paths = [str(tmp_path/f'{i}.wav') for i in range(4)]
    for i, (path, gain) in enumerate(zip(paths, (1.5, .4, .1, .2))):
        tone = gain * np.sin(np.arange(rate)*2*np.pi*(100 + i*700)/rate)
        sf.write(path, np.column_stack((tone, -tone)), rate, subtype='FLOAT')
    return dict(lead=paths[0], variants=paths[1:], output_dir=str(tmp_path/'set'), seconds=.5)


def test_audition_set(set_args):
    import pyloudnorm as pyln
    from reascript_mcp.audition import audition_set
    result = audition_set(**set_args, starts=[0, .125, .25], gap=.10002)
    rate = result['rate']
    assert result['lead_frames'] == rate == 16000
    assert result['start_frames'] == [0, 2000, 4000]
    assert result['cue_seconds'] == [0, 1.6, 3.2]
    assert result['variant_seconds'] == [1, 2.6, 4.2]
    reel, sr = sf.read(result['reel'])
    assert sr == rate and reel.shape == (75200, 2)
    assert np.max(np.abs(reel)) == pytest.approx(.95)
    assert result['common_gain'] == pytest.approx(.95/1.5)
    lead = sf.read(set_args['lead'])[0] * result['common_gain']
    meter = pyln.Meter(rate)
    assert len(result['files']) == 3
    for i, path in enumerate(result['files']):
        clip = sf.read(path)[0]
        start = i*25600
        np.testing.assert_array_equal(clip, reel[start:start+24000])
        assert not reel[start+24000:start+25600].any()
        np.testing.assert_allclose(clip[:rate], lead, atol=1e-7)
        source = sf.read(set_args['variants'][i], start=i*2000, frames=8000)[0]
        assert result['source_lufs'][i] == pytest.approx(meter.integrated_loudness(source))
        db = min(result['source_lufs']) - result['source_lufs'][i]
        assert result['gain_db'][i] == pytest.approx(db)
        np.testing.assert_allclose(clip[rate:], source*10**(db/20)*result['common_gain'], atol=1e-7)
    with pytest.raises(FileExistsError):
        audition_set(**set_args)


@pytest.mark.parametrize('changes', [dict(count=1), dict(count=7), dict(starts=[]),
    dict(starts=[0, 0, -.01]), dict(starts=[0, 0, .51]), dict(seconds=.39),
    dict(gap=-.01), dict(gap=float('inf')), dict(gap=121)])
def test_set_invalid_ranges(set_args, changes):
    from reascript_mcp.audition import audition_set
    if 'count' in changes:
        set_args['variants'] = set_args['variants'][:1] * changes['count']
    else:
        set_args.update(changes)
    with pytest.raises(ValueError):
        audition_set(**set_args)
    assert not Path(set_args['output_dir']).exists()


@pytest.mark.parametrize('rate,channels,value', [(16000, 2, 0), (16000, 2, np.nan),
                                                (16000, 1, .1), (44100, 2, .1)])
def test_set_invalid_last_source(set_args, rate, channels, value):
    from reascript_mcp.audition import audition_set
    sf.write(set_args['variants'][-1], np.full((rate, channels), float(value)), rate, subtype='FLOAT')
    with pytest.raises(ValueError):
        audition_set(**set_args)
    assert not Path(set_args['output_dir']).exists()


@pytest.mark.parametrize('count,gap', [(2, 1), (6, 0)])
def test_set_boundaries(tmp_path, count, gap):
    from reascript_mcp.audition import audition_set
    path = str(tmp_path/'tone.wav')
    sf.write(path, .2*np.sin(np.arange(80000)*.1), 16000, subtype='FLOAT')
    result = audition_set(path, [path]*count, str(tmp_path/'out'), 5, **({} if gap else {'gap': 0}))
    assert len(result['files']) == count
    assert result['start_frames'] == [0]*count
    assert result['common_gain'] == 1
    assert result['cue_seconds'] == [i*(10+gap) for i in range(count)]
    assert sf.info(result['reel']).frames == (count*10 + (count-1)*gap)*16000
