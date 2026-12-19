"""Playback: one mixed stream (recordings + a simple synth for each ABC voice + metronome + auditioned notes) pulled
by a QAudioSink, so the notes and the recording run on the same sample clock and cannot drift apart.

The sink lives in its own thread, so a busy UI (a long repaint, a score rewrite) does not starve it. The UI never
touches that thread's data: it builds a new Mix (plain arrays in samples) whenever something changes and swaps it
in; the mixer reads whatever Mix is current at the start of each block. Seeks and auditions are handed over through
single-slot / queue variables. `render` is the same code for offline bounces.
"""

from __future__ import annotations

import collections
import math
import time
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QIODevice, QObject, QThread, QTimer, Signal, Slot
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

from . import config as C


@dataclass
class Synth:
    """One ABC voice as sound: note on/off in timeline samples (sorted, monophonic) and sounding MIDI pitches."""
    starts: np.ndarray
    ends: np.ndarray
    pitches: np.ndarray
    gains: np.ndarray                      # [left, right]
    timbre: str = "lead"                   # "lead" (sustained, for the Vocal line) | "pluck" (decaying, for Ins)


@dataclass
class Recording:
    samples: np.ndarray                    # float32 [n, 2] at the mixer's rate
    offset: int                            # recording sample that plays at timeline sample 0 (bar 1)
    gains: np.ndarray


@dataclass
class Mix:
    synths: list = field(default_factory=list)
    recordings: list = field(default_factory=list)
    clicks: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))
    accents: np.ndarray = field(default_factory=lambda: np.zeros(0, bool))
    loop: tuple | None = None              # (start, end) in timeline samples


TIMBRES = {  # harmonic amplitudes, attack s, decay time constant s (None = sustain), release s
    "lead": ((1.0, 0.45, 0.2, 0.1, 0.04), 0.012, None, 0.07),
    "pluck": ((1.0, 0.6, 0.35, 0.18, 0.09, 0.04), 0.003, 0.55, 0.05),
}
CLICK_SECONDS = 0.02


def pan_gains(gain: float, pan: float) -> np.ndarray:
    """Equal-power pan, pan in [-1, 1]; centre = gain on both sides."""
    angle = (pan + 1) * math.pi / 4
    return np.array([math.cos(angle), math.sin(angle)], np.float32) * gain * math.sqrt(2)


def _tone(out, sr, k0, start, end, pitch, gains, timbre):
    """Add one note to `out` (the block starting at sample k0 of the note's timeline), phase-locked to the note's own
    start so a note sounds the same however the stream is cut into blocks."""
    harmonics, attack, decay, release = TIMBRES[timbre]
    a, b = max(k0, start), min(k0 + len(out), end + int(release * sr * 6))
    if b <= a:
        return
    t = (np.arange(a, b) - start) / sr
    freq = 440.0 * 2 ** ((pitch - 69) / 12)
    wave = np.zeros(len(t))
    for h, amp in enumerate(harmonics, 1):
        if freq * h < sr / 2:
            wave += amp * np.sin(2 * np.pi * freq * h * t)
    env = np.minimum(1.0, t / attack)
    if decay:
        env *= np.exp(-t / (decay * min(1.0, 440.0 / freq) ** 0.5))
    held = (end - start) / sr
    env *= np.where(t > held, np.exp(-(t - held) / release), 1.0)
    out[a - k0:b - k0] += (wave * env)[:, None] * gains * 0.22


def _click(out, sr, k0, at, accent):
    a, b = max(k0, at), min(k0 + len(out), at + int(CLICK_SECONDS * sr))
    if b <= a:
        return
    t = (np.arange(a, b) - at) / sr
    out[a - k0:b - k0] += (np.sin(2 * np.pi * (1760 if accent else 1320) * t) * np.exp(-t / 0.004) * 0.35)[:, None]


def render(mix: Mix, k0: int, frames: int, sr: int = C.SAMPLE_RATE) -> np.ndarray:
    """The mix for timeline samples [k0, k0 + frames) -> float32 [frames, 2]."""
    out = np.zeros((frames, 2), np.float32)
    k1 = k0 + frames
    for rec in mix.recordings:
        a = k0 + rec.offset
        lo, hi = max(a, 0), min(a + frames, len(rec.samples))
        if hi > lo:
            out[lo - a:hi - a] += rec.samples[lo:hi] * rec.gains
    for synth in mix.synths:
        tail = int(TIMBRES[synth.timbre][3] * sr * 6)
        i = int(np.searchsorted(synth.ends, k0 - tail, side="right"))
        while i < len(synth.starts) and synth.starts[i] < k1:
            _tone(out, sr, k0, int(synth.starts[i]), int(synth.ends[i]), float(synth.pitches[i]), synth.gains, synth.timbre)
            i += 1
    if len(mix.clicks):
        i = int(np.searchsorted(mix.clicks, k0 - int(CLICK_SECONDS * sr)))
        while i < len(mix.clicks) and mix.clicks[i] < k1:
            _click(out, sr, k0, int(mix.clicks[i]), bool(mix.accents[i]))
            i += 1
    return out


class _Stream(QIODevice):
    """The pull side of the sink: every read renders the next block."""

    def __init__(self, engine):
        super().__init__()
        self.engine = engine

    def readData(self, maxlen):
        return self.engine._next_block(maxlen)

    def writeData(self, data):
        return 0

    def bytesAvailable(self):
        return 1 << 20

    def isSequential(self):
        return True


class _SinkWorker(QObject):
    """Owns the QAudioSink inside the audio thread."""

    def __init__(self, engine):
        super().__init__()
        self.engine, self.sink, self.stream = engine, None, None
        self.running = False

    @Slot(str, float)
    def command(self, name, value):
        if name == "start":
            self._start()
        elif name == "stop":
            self._stop()
        elif name == "volume" and self.sink is not None:
            self.sink.setVolume(value)

    def _start(self):
        if self.sink is None:
            device = QMediaDevices.defaultAudioOutput()
            fmt = QAudioFormat()
            fmt.setSampleRate(self.engine.sr)
            fmt.setChannelCount(2)
            fmt.setSampleFormat(QAudioFormat.Float)
            if device.isNull() or not device.isFormatSupported(fmt):
                self.engine.error = "No audio output supports 48 kHz float stereo."
                return
            self.sink = QAudioSink(device, fmt, self)
            self.sink.setBufferSize(int(self.engine.sr * C.AUDIO_BUFFER_SECONDS) * 8)
            self.sink.setVolume(self.engine.volume)
        if self.running:
            return
        self.stream = _Stream(self.engine)
        self.stream.open(QIODevice.OpenModeFlag.ReadOnly)
        self.sink.start(self.stream)
        self.running = True

    def _stop(self):
        if self.sink is not None and self.running:
            self.sink.stop()
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        self.running = False


class Engine(QObject):
    """Play / pause / seek the timeline and audition single notes. Positions are timeline seconds."""

    stateChanged = Signal(bool)
    _command = Signal(str, float)

    BLOCK = 1024

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sr = C.SAMPLE_RATE
        self.mix = Mix()
        self.playing = False
        self.volume = 1.0
        self.error = None
        self.pos = 0                      # audio thread: next timeline sample to render
        self._seek = None                 # UI -> audio thread: jump here before the next block
        self._mark = (0, 0.0)             # audio thread -> UI: (timeline sample after the last block, when it was read)
        self._start_sample = 0
        self._pending = collections.deque()   # UI -> audio thread: auditioned notes
        self._auditions = []
        self._thread = QThread()
        self._worker = _SinkWorker(self)
        self._worker.moveToThread(self._thread)
        self._command.connect(self._worker.command)
        self._thread.start()
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self._stop_if_idle)

    def shutdown(self):
        self.playing = False
        self._command.emit("stop", 0.0)
        self._thread.quit()
        self._thread.wait(2000)

    def set_volume(self, volume):
        self.volume = volume
        self._command.emit("volume", volume)

    # -- transport ---------------------------------------------------------------------------------------------------
    def play(self, seconds):
        sample = max(0, int(seconds * self.sr))
        self._seek, self._start_sample = sample, sample
        self._mark = (sample, time.monotonic() + C.AUDIO_LATENCY_SECONDS)
        self.playing = True
        self._command.emit("start", 0.0)
        self.stateChanged.emit(True)

    def seek(self, seconds):
        if self.playing:
            self.play(seconds)

    def pause(self):
        if not self.playing:
            return
        where = self.position()
        self.playing = False
        self.pos = int(where * self.sr)
        if not self._auditions and not self._pending:
            self._command.emit("stop", 0.0)
        self.stateChanged.emit(False)

    def position(self):
        """Timeline seconds now audible: the last rendered block, minus the output latency, plus the time since."""
        if not self.playing:
            return self.pos / self.sr
        sample, at = self._mark
        k = sample + (time.monotonic() - at - C.AUDIO_LATENCY_SECONDS) * self.sr
        k = min(max(k, self._start_sample), sample) if sample >= self._start_sample else self._start_sample
        loop = self.mix.loop
        if loop and loop[1] > loop[0] and k >= loop[1]:
            k = loop[0] + (k - loop[0]) % (loop[1] - loop[0])
        return k / self.sr

    def audition(self, pitch, gains=None, seconds=0.35):
        self._pending.append([float(pitch), gains if gains is not None else pan_gains(0.9, 0), 0, int(seconds * self.sr)])
        self._command.emit("start", 0.0)
        self._idle.start(int((seconds + 0.8) * 1000))

    def _stop_if_idle(self):
        if not self.playing:
            self._command.emit("stop", 0.0)

    # -- audio thread ------------------------------------------------------------------------------------------------
    def _next_block(self, maxlen):
        frames = min(maxlen // 8, self.BLOCK)
        if frames <= 0:
            return b""
        out = np.zeros((frames, 2), np.float32)
        if self.playing:
            if self._seek is not None:
                self.pos, self._seek = self._seek, None
            mix, done = self.mix, 0
            while done < frames:
                take = frames - done
                if mix.loop and mix.loop[1] > mix.loop[0]:
                    if self.pos >= mix.loop[1]:
                        self.pos = mix.loop[0]
                    take = min(take, mix.loop[1] - self.pos)
                out[done:done + take] = render(mix, self.pos, take, self.sr)
                self.pos += take
                done += take
            self._mark = (self.pos, time.monotonic())
        while self._pending:
            self._auditions = self._auditions[-3:] + [self._pending.popleft()]
        for item in self._auditions:
            pitch, gains, done, length = item
            _tone(out, self.sr, done, 0, length, pitch, gains, "pluck")
            item[2] += frames
        self._auditions = [a for a in self._auditions if a[2] < a[3] + self.sr // 2]
        np.tanh(out, out=out)
        return out.tobytes()
