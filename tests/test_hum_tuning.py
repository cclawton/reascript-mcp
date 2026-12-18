"""Hums are rarely at A440 and usually carry vibrato; neither should split notes."""
import pytest

SEQ = [57, 59, 60, 64, 62, 60]


def _hum(np, cents, vibrato, dur=.5, gap=.1, sr=44100):
    out = []
    for m in SEQ:
        t = np.arange(int(dur * sr)) / sr
        dev = cents + vibrato * np.sin(2 * np.pi * 5.5 * t)
        phase = 2 * np.pi * np.cumsum(440 * 2 ** ((m - 69 + dev / 100) / 12)) / sr
        tone = sum(np.sin(h * phase) / h ** 1.5 for h in range(1, 8)) * .1
        tone *= np.minimum(1, np.minimum(t / .03, (t[-1] - t) / .03))
        out += [tone, np.zeros(int(gap * sr))]
    return np.concatenate(out), sr


@pytest.mark.parametrize("cents,vibrato", [(0, 0), (0, 40), (30, 40), (45, 0), (45, 30), (-45, 30)])
def test_off_pitch_hum_keeps_notes_and_intervals(tmp_path, cents, vibrato):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("librosa")
    pytest.importorskip("mido")
    from reascript_mcp.audio import transcribe
    audio, sr = _hum(np, cents, vibrato)
    wav = tmp_path / "hum.wav"
    sf.write(wav, audio, sr)
    result = transcribe(str(wav), str(tmp_path / "hum.mid"), 120, 4, 4)
    assert -50 <= result["tuning_offset_cents"] <= 50
    # The signed offset wraps at half a semitone.
    assert abs((result["tuning_offset_cents"] - cents + 50) % 100 - 50) < 12
    got = [n["pitch"] for n in result["notes"]]
    assert len(got) == len(SEQ)
    # Near +/-50 cents the absolute semitone is ambiguous; the melody must survive.
    assert [b - a for a, b in zip(got, got[1:])] == [b - a for a, b in zip(SEQ, SEQ[1:])]
    assert abs(got[0] - SEQ[0]) <= 1
