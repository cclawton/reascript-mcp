"""Offline auditions from independent renders."""
import math
from pathlib import Path

from .audio import _load


def _sources(*paths):
    import numpy as np
    clips = []
    sr = None
    for path in paths:
        data, rate = _load(path, 120)
        if not 16000 <= rate <= 96000 or not np.isfinite(data).all():
            raise ValueError('Expected finite 16–96 kHz audio')
        if clips and (rate != sr or data.shape[1] != clips[0].shape[1]):
            raise ValueError('Match sample rates and channel counts')
        clips.append(data)
        sr = rate
    return sr, clips


def _export(output_dir, rate, pair):
    import numpy as np
    import soundfile as sf
    peak = max(float(np.max(np.abs(data))) for data in pair.values())
    if not math.isfinite(peak) or peak == 0:
        raise ValueError('Invalid output peak')
    gain = min(1., .95 / peak)
    root = Path(output_dir)
    root.mkdir(mode=0o700, exist_ok=False)
    files = []
    for name, data in pair.items():
        path = root / name
        with path.open('xb') as stream:
            sf.write(stream, data * gain, rate, format='WAV', subtype='FLOAT')
        info = sf.info(path)
        if (info.frames, info.channels, info.samplerate) != (*data.shape, rate):
            raise IOError(f'Check incomplete export in {root}')
        files.append(str(path))
    return dict(files=files, rate=rate, common_gain=gain)


def audition_ab(lead: str, a: str, b: str, output_dir: str, seconds: float,
                a_start: float = 0, b_start: float = 0):
    """Write LUFS-matched WAVs with a common lead to a new directory. Offsets in seconds."""
    import numpy as np
    import pyloudnorm as pyln
    if not (.4 <= seconds <= 120 and 0 <= a_start <= 120 and 0 <= b_start <= 120):
        raise ValueError('Expected 0.4–120 seconds and offsets of 0–120s')
    rate, (intro, first, second) = _sources(lead, a, b)
    starts = [round(x * rate) for x in (a_start, b_start)]
    frames = round(seconds * rate)
    sections, levels = [], []
    for clip, start in zip((first, second), starts):
        part = clip[start:start+frames]
        if len(part) != frames:
            raise ValueError('Section exceeds source duration')
        level = float(pyln.Meter(rate).integrated_loudness(part))
        if not math.isfinite(level):
            raise ValueError('Section has no measurable loudness')
        sections.append(part)
        levels.append(level)
    gains = [min(levels) - level for level in levels]
    pair = {name: np.concatenate((intro, part * 10**(db/20)))
            for name, part, db in zip(('A.wav', 'B.wav'), sections, gains)}
    return dict(_export(output_dir, rate, pair), start_frames=starts, lead_frames=len(intro),
                source_lufs=levels, gain_db=gains)

def count_in(rate, bpm, n, d, bars, channels):
    """Return float32 array (frames, channels): click track, accented on beat 1.

    bpm is in quarter notes; a pulse lasts 4/d quarters. Each pulse start is
    rounded from its absolute time, so rounding error never accumulates.
    """
    import numpy as np

    pulse = 60.0 / bpm * 4.0 / d              # seconds per pulse
    pulses = n * bars
    out = np.zeros((round(pulses * pulse * rate), channels), np.float32)
    m = min(int(0.03 * rate), round(pulse * rate))   # 30 ms click
    t = np.arange(m) / rate
    env = np.exp(-t * 150.0)
    for i in range(pulses):
        accent = i % n == 0
        click = (np.sin(2 * np.pi * (1500 if accent else 1000) * t)
                 * env * (0.20 if accent else 0.12)).astype(np.float32)
        s = round(i * pulse * rate)
        e = min(s + m, len(out))
        out[s:e] += click[:e - s, None]
    return out


def guide_pair(backing: str, scratch: str, output_dir: str, bpm: float,
               numerator: int, denominator: int, bars: int = 1, scratch_db: float = 0):
    """Export aligned rehearsal and backing-only WAVs with a count-in. New directory, quarter-note BPM."""
    import numpy as np
    if not (30 <= bpm <= 300 and 1 <= numerator <= 32 and denominator in (1, 2, 4, 8, 16, 32)
            and 1 <= bars <= 4 and -60 <= scratch_db <= 6):
        raise ValueError('Invalid tempo, metre, count length or scratch level')
    if 60 / bpm * 4 / denominator * numerator * bars > 60:
        raise ValueError('Count-in exceeds 60 seconds')
    rate, (bed, guide) = _sources(backing, scratch)
    if bed.shape != guide.shape or Path(backing).samefile(scratch):
        raise ValueError('Supply separate, sample-aligned stems of equal length')
    if not bed.any() or not guide.any():
        raise ValueError('Silent stem')
    prefix = count_in(rate, bpm, numerator, denominator, bars, bed.shape[1])
    rehearsal = bed + guide * 10**(scratch_db/20)
    pair = {'rehearsal.wav': np.concatenate((prefix, rehearsal)),
            'backing.wav': np.concatenate((prefix, bed))}
    return dict(_export(output_dir, rate, pair), music_start_frame=len(prefix),
                music_start_seconds=len(prefix)/rate)
