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
