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
