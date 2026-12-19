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
