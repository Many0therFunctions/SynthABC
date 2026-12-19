"""Audio for the editor: decode a recording to the mixer's rate, min/max peaks to draw it, a loudness envelope, and a
pitch-aligned spectrogram (rows = fractions of a semitone) to lay under the piano roll."""

from __future__ import annotations

import math
import os

import numpy as np

from . import config as C


# ---- decoding ----------------------------------------------------------------------------------------------------

def decode(path: str, sr: int = C.SAMPLE_RATE) -> np.ndarray:
    """-> float32 [samples, 2] at `sr`. soundfile first (the reference decoder: wav, flac, ogg/opus, mp3), PyAV for
    containers libsndfile cannot open (m4a, mp4, webm, ...). Mono is doubled, extra channels dropped."""
    import soundfile as sf

    try:
        data, rate = sf.read(path, dtype="float32", always_2d=True)
    except (RuntimeError, TypeError):  # soundfile.LibsndfileError is a RuntimeError: format not supported
        return _decode_av(path, sr)
    data = data[:, :2] if data.shape[1] >= 2 else np.repeat(data, 2, axis=1)
    if rate != sr:
        from scipy.signal import resample_poly

        g = math.gcd(int(rate), sr)
        data = resample_poly(data, sr // g, int(rate) // g, axis=0).astype(np.float32)
    return np.ascontiguousarray(data, dtype=np.float32)


def _decode_av(path: str, sr: int) -> np.ndarray:
    import av

    chunks = []
    with av.open(path) as container:
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="flt", layout="stereo", rate=sr)
        for frame in container.decode(stream):
            chunks += [out.to_ndarray().reshape(-1, 2) for out in resampler.resample(frame)]
        chunks += [out.to_ndarray().reshape(-1, 2) for out in resampler.resample(None)]
    if not chunks:
        raise ValueError(f"No audio decoded from {path}")
    return np.ascontiguousarray(np.concatenate(chunks), dtype=np.float32)


# ---- drawing -----------------------------------------------------------------------------------------------------

class Peaks:
    """Min/max of the mono mix per block, pooled 4x per level, so any zoom draws from a few thousand values."""

    BLOCK = 64

    def __init__(self, samples: np.ndarray):
        mono = samples.mean(axis=1) if samples.ndim == 2 else samples
        n = -(-len(mono) // self.BLOCK) * self.BLOCK
        blocks = np.pad(mono, (0, n - len(mono))).reshape(-1, self.BLOCK)
        lo, hi = blocks.min(axis=1), blocks.max(axis=1)
        self.length, self.levels = len(mono), [(lo, hi)]
        self.norm = max(1e-4, float(np.percentile(np.maximum(-lo, hi), 99.5))) if len(lo) else 1.0   # "loud" for drawing
        while len(lo) > 4:
            m = -(-len(lo) // 4) * 4
            lo = np.pad(lo, (0, m - len(lo))).reshape(-1, 4).min(axis=1)
            hi = np.pad(hi, (0, m - len(hi))).reshape(-1, 4).max(axis=1)
            self.levels.append((lo, hi))

    def columns(self, edges: np.ndarray):
        """(mins, maxs) for len(edges) - 1 pixel columns, column i covering samples [edges[i], edges[i+1]) (increasing;
        unevenly spaced under a tempo map)."""
        count = len(edges) - 1
        step = max(1.0, float(edges[-1] - edges[0]) / max(1, count))
        level = max(0, min(len(self.levels) - 1, int(math.log(max(step / self.BLOCK, 1.0), 4))))
        lo, hi = self.levels[level]
        size = self.BLOCK * 4 ** level
        first = np.floor(edges[:-1] / size).astype(np.int64)
        inside = (first >= 0) & (first < len(lo))
        idx = np.clip(first, 0, len(lo) - 1)
        if step > size:  # several blocks per column: reduceat runs each column up to the next column's first block
            mins, maxs = np.minimum.reduceat(lo, idx), np.maximum.reduceat(hi, idx)
            last = min(len(lo), int(edges[-1] // size))
            if idx[-1] < last:  # ... and the last column to the end of the song, so cap it at its own width
                mins[-1], maxs[-1] = lo[idx[-1]:last].min(), hi[idx[-1]:last].max()
        else:
            mins, maxs = lo[idx], hi[idx]
        return np.where(inside, mins, 0).astype(np.float32), np.where(inside, maxs, 0).astype(np.float32)


def envelope(samples: np.ndarray, sr: int, hop_s: float = 0.01) -> np.ndarray:
    """RMS loudness per hop of the mono mix, scaled so the loud parts of the song sit near 1."""
    mono = samples.mean(axis=1) if samples.ndim == 2 else samples
    hop = max(1, int(sr * hop_s))
    n = len(mono) // hop
    rms = np.sqrt(np.mean(mono[:n * hop].reshape(n, hop) ** 2, axis=1))
    ref = float(np.percentile(rms, 99)) if n else 1.0
    return np.clip(rms / (ref or 1.0), 0, 1.5).astype(np.float32)


# ---- pitch spectrogram ---------------------------------------------------------------------------------------------

def _filterbank(sr, n_fft, midi):
    """Triangular weights in log frequency: one row per target pitch (MIDI, fractional), one column per FFT bin. Each
    triangle is at least two FFT bins wide, so low rows never fall between bins."""
    freqs = np.arange(n_fft // 2 + 1) * sr / n_fft
    bin_semitones = 12 * np.log2(np.maximum(freqs, 1e-3) / 440.0) + 69
    spacing = midi[1] - midi[0] if len(midi) > 1 else 1.0
    centers = 440.0 * 2 ** ((midi - 69) / 12)
    width = np.maximum(spacing, 12 * np.log2(1 + 1.5 * sr / n_fft / centers))     # in semitones
    w = np.maximum(0.0, 1 - np.abs(bin_semitones[None, :] - midi[:, None]) / width[:, None])
    w[:, 0] = 0
    return (w / np.maximum(w.sum(axis=1, keepdims=True), 1e-9)).astype(np.float32)


SPECTRO_RANGE_DB = 40.0     # the image holds each frame's top 40 dB: 255 = the frame's loudest pitch, 0 = 40 dB under it


def pitch_spectrogram(samples: np.ndarray, sr: int, lo: int = C.SPECTRO_LOW, hi: int = C.SPECTRO_HIGH,
                      per_semitone: int = C.SPECTRO_BINS_PER_SEMITONE, hop_s: float = C.SPECTRO_HOP_SECONDS,
                      q: float = 20.0, gate_db: float = 45.0):
    """A constant-Q-style spectrogram whose rows line up with piano-roll rows: row r = MIDI lo + r / per_semitone.
    Each octave is read from its own STFT, `q` periods of its lowest note long (short windows for high notes, long
    ones for low notes). Percussive energy is suppressed (median along time vs along pitch, a soft mask), and each
    frame is shown relative to its own loudest pitch, so sung and played notes read as horizontal streaks in quiet
    and loud passages alike; frames `gate_db` under the song's loud frames stay dark. Runs on the GPU when torch sees
    one (the A6000 via config.CUDA_DEVICES), else in numpy on a 12 kHz copy.
    -> {"image": uint8 [rows, frames] (see SPECTRO_RANGE_DB), "hop": seconds, "onsets": float32 [frames] spectral
    flux for alignment, "device": name}."""
    mono = (samples.mean(axis=1) if samples.ndim == 2 else samples).astype(np.float32)
    backend = _Backend()
    if backend.name == "numpy":                                  # cheaper input for the CPU: C8 still sits under 6 kHz
        from scipy.signal import resample_poly

        rate = 12000
        g = math.gcd(sr, rate)
        mono, sr = resample_poly(mono, rate // g, sr // g).astype(np.float32), rate
    hop = max(1, int(round(sr * hop_s)))
    frames = len(mono) // hop + 1
    midi = lo + np.arange((hi - lo) * per_semitone + 1) / per_semitone
    out = np.zeros((len(midi), frames), np.float32)
    signal = backend.asarray(mono)
    octaves = range(int(lo // 12) * 12, hi + 1, 12)
    for start in octaves:
        rows = np.flatnonzero((midi >= start) & (midi < start + 12))
        if not len(rows):
            continue
        f_low = 440.0 * 2 ** ((max(start, lo) - 69) / 12)
        n_fft = int(min(len(mono), max(64, q * sr / f_low))) // 2 * 2
        weights = backend.asarray(_filterbank(sr, n_fft, midi[rows]))
        out[rows] = backend.band(signal, n_fft, hop, frames, weights)
    ref = max(float(np.percentile(out, 99.5)), 1e-10)
    onsets = onset_strength(np.log1p(100.0 * out / ref))
    sustained = backend.median(out, 17, axis=1)               # ~170 ms along time: held pitches
    hits = backend.median(out, 15, axis=0)                    # 5 semitones along pitch: drums, consonants
    harmonic = out * sustained ** 2 / (sustained ** 2 + hits ** 2 + 1e-20)
    db = 20 * np.log10(np.maximum(harmonic, 1e-10))
    frame_top = db.max(axis=0)
    loud = np.percentile(frame_top, 95)
    level = np.clip((db - frame_top + SPECTRO_RANGE_DB) / SPECTRO_RANGE_DB, 0, 1)
    level *= np.clip((frame_top - loud + gate_db) / 10.0, 0, 1)[None, :]
    return {"image": (level * 255).astype(np.uint8), "hop": hop / sr, "onsets": onsets, "device": backend.name}


class _Backend:
    """The one array library the spectrogram runs in: torch on CUDA when available, numpy otherwise."""

    def __init__(self):
        try:
            C.apply_cuda_visible_devices()
            import torch

            if C.device() != "cpu" and torch.cuda.is_available():
                self.device = torch.device(C.device())
                self.torch, self.name = torch, f"{C.device()} ({torch.cuda.get_device_name(self.device)})"
                return
        except ImportError:
            pass
        self.torch, self.name = None, "numpy"

    def asarray(self, x):
        return self.torch.as_tensor(x, device=self.device) if self.torch else x

    def band(self, signal, n_fft, hop, frames, weights, chunk=1024):
        """|STFT| (Hann, centred frames) of `signal`, folded onto `weights`' rows -> numpy [rows, frames]. Divided by
        half the window's sum, so a sinusoid reads the same level whatever window length its octave uses."""
        half = n_fft // 2
        if self.torch:
            t = self.torch
            padded = t.nn.functional.pad(signal, (half, half + hop))
            window = t.hann_window(n_fft, device=self.device)
            scale = 2.0 / float(window.sum())
            result = []
            for a in range(0, frames, chunk):
                b = min(frames, a + chunk)
                seg = padded[a * hop:(b - 1) * hop + n_fft].unfold(0, n_fft, hop)
                result.append((t.fft.rfft(seg * window).abs() @ weights.T).T.mul(scale).cpu().numpy())
            return np.concatenate(result, axis=1)
        padded = np.pad(signal, (half, half + hop))
        window = np.hanning(n_fft).astype(np.float32)
        scale = 2.0 / float(window.sum())
        result = []
        for a in range(0, frames, chunk):
            b = min(frames, a + chunk)
            seg = np.lib.stride_tricks.sliding_window_view(padded[a * hop:(b - 1) * hop + n_fft], n_fft)[::hop]
            result.append((np.abs(np.fft.rfft(seg * window)).astype(np.float32) @ weights.T).T * scale)
        return np.concatenate(result, axis=1)

    def median(self, x, k, axis):
        """Running median of numpy `x` over `k` samples along `axis` (edges repeated) -> numpy, same shape."""
        if not self.torch:
            from scipy.ndimage import median_filter

            size = [1, 1]
            size[axis] = k
            return median_filter(x, size=tuple(size), mode="nearest")
        t = self.torch
        data = t.as_tensor(x if axis == 1 else x.T.copy(), device=self.device)
        rows = max(1, int(5e7 // (data.shape[1] * k)))           # ~200 MB of windows per step
        padded = t.nn.functional.pad(data[None], (k // 2, k // 2), mode="replicate")[0]
        out = t.cat([padded[i:i + rows].unfold(1, k, 1).median(dim=-1).values for i in range(0, len(data), rows)])
        result = out.cpu().numpy()
        return result if axis == 1 else result.T.copy()


# ---- aligning a sheet to its recording -------------------------------------------------------------------------------

def onset_strength(log_mag: np.ndarray) -> np.ndarray:
    """Spectral flux of a log-magnitude spectrogram [rows, frames]: how much new energy each frame brings, local mean
    removed, 0..1."""
    flux = np.concatenate([[0.0], np.maximum(0.0, np.diff(log_mag, axis=1)).sum(axis=0)])
    flux -= np.convolve(flux, np.ones(31) / 31, mode="same")
    flux = np.maximum(flux, 0.0)
    return flux / (flux.max() or 1.0)


def semitone_image(image: np.ndarray, pool: int = 1) -> np.ndarray:
    """The pitch spectrogram folded to one row per semitone (the loudest of its sub-rows), frames averaged in groups of
    `pool` -> float32 [SPECTRO_HIGH - SPECTRO_LOW + 1, frames // pool], 0..1."""
    per = C.SPECTRO_BINS_PER_SEMITONE
    img = image.astype(np.float32) / 255.0
    padded = np.pad(img, ((1, 1), (0, 0)))
    folded = np.max([padded[i:i + img.shape[0]:per] for i in range(3)], axis=0)[: C.SPECTRO_HIGH - C.SPECTRO_LOW + 1]
    if pool > 1:
        cut = folded.shape[1] // pool * pool
        folded = folded[:, :cut].reshape(folded.shape[0], -1, pool).mean(axis=2)
    return folded


HEAD_SECONDS = 0.3          # of each note, the part laid over the spectrogram (attacks are what the salience image shows best)
OCTAVE_BELOW = 0.5          # weight of the row an octave under a note's written row (a Vocal line written +12 sounds there)
ONSET_WINDOW = 0.07         # Hann width of each beat / note-start spike matched against the onset strength


class _Correlator:
    """One recording's side of the alignment, at one frame rate: the semitone image's row spectra and the onset
    strength's, so that each candidate tempo costs one template and one inverse FFT. `lags` are the bar-1 frames tried.
    corr[j] = sum_k image[:, j + k] * template[:, k], the template laid down with bar 1 at frame j."""

    def __init__(self, image, flux, hop, pool, longest_frames, lo_s, hi_s):
        from scipy.fft import next_fast_len, rfft

        self.img, self.hop = semitone_image(image, pool), hop * pool
        self.flux = flux[: len(flux) // pool * pool].reshape(-1, pool).max(axis=1) if pool > 1 else flux
        self.frames = self.img.shape[1]
        self.N = next_fast_len(self.frames + longest_frames + 2)
        self.spectrum, self.flux_spectrum = rfft(self.img, self.N, axis=1), rfft(self.flux, self.N)
        self.inside_spectrum = rfft(np.ones(self.frames), self.N)     # 1 on the recording's frames: how much template lands on it
        self.lags = np.arange(int(lo_s / self.hop), int(hi_s / self.hop) + 1)

    def frames_per_tick(self, tempo, ppq):
        return 60.0 / (tempo * ppq) / self.hop

    def template(self, notes, fpt, origin=0, length=None):
        """The notes as a template over the semitone rows, frame = round(tick * fpt) - origin: each note fills its written
        row (weight 1) and the row an octave below (OCTAVE_BELOW: a Vocal line written +12 sounds there; an Ins line an octave
        down has its 2nd harmonic on the written row) for its first HEAD_SECONDS."""
        if length is None:
            length = int(max(n["start"] + n["duration"] for n in notes) * fpt) - origin + 2
        tmpl = np.zeros((self.img.shape[0], length), np.float32)
        head = max(1, int(round(HEAD_SECONDS / self.hop)))
        for n in notes:
            s = int(round(n["start"] * fpt)) - origin
            e = min(length, s + max(1, min(head, int(round(n["duration"] * fpt)))))
            if e <= 0 or s >= length:
                continue
            for pitch, w in ((n["pitch"], 1.0), (n["pitch"] - 12, OCTAVE_BELOW)):
                if C.SPECTRO_LOW <= pitch <= C.SPECTRO_HIGH:
                    tmpl[pitch - C.SPECTRO_LOW, max(s, 0):e] += w
        return tmpl

    def train(self, ticks, fpt, origin=0, length=None):
        """Beats and note starts as spikes (ONSET_WINDOW Hann each), frame = round(tick * fpt) - origin."""
        idx = np.round(ticks * fpt).astype(np.int64) - origin
        if length is None:
            length = idx.max() + 1
        idx = idx[(idx >= 0) & (idx < length)]
        train = np.zeros(length)
        np.add.at(train, idx, 1.0)
        return np.convolve(train, np.hanning(max(3, int(round(ONSET_WINDOW / self.hop)) | 1)), mode="same")

    def pitch_match(self, notes, tempo, ppq):
        """Mean salience under the notes per lag (0..1), counting only the notes that land on the recording: a sheet longer
        than its recording (a mint cut at its budget: cotb_title plans 313 s, its audio is 86 s) must not favour the tempo
        that squeezes the most notes into the audio. Lags that put less than half the possible note mass on the recording
        score 0."""
        from scipy.fft import irfft, rfft

        tmpl = self.template(notes, self.frames_per_tick(tempo, ppq))
        used = np.flatnonzero(tmpl.any(axis=1))
        if not len(used):                                    # every note outside the spectrogram's range
            return np.zeros(len(self.lags))
        T = rfft(tmpl[used], self.N, axis=1)
        raw = irfft((self.spectrum[used] * np.conj(T)).sum(axis=0), self.N)[self.lags % self.N]
        overlap = irfft(self.inside_spectrum * np.conj(rfft(tmpl[used].sum(axis=0), self.N)), self.N)[self.lags % self.N]
        floor = 0.5 * overlap.max()
        return np.where(overlap >= floor, raw / np.maximum(overlap, 1e-9), 0.0)

    def onset_match(self, ticks, tempo, ppq):
        """Mean onset strength on the sheet's beats and note starts per lag."""
        from scipy.fft import irfft, rfft

        train = self.train(ticks, self.frames_per_tick(tempo, ppq))
        full = irfft(self.flux_spectrum * np.conj(rfft(train, self.N)), self.N)
        return full[self.lags % self.N] / train.sum()

    def best(self, score, tempos):
        """-> (best value, tempo, bar-1 seconds) of `score(tempo)` over the lags, over `tempos`."""
        best = None
        for tempo in tempos:
            values = score(tempo)
            j = int(np.argmax(values))
            if best is None or values[j] > best[0]:
                best = (float(values[j]), float(tempo), self.lags[j] * self.hop)
        return best

    def block_scores(self, notes, beat_ticks, bar_starts, tempo, bar1, ppq, bars_per_block, corridor_s, onset_weight):
        """How well each block of `bars_per_block` bars matches the recording when moved by d frames from where the single
        tempo puts it, for every d within `corridor_s`: -> (scores [blocks, shifts], block centre ticks, shifts in frames).
        A block with fewer than 3 notes, or not wholly inside the recording, scores 0 everywhere (its shift then follows
        its neighbours'). Score = mean salience under the block's notes + onset_weight x mean onset strength on its beats and
        note starts."""
        from scipy.signal import fftconvolve

        fpt = self.frames_per_tick(tempo, ppq)
        reach = int(corridor_s / self.hop)
        shifts = np.arange(-reach, reach + 1)
        starts = [b for b in range(0, len(bar_starts) - 1, bars_per_block)]
        scores, centres = np.zeros((len(starts), len(shifts))), []
        for i, b0 in enumerate(starts):
            b1 = min(b0 + bars_per_block, len(bar_starts) - 1)
            t0, t1 = bar_starts[b0], bar_starts[b1]
            centres.append((t0 + t1) / 2)
            first = int(round(t0 * fpt))                                   # the block's first frame, sheet time
            length = int(round((t1 - t0) * fpt)) + 1
            origin = first + int(round(bar1 / self.hop))                   # ... under the single tempo, recording time
            lo, hi = origin - reach, origin + length + reach               # recording frames the shifted block can touch
            block = [n for n in notes if t0 <= n["start"] < t1]
            if len(block) < 3 or lo < 0 or hi > self.frames:
                continue
            tmpl = self.template(block, fpt, first, length)
            rows = np.flatnonzero(tmpl.any(axis=1))
            if len(rows):
                pitch = sum(fftconvolve(self.img[r, lo:hi], tmpl[r, ::-1], mode="valid") for r in rows) / tmpl.sum()
                scores[i] += pitch
            ticks = np.concatenate([beat_ticks[(beat_ticks >= t0) & (beat_ticks < t1)], [n["start"] for n in block]])
            train = self.train(ticks, fpt, first, length)
            if train.sum() > 0:
                scores[i] += onset_weight * fftconvolve(self.flux[lo:hi], train[::-1], mode="valid") / train.sum()
        return scores, np.array(centres, np.float64), shifts


def _smooth_path(scores, shifts, hop, durations, penalty, threshold, max_stretch):
    """The shift per block that maximises the summed block scores, minus `penalty` per second of shift change between
    neighbouring blocks, minus `threshold` for every scored block that leaves the single tempo at all (so a block moves only
    where its own evidence beats the single tempo by that much: a melody sung a tenth late prefers its shift by ~0.06, a
    real tempo change by 0.3-0.4), with a change between neighbours of more than `max_stretch` of the block's length (a
    local tempo that far from the single one) ruled out. Dynamic programming over blocks x shifts: a tempo map that moves
    only where the recording clearly does, never in a one-block excursion."""
    delta = np.abs(shifts[:, None] - shifts[None, :])
    scores = scores - threshold * (scores.any(axis=1)[:, None] & (shifts != 0)[None, :])
    best, back = scores[0].copy(), []
    for row, length in zip(scores[1:], durations[1:]):
        cost = np.where(delta <= max_stretch * length, penalty * hop * delta, np.inf)
        candidates = best[None, :] - cost                      # [to, from]
        back.append(np.argmax(candidates, axis=1))
        best = row + candidates[np.arange(len(shifts)), back[-1]]
    path = [int(np.argmax(best))]
    for choice in reversed(back):
        path.append(int(choice[path[-1]]))
    return np.array(path[::-1])


def estimate_alignment(image, flux, hop, notes, beat_ticks, bar_starts, score_bpm, bpm, search_tempo=True, ppq=256,
                       earliest=-5.0, latest=60.0, tempo_map=True, bars_per_block=2, corridor_s=1.5, penalty=0.3,
                       threshold=0.15, max_stretch=0.3, onset_weight=0.0):
    """Where bar 1 sits in the recording, at what tempo it runs, and where it leaves that tempo.

    The sheet's piano roll (`notes`: start, duration, pitch, both voices) is laid over the pitch spectrogram (`image`, from
    pitch_spectrogram) at every bar-1 time between `earliest` and `latest` seconds: the right one puts each note on a bright
    row. Pitch is what makes this unambiguous on an instrumental, whose notes fill every eighth of every bar: their ONSETS
    alone match the recording's one beat, or one bar, to either side just as well (sakpolka landed 0.77 s off, Wellerman a
    beat, Trick-and-Treat-Inst a bar; with a sung line the syncopation told them apart). With search_tempo the tempo is
    searched too, within 4 % of the sheet's Q:, 81 steps on a 20 ms image, then 21 steps over 0.1 % at 10 ms. The onset
    strength (`flux`) on the sheet's beats and note starts then moves bar 1 within 60 ms, since note attacks are sharper
    there than in the salience image. The sheet is never touched: only where the recording sits under it, and how fast
    the sheet's clock runs against it.

    A performance does not always hold one tempo (SovMarchPaxBritannia's band slows by 0.8 s over four bars mid-song;
    YuE2 wrote Q:138 for cotb_title, played it at 142 and squeezed its free intro by 1.3 s). With tempo_map, each block
    of `bars_per_block` bars may take its own shift, within `corridor_s` (at most 0.6 bar) of the single tempo, scored
    by the same pitch match (+ onset_weight x onsets); a block moves only where its own evidence beats the single tempo by
    `threshold` (a weak, sustained preference, e.g. a melody sung a tenth behind the beat, scores ~0.06 and is left alone;
    a real tempo change 0.3-0.4), the shift changes between neighbours cost `penalty` per second, and a local tempo more
    than `max_stretch` off is ruled out. Measured against SheetSage2-Refined's own downbeats on the 18 yuetrain
    recordings: 17 unchanged, SovMarchPaxBritannia from 0.78 to 0.05 s p95. What this cannot follow: a change that
    one block alone asks for (cotb_title's intro, 2 bars of evidence). The result's `anchors` are (tick, recording
    seconds) at the centres of the blocks that scored; between them the sheet's time runs linearly, outside them at
    `tempo`. Empty when the single tempo holds everywhere.
    -> {"offset": bar-1 seconds, "tempo": bpm, "match": 0..1, "anchors": [(tick, seconds), ...]} or None."""
    notes = [n for n in notes if n["duration"] > 0]
    if len(notes) < 4 or len(flux) < 10:
        return None
    end = max(n["start"] + n["duration"] for n in notes)
    tempo, lo, hi = (score_bpm if search_tempo else bpm), earliest, latest
    for pool, span in ((2, 0.04), (1, 0.001)):
        if not search_tempo and pool == 2:
            continue
        corr = _Correlator(image, flux, hop, pool, int(end * 60.0 / (tempo * (1 - span) * ppq) / (hop * pool)), lo, hi)
        tempos = np.linspace(tempo * (1 - span), tempo * (1 + span), 81 if pool == 2 else 21) if search_tempo else [tempo]
        match, tempo, bar1 = corr.best(lambda t: corr.pitch_match(notes, t, ppq), tempos)
        lo, hi = bar1 - 0.1, bar1 + 0.1
    if match <= 0:
        return None
    corr.lags = np.arange(int((bar1 - 0.06) / hop), int((bar1 + 0.06) / hop) + 1)
    ticks = np.concatenate([beat_ticks, [n["start"] for n in notes]])
    _, _, bar1 = corr.best(lambda t: corr.onset_match(ticks, t, ppq), [tempo])
    result = {"offset": float(bar1), "tempo": float(round(tempo, 3)), "match": float(match), "anchors": []}
    if not tempo_map:
        return result
    bar_starts = np.asarray(bar_starts, np.float64)
    if len(bar_starts) < 2 * bars_per_block + 1:
        return result
    fpt = corr.frames_per_tick(tempo, ppq)
    corridor = min(corridor_s, 0.6 * float(np.median(np.diff(bar_starts))) * fpt * hop)   # under a bar: a repeat must not pass for a shift
    scores, centres, shifts = corr.block_scores(notes, np.asarray(beat_ticks, np.float64), bar_starts, tempo, bar1, ppq,
                                                bars_per_block, corridor, onset_weight)
    informed = scores.any(axis=1)
    if informed.sum() < 2:
        return result
    durations = np.diff(np.concatenate([centres, [2 * centres[-1] - centres[-2]]])) * fpt
    path = _smooth_path(scores, shifts, hop, durations, penalty, threshold, max_stretch)
    if not shifts[path][informed].any():
        return result                                                  # the single tempo holds everywhere
    seconds = centres * fpt * hop + bar1 + shifts[path] * hop
    keep = informed & np.concatenate([[True], np.diff(seconds) > 0.25 * np.diff(centres) * fpt * hop])   # time must advance
    result["anchors"] = [(float(t), float(s)) for t, s, ok in zip(centres, seconds, keep) if ok]
    return result


# ---- finding the recording behind a sheet ---------------------------------------------------------------------------

def song_stems(sheet_path: str):
    """'TrickAndTreat[x].full.ss2r.abc' -> ['TrickAndTreat[x].full.ss2r', 'TrickAndTreat[x].full', 'TrickAndTreat[x]']."""
    stem = os.path.basename(sheet_path)
    if stem.lower().endswith(".abc.txt"):
        stem = stem[:-8]
    else:
        stem = os.path.splitext(stem)[0]
    stems = [stem]
    while True:
        cut = next((s for s in C.SHEET_SUFFIXES if stems[-1].lower().endswith(s)), None)
        if not cut:
            return stems
        stems.append(stems[-1][:-len(cut)])


def find_audio(sheet_path: str, search_dirs=None):
    """Recordings that share the sheet's song name: beside the sheet, in its parent folder, then in the search folders
    (synthabc.ini [audio] search_dirs, and their direct subfolders). A minted track's score.abc -> its audio.flac /
    audio.wav. Best match first."""
    if search_dirs is None:
        search_dirs = C.audio_search_dirs()
    folder = os.path.dirname(os.path.abspath(sheet_path))
    if os.path.basename(sheet_path) == "score.abc":
        return [p for p in (os.path.join(folder, n) for n in ("audio.flac", "audio.wav")) if os.path.exists(p)]
    stems = [s.lower() for s in song_stems(sheet_path)]
    places = [folder, os.path.dirname(folder)]
    for root in search_dirs:
        if os.path.isdir(root):
            places.append(root)
            places += sorted(e.path for e in os.scandir(root) if e.is_dir() and not e.name.startswith("."))
    found, seen = [], set()
    for rank, stem in enumerate(stems):
        for place in places:
            try:
                entries = list(os.scandir(place))
            except OSError:
                continue
            for e in entries:
                base, ext = os.path.splitext(e.name)
                if ext.lower() in C.AUDIO_EXTS and base.lower() == stem and e.path not in seen:
                    seen.add(e.path)
                    found.append((rank, e.path))
    return [p for _, p in sorted(found, key=lambda item: item[0])]
