"""Audio analysis and hum-to-MIDI transcription helpers."""
import math
import os

MAX_MIX_SECONDS = 600.0
MAX_HUM_SECONDS = 90.0
MAX_RATE = 384000
BANDS = {"sub": (20, 60), "bass": (60, 250), "low_mid": (250, 500),
         "mid": (500, 2000), "high_mid": (2000, 6000), "high": (6000, 20000)}


def _f(x):
    """Return a JSON-safe float, or None for NaN/inf."""
    x = float(x)
    return x if math.isfinite(x) else None


def _db(x):
    return _f(20 * math.log10(x)) if x > 0 else None


def _load(path, max_seconds):
    """Validate the file header before decoding, then read as float32 (n, ch)."""
    import soundfile as sf
    if not isinstance(path, (str, os.PathLike)) or not os.path.isfile(path):
        raise FileNotFoundError(f"not a file: {path}")
    with sf.SoundFile(path) as info:
        if info.samplerate <= 0 or info.samplerate > MAX_RATE:
            raise ValueError("unsupported sample rate")
        if info.channels not in (1, 2):
            raise ValueError("only mono or stereo input is supported")
        if info.frames * info.channels > 60000000 or info.frames <= 0 or info.frames / info.samplerate > max_seconds:
            raise ValueError(f"audio must be non-empty and <= {max_seconds:.0f}s")
        data = info.read(frames=info.frames, dtype="float32", always_2d=True)
        return data, info.samplerate


def analyze(path):
    import numpy as np
    from scipy.signal import welch
    data, rate = _load(path, MAX_MIX_SECONDS)
    mono = data.T
    peak = float(np.abs(data).max())
    rms = float(np.sqrt(np.mean(np.square(data, dtype=np.float64))))

    lufs = None
    try:
        import pyloudnorm as pyln
        lufs = _f(pyln.Meter(rate).integrated_loudness(data.astype(np.float64)))
    except ValueError:  # too short or silent
        pass

    freqs, psd = welch(mono, fs=rate, nperseg=min(8192, len(data)))
    psd = psd.mean(axis=0)
    energy = {k: float(psd[(freqs >= lo) & (freqs < hi)].sum())
              for k, (lo, hi) in BANDS.items()}
    total = sum(energy.values())
    bands = {k: _f(100 * v / total) if total > 0 else 0.0 for k, v in energy.items()}

    corr = None
    if data.shape[1] == 2 and data[:, 0].std() > 0 and data[:, 1].std() > 0:
        corr = _f(np.corrcoef(data[:, 0], data[:, 1])[0, 1])

    return {"seconds": _f(len(data) / rate), "peak_dbfs": _db(peak),
            "rms_dbfs": _db(rms), "lufs": lufs, "band_energy_pct": bands,
            "stereo_correlation": corr,
            "full_scale_samples": int((np.abs(data) >= 0.99999).sum())}


def _segments(midi, hop_s):
    """Group equal-pitch frames into [pitch, start, end] runs (0 = unvoiced)."""
    notes, i, n = [], 0, len(midi)
    while i < n:
        j = i
        while j < n and midi[j] == midi[i]:
            j += 1
        if midi[i] > 0:
            notes.append([int(midi[i]), i * hop_s, j * hop_s])
        i = j
    return notes


def transcribe(path, output, bpm=120, numerator=7, denominator=4):
    import numpy as np
    import librosa
    import mido
    from scipy.signal import medfilt
    if not (isinstance(bpm, (int, float)) and 20 <= bpm <= 400):
        raise ValueError("bpm must be 20-400")
    if not (isinstance(numerator, int) and 1 <= numerator <= 32):
        raise ValueError("numerator must be 1-32")
    if denominator not in (1, 2, 4, 8, 16, 32):
        raise ValueError("denominator must be a power of two <= 32")
    if not str(output).lower().endswith(".mid"):
        raise ValueError("output must end in .mid")
    if os.path.exists(output):
        raise FileExistsError(output)

    data, rate = _load(path, MAX_HUM_SECONDS)
    if float(np.abs(data).max()) < 1e-4:
        raise ValueError("input is silent")
    sr, hop = 22050, 256
    y = librosa.resample(data.mean(axis=1), orig_sr=rate, target_sr=sr)
    f0, voiced, _ = librosa.pyin(y, fmin=librosa.note_to_hz("C2"),
                                 fmax=librosa.note_to_hz("C6"), sr=sr,
                                 frame_length=2048, hop_length=hop)
    voiced = voiced & np.isfinite(f0)
    if not voiced.any():
        raise ValueError("no pitched content found (silent or unvoiced)")
    midi = np.where(voiced, 69 + 12 * np.log2(np.where(voiced, f0, 440.0) / 440.0), 0)
    # Singer's tuning offset (circular mean of fractional semitones), removed before rounding.
    z = np.exp(2j * np.pi * midi[voiced]).mean()
    # With no clear tuning centre, the angle is unstable. Keep the A440 grid.
    offset = float(np.angle(z) / (2 * np.pi)) if abs(z) > 0.05 else 0.0
    midi = np.where(voiced, midi - offset, 0)
    # One vibrato cycle (~190 ms) of smoothing, within each voiced run only.
    out, i = np.zeros_like(midi), 0
    while i < len(midi):
        j = i
        while j < len(midi) and voiced[j] == voiced[i]:
            j += 1
        if voiced[i]:
            k = min(17, (j - i) if (j - i) % 2 else (j - i) - 1)
            seg = np.pad(midi[i:j], max(k, 1) // 2, mode="edge")
            out[i:j] = np.round([np.median(seg[q:q + max(k, 1)]) for q in range(j - i)])
        i = j
    midi = np.where(medfilt(voiced.astype(float), 5) > 0.5, out, 0)

    hop_s = hop / sr
    notes = [n for n in _segments(midi, hop_s) if n[2] - n[1] >= 0.08]  # drop glitches
    merged = []
    for n in notes:  # rejoin same-pitch notes split by a brief dropout
        if merged and merged[-1][0] == n[0] and n[1] - merged[-1][2] < 0.06:
            merged[-1][2] = n[2]
        else:
            merged.append(n)
    if not merged:
        raise ValueError("no stable notes found")

    tpb = 480
    def to_ticks(s):
        return int(round(s * bpm / 60 * tpb))
    events = []
    for p, s, e in merged:
        p = max(0, min(127, p))
        on, off = to_ticks(s), max(to_ticks(s) + 1, to_ticks(e))
        events += [(on, 1, mido.Message("note_on", note=p, velocity=80)),
                   (off, 0, mido.Message("note_off", note=p, velocity=0))]
    events.sort(key=lambda t: (t[0], t[1]))

    mid = mido.MidiFile(type=1, ticks_per_beat=tpb)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm), time=0))
    track.append(mido.MetaMessage("time_signature", numerator=numerator,
                                  denominator=denominator, time=0))
    last = 0
    for tick, _, msg in events:
        track.append(msg.copy(time=tick - last))
        last = tick
    with open(output, "xb") as fh:  # exclusive create; never overwrite
        mid.save(file=fh)

    return {"output": str(output), "bpm": bpm, "tuning_offset_cents": offset * 100,
            "time_signature": [numerator, denominator],
            "notes": [{"pitch": int(p), "start": round(float(s), 4),
                       "end": round(float(e), 4)} for p, s, e in merged]}