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


def audition_set(lead: str, variants: list[str], output_dir: str, seconds: float,
                 starts: list[float] | None = None, gap: float = 1):
    """Write matched A–F WAVs and a reel. Reel cues mark lead and variant starts in seconds."""
    from contextlib import contextmanager
    from tempfile import TemporaryFile

    import numpy as np
    import pyloudnorm as pyln
    import soundfile as sf

    count = len(variants)
    if not 2 <= count <= 6:
        raise ValueError('Expected 2–6 variants')
    if not (.4 <= seconds <= 120 and 0 <= gap <= 120):
        raise ValueError('Expected 0.4–120 seconds and a gap of 0–120s')
    if starts is None:
        starts = [0.] * count
    if len(starts) != count or not all(0 <= x <= 120 for x in starts):
        raise ValueError('Expected one offset of 0–120s per variant')
    rate, (intro,) = _sources(lead)
    lead_frames, channels = intro.shape
    frames = round(seconds * rate)
    offsets = [round(x * rate) for x in starts]
    gap_frames = round(gap * rate)
    stride = lead_frames + frames + gap_frames
    root = Path(output_dir)

    @contextmanager
    def wav(path, length):
        with path.open('xb') as stream, sf.SoundFile(
            stream, 'w', rate, channels, subtype='FLOAT', format='WAV'
        ) as dest:
            yield dest
        info = sf.info(path)
        if (info.frames, info.channels, info.samplerate) != (length, channels, rate):
            raise IOError(f'Check incomplete export in {root}')

    # Snapshot each measured section on disk so RAM does not grow with the set
    # and the samples cannot change between measurement and export.
    levels, peaks = [], []
    with TemporaryFile() as sections:
        for path, offset in zip(variants, offsets):
            sr, (clip,) = _sources(path)
            if sr != rate or clip.shape[1] != channels:
                raise ValueError('Match sample rates and channel counts')
            part = clip[offset:offset+frames]
            if len(part) != frames:
                raise ValueError('Section exceeds source duration')
            level = float(pyln.Meter(rate).integrated_loudness(part))
            if not math.isfinite(level):
                raise ValueError('Section has no measurable loudness')
            levels.append(level)
            peaks.append(float(np.abs(part).max()))
            sections.write(memoryview(part))
            del clip, part

        gains = [min(levels) - level for level in levels]
        scales = [10**(db/20) for db in gains]
        peak = max(float(np.abs(intro).max()), *(p*s for p, s in zip(peaks, scales)))
        common = min(1., .95 / peak)
        intro *= common
        sections.seek(0)
        files = []
        reel = root / 'comparison.wav'
        root.mkdir(mode=0o700, exist_ok=False)
        block_size = 65536
        silence = np.zeros((min(gap_frames, block_size), channels), dtype=np.float32)
        with wav(reel, count*stride - gap_frames) as comparison:
            for label, scale in zip('ABCDEF', scales):
                path = root / f'{label}.wav'
                if files:
                    for start in range(0, gap_frames, block_size):
                        comparison.write(silence[:gap_frames-start])
                with wav(path, lead_frames + frames) as individual:
                    individual.write(intro)
                    comparison.write(intro)
                    for start in range(0, frames, block_size):
                        n = min(block_size, frames - start)
                        block = np.fromfile(sections, np.float32, n*channels).reshape(n, channels)
                        block *= common * scale
                        individual.write(block)
                        comparison.write(block)
                files.append(str(path))
    return dict(files=files, reel=str(reel), rate=rate, common_gain=common,
                lead_frames=lead_frames, start_frames=offsets, source_lufs=levels, gain_db=gains,
                cue_seconds=[i*stride/rate for i in range(count)],
                variant_seconds=[(i*stride + lead_frames)/rate for i in range(count)])
