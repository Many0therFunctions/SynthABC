"""The editor's state and every action on it: the open sheet (ScoreDocument), its tracks (the two ABC voices and any
recordings), selection, playhead, playback and what is remembered per sheet. Views read from it and call its methods;
it tells them what changed through signals. Every score edit goes through `edit`, so validation, undo, selection
and the playback mix are handled in one place."""

from __future__ import annotations

import bisect
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal, Slot

from . import audio as A
from . import config as C
from . import score as S
from .abc_score import AbcError
from .engine import Engine, Mix, Recording, Synth, pan_gains, render
from .transcribe import sheet_name
from .ui.theme import AUDIO_COLORS, TRACK_COLORS

VOICES = ("Vocal", "Ins")


def default_octave_up(path=None):
    """Per voice: is the sheet written an octave above what sounds? Vocal yes (YuE2 sings it -12 on every mint measured,
    and the singers on the user's songs sit -12 below SheetSage2's line), except in a '-sung' sheet (transcribe.py
    --sung-octave); Ins no: YuE2 plays a SheetSage2 Ins line mostly as written (2026-11-27, 11 mints; on sheets it wrote
    itself 3 of 6 sounded -12). Either can be switched per sheet; only such choices are saved (Session._sheet_state)."""
    return {"Vocal": not (path and C.sung_octave_sheet(path)), "Ins": False}


class Track:
    def __init__(self, kind, name, color):
        self.kind, self.name, self.color = kind, name, color
        self.gain, self.pan, self.mute, self.solo = 1.0, 0.0, False, False

    def state(self):
        return {"gain": self.gain, "pan": self.pan, "mute": self.mute, "solo": self.solo}

    def restore(self, state):
        for key, kind in (("gain", float), ("pan", float), ("mute", bool), ("solo", bool)):
            if isinstance(state.get(key), (int, float, bool)):
                setattr(self, key, kind(state[key]))


class VoiceTrack(Track):
    def __init__(self, voice):
        super().__init__("voice", voice, TRACK_COLORS[voice])
        self.voice = voice
        self.gain = 0.8


class AudioTrack(Track):
    def __init__(self, path, color):
        super().__init__("audio", os.path.splitext(os.path.basename(path))[0], color)
        self.path = path
        self.offset = 0.0              # recording time (s) of bar 1
        self.aligned = False           # offset set by auto-align or by hand; until then it is aligned once its onsets exist
        self.samples = self.peaks = self.env = None
        self.spectro = None            # (uint8 [rows, frames], hop seconds): audio.pitch_spectrogram's image
        self.onsets = None             # its onset strength per frame, for auto-align
        self.status = "loading"

    def state(self):
        return {**super().state(), "path": self.path, "offset": self.offset, "aligned": self.aligned}


class Settings:
    """settings.json in SynthABC/state: recent files, window layout, and per sheet its recordings, their alignment and
    the track mix. A malformed file or entry is skipped with a warning, never raised."""

    def __init__(self):
        self.data = {"recent": [], "sheets": {}, "ui": {}}
        try:
            with open(C.SETTINGS_FILE, encoding="utf-8") as f:
                loaded = json.load(f)
            for key, kind in (("recent", list), ("sheets", dict), ("ui", dict)):
                if isinstance(loaded.get(key), kind):
                    self.data[key] = loaded[key]
                elif key in loaded:
                    print(f"[SynthABC] settings: ignoring malformed {key!r}")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as error:
            print(f"[SynthABC] settings: {C.SETTINGS_FILE} unreadable ({error}); starting fresh")

    def sheet(self, path):
        entry = self.data["sheets"].get(os.path.abspath(path))
        return entry if isinstance(entry, dict) else {}

    def remember(self, path, entry):
        self.data["sheets"][os.path.abspath(path)] = entry
        recent = [p for p in self.data["recent"] if isinstance(p, str) and p != os.path.abspath(path)]
        self.data["recent"] = [os.path.abspath(path)] + recent[:14]

    def save(self):
        os.makedirs(C.STATE_DIR, exist_ok=True)
        S.atomic_write(C.SETTINGS_FILE, json.dumps(self.data, indent=1))


class Session(QObject):
    scoreChanged = Signal(str)        # "notes" | "chords" | "structure" | "all"
    tracksChanged = Signal()
    audioChanged = Signal()
    selectionChanged = Signal()
    playheadChanged = Signal()
    revealRequested = Signal(int)     # the views scroll to show this tick (Session.seek(..., reveal=True))
    viewChanged = Signal()
    message = Signal(str, bool)       # text, is_error
    fileChanged = Signal()
    sheetOpened = Signal()                # a new sheet replaced the old one (views reset their zoom)
    brokenSheet = Signal(str, str, str)   # path, text, error: a sheet that does not parse, for the ABC panel
    transcribeLog = Signal(str)
    _delivered = Signal(object, object)   # worker thread -> UI thread: (callback, value)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = Settings()
        self.doc = S.ScoreDocument()
        self.engine = Engine(self)
        self.tracks = [VoiceTrack(v) for v in VOICES]
        self.current = "Vocal"
        self.selection = set()
        self.playhead = 0
        self.play_from = 0
        self.snap = S.PPQ // 4
        self.note_length = S.PPQ
        self.metronome = False
        self.octave_up = default_octave_up()   # per voice: written an octave above what sounds -> shown / played -12
        self.tempo = None             # playback / alignment BPM; None = the sheet's Q:
        # where the recording leaves that one tempo: [(tick, seconds)] = how far the sheet's clock is ahead (+) of the
        # straight line at `tempo` there, linear between anchors, constant beyond them (auto-align's tempo map; None = none)
        self.warp = None
        self._warp_bars = None        # the bar_starts the warp was made for: a structure edit makes it stale
        self.ghost = True
        self.follow = True
        self.loop = False
        # what of the recording is drawn under the notes: "wave" (Synthesizer V's grey waveform on each note), "spectro"
        # (pitch spectrogram, opt-in: for checking a note against what actually sounds), "both" or "off"
        self.overlay = {"mode": "wave", "source": None, "opacity": 0.75, "contrast": 0.7, "cmap": "grey"}
        self.clipboard = None
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="synthabc")
        self._delivered.connect(self._deliver)
        self._backed_up = set()
        self._process = None
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick_playback)
        self._remember = QTimer(self)
        self._remember.setSingleShot(True)
        self._remember.setInterval(800)
        self._remember.timeout.connect(self.save_settings)
        self.doc.load(S.DEFAULT_SCORE)

    # ---- basic reads -------------------------------------------------------------------------------------------
    @property
    def info(self):
        return self.doc.info

    @property
    def roll(self):
        return self.doc.info["roll"]

    def notes(self, voice=None):
        return self.roll["tracks"][voice or self.current]

    def shift(self, voice=None):
        """Semitones from written to sounding pitch: -12 for a voice written in YuE2's sheet octave (octave_up)."""
        return -12 if self.octave_up[voice or self.current] else 0

    def set_octave_up(self, voice, value):
        """Show and play `voice` an octave below what is written (True) or as written. The file is not touched."""
        self.octave_up[voice] = bool(value)
        self.refresh_mix()
        self.schedule_remember()
        self.viewChanged.emit()
        self.tracksChanged.emit()

    def other_voice(self, voice=None):
        return "Ins" if (voice or self.current) == "Vocal" else "Vocal"

    def voice_track(self, voice):
        return next(t for t in self.tracks if t.kind == "voice" and t.voice == voice)

    def audio_tracks(self):
        return [t for t in self.tracks if t.kind == "audio"]

    def overlay_track(self):
        tracks = [t for t in self.audio_tracks() if t.samples is not None]
        source = self.overlay["source"]
        return source if source in tracks else (tracks[0] if tracks else None)

    @property
    def bpm(self):
        return self.tempo or self.info["bpm"]

    def seconds(self, tick):
        """Timeline seconds of a tick (or array of ticks): the playback tempo, bent by the tempo map where there is one."""
        base = np.asarray(tick, np.float64) * (60.0 / (self.bpm * S.PPQ))
        if self.warp:
            base = base + np.interp(np.asarray(tick, np.float64), *self._warp_arrays())
        return float(base) if np.ndim(base) == 0 else base

    def tick_at(self, seconds):
        """The tick at a timeline time (or array of times): the inverse of seconds()."""
        if not self.warp:
            out = np.asarray(seconds, np.float64) * (self.bpm * S.PPQ / 60.0)
        else:
            ticks, deviation = self._warp_arrays()
            far = max(ticks[-1], self.roll["total_ticks"]) + 10 ** 9
            ticks = np.concatenate([[-far], ticks, [far]])                # constant deviation beyond the anchors
            deviation = np.concatenate([[deviation[0]], deviation, [deviation[-1]]])
            out = np.interp(np.asarray(seconds, np.float64), ticks * (60.0 / (self.bpm * S.PPQ)) + deviation, ticks)
        return float(out) if np.ndim(out) == 0 else out

    def _warp_arrays(self):
        return np.array([a[0] for a in self.warp], np.float64), np.array([a[1] for a in self.warp], np.float64)

    def set_warp(self, anchors):
        """`anchors`: [(tick, deviation seconds)] in tick order, deviations that keep time advancing; None or [] = one tempo."""
        self.warp, self._warp_bars = (list(anchors) or None), (list(self.roll["bar_starts"]) if anchors else None)
        self.refresh_mix()
        self.schedule_remember()
        self.viewChanged.emit()

    def warp_summary(self):
        if not self.warp:
            return ""
        dev = [a[1] for a in self.warp]
        return f"tempo map: {len(self.warp)} markers, {min(dev):+.2f} .. {max(dev):+.2f} s from one tempo"

    # ---- warp markers (the tempo map by hand) --------------------------------------------------------------------
    # A marker pins a recording time under a tick. Auto-align's anchors are markers too. Between markers the sheet's clock
    # runs straight; a marker you move bends it as far as its neighbours, and with no neighbour on a side moves that whole
    # side along (as a DAW's warp markers do: pin a beat first where the recording is already right).
    def deviation_at(self, tick):
        """Seconds the sheet's clock is ahead (+) of the straight line at `tempo` at `tick` (0 without a tempo map)."""
        return float(np.interp(tick, *self._warp_arrays())) if self.warp else 0.0

    def marker_near(self, tick, tolerance):
        """The marker within `tolerance` ticks of `tick`, else None."""
        if not self.warp:
            return None
        ticks = self._warp_arrays()[0]
        i = int(np.argmin(np.abs(ticks - tick)))
        return float(ticks[i]) if abs(ticks[i] - tick) <= tolerance else None

    def set_marker(self, tick, deviation=None, moving=None):
        """A marker at `tick`, `deviation` seconds from the straight line (None: its current deviation, a pin that changes
        nothing by itself). `moving`: the marker this one replaces (a drag). Clamped so the clock keeps advancing: each
        segment between neighbours keeps at least a tenth of its straight length. -> the deviation set."""
        tick = float(max(0, min(self.roll["total_ticks"], tick)))
        if deviation is None:
            deviation = self.deviation_at(tick)
        others = [a for a in (self.warp or []) if a[0] not in (tick, moving)]
        per_tick = 60.0 / (self.bpm * S.PPQ)
        before = [a for a in others if a[0] < tick]
        after = [a for a in others if a[0] > tick]
        if before:
            deviation = max(deviation, before[-1][1] - 0.9 * (tick - before[-1][0]) * per_tick)
        if after:
            deviation = min(deviation, after[0][1] + 0.9 * (after[0][0] - tick) * per_tick)
        self.set_warp(sorted(others + [(tick, float(deviation))]))
        return deviation

    def remove_marker(self, tick):
        if self.warp:
            self.set_warp([a for a in self.warp if a[0] != tick])

    def place_name(self, tick):
        """'bar 3' or 'bar 3 beat 2.5' for a tick."""
        roll = self.roll
        bar = S.bar_of_tick(roll, int(min(tick, roll["total_ticks"] - 1)))
        beat = (tick - roll["bar_starts"][bar]) / S.PPQ
        return f"bar {bar + 1}" + (f" beat {beat + 1:.2f}".rstrip("0").rstrip(".") if beat else "")

    def marker_neighbours(self, tick):
        """(the marker before `tick`, the one after), each a tick or None: how far a marker's move reaches."""
        ticks = [a[0] for a in self.warp or [] if a[0] != tick]
        return max((t for t in ticks if t < tick), default=None), min((t for t in ticks if t > tick), default=None)

    def valid_warp(self, value):
        """A saved warp, if it is one: pairs of numbers, ticks increasing within the sheet, time advancing at self.bpm."""
        if not isinstance(value, list) or not value:
            return None
        try:
            anchors = [(float(t), float(d)) for t, d in value]
        except (TypeError, ValueError):
            return None
        ticks, dev = np.array([t for t, _ in anchors]), np.array([d for _, d in anchors])
        if np.any(np.diff(ticks) <= 0) or ticks[0] < 0 or ticks[-1] > self.roll["total_ticks"]:
            return None
        if np.any(np.diff(ticks) * 60.0 / (self.bpm * S.PPQ) + np.diff(dev) <= 0):
            return None
        return anchors

    def snap_tick(self, tick, mode="round"):
        """Snap to the grid, which restarts at every barline (odd-length bars stay aligned)."""
        roll = self.roll
        bar = S.bar_of_tick(roll, int(tick))
        start, end = roll["bar_starts"][bar], roll["bar_starts"][bar + 1]
        steps = (tick - start) / self.snap
        steps = {"round": round, "floor": np.floor, "ceil": np.ceil}[mode](steps)
        return int(min(end, max(start, start + steps * self.snap)))

    def file_unit(self):
        """The sheet's L: as ticks (L:1/16 -> 64)."""
        return 4 * S.PPQ // int(self.info["unit"].split("/")[1])

    # ---- the one edit path -------------------------------------------------------------------------------------
    def edit(self, change, label, scope="notes", select=None, voice=None):
        """Apply change(draft) to the sheet. On success the notes in `select` (dicts, written pitches, of `voice`) become
        the selection. -> (True, change's result) or (False, None) after reporting why the edit cannot be written."""
        try:
            value = self.doc.commit(change, label)
        except AbcError as error:
            self.message.emit(str(error), True)
            return False, None
        if voice and voice != self.current and select is not None:
            self.current = voice
        self._after_change(scope, select)
        return True, value

    def _after_change(self, scope, select=None):
        if select is not None:
            wanted = {(n["start"], n["duration"], n["pitch"]) for n in select}
            self.selection = {i for i, n in enumerate(self.notes()) if (n["start"], n["duration"], n["pitch"]) in wanted}
        else:
            self.selection = {i for i in self.selection if i < len(self.notes())} if scope in ("chords",) else set()
        self.playhead = min(self.playhead, self.roll["total_ticks"])
        if self.warp and list(self.roll["bar_starts"]) != self._warp_bars:
            self.warp = self._warp_bars = None      # bars moved: the tempo map's ticks no longer mean the same bars
            self.message.emit("Bars changed: the recording's tempo map was dropped (one tempo again; Auto-align to redo it).", False)
        self.refresh_mix()
        self.scoreChanged.emit(scope)
        self.selectionChanged.emit()
        self.fileChanged.emit()

    def undo(self):
        self._history(self.doc.undo, "Undo")

    def redo(self):
        self._history(self.doc.redo, "Redo")

    def _history(self, step, word):
        label = step()
        if label is None:
            return
        self.selection = set()
        self._after_change("all")
        self.message.emit(f"{word}: {label}", False)

    # ---- note edits ----------------------------------------------------------------------------------------------
    def place(self, remove, placed, label, voice=None):
        voice = voice or self.current
        ok, touched = self.edit(lambda d: S.place_notes(d, voice, set(remove), placed), label, select=placed, voice=voice)
        if ok and touched:
            self.message.emit(f"{label}: {touched} overlapping note{'s' * (touched != 1)} trimmed to keep the {voice} line monophonic.", False)
        return ok

    def selected_notes(self):
        notes = self.notes()
        return [dict(notes[i]) for i in sorted(self.selection) if i < len(notes)]

    def select(self, indices, add=False):
        self.selection = (self.selection | set(indices)) if add else set(indices)
        self.selectionChanged.emit()

    def select_all(self):
        self.select(range(len(self.notes())))

    def set_current(self, voice):
        if voice != self.current:
            self.current, self.selection = voice, set()
            self.viewChanged.emit()
            self.selectionChanged.emit()
            self.tracksChanged.emit()

    def delete_selection(self):
        if self.selection:
            count = len(self.selection)
            self.edit(lambda d: S.place_notes(d, self.current, set(self.selection), []), f"Delete {count} note{'s' * (count != 1)}")

    def transform_selection(self, label, fn):
        """Replace each selected note by fn(note) (a dict, or None to drop it)."""
        if not self.selection:
            return False
        placed = [n for n in (fn(dict(x)) for x in self.selected_notes()) if n]
        return self.place(self.selection, placed, label)

    def nudge(self, ticks=0, semitones=0):
        notes = self.selected_notes()
        if not notes:
            return
        total = self.roll["total_ticks"]
        ticks = max(-min(n["start"] for n in notes), min(total - max(n["start"] + n["duration"] for n in notes), ticks))
        if any(not 0 <= n["pitch"] + semitones <= 127 for n in notes) or (ticks == 0 and semitones == 0):
            return
        label = f"Transpose {semitones:+d}" if semitones else "Move notes"
        if self.transform_selection(label, lambda n: dict(n, start=n["start"] + ticks, pitch=n["pitch"] + semitones)) and semitones:
            self.audition(notes[0]["pitch"] + semitones)

    def duplicate_selection(self):
        notes = self.selected_notes()
        if not notes:
            return
        a, b = min(n["start"] for n in notes), max(n["start"] + n["duration"] for n in notes)
        span = max(self.snap, -(-(b - a) // self.snap) * self.snap)
        placed = [dict(n, start=n["start"] + span) for n in notes]
        if max(n["start"] + n["duration"] for n in placed) > self.roll["total_ticks"]:
            self.message.emit("No room after the selection to duplicate it into; add bars first.", True)
            return
        self.place(set(), placed, "Duplicate notes")

    def quantize_selection(self):
        def snap(n):
            start = self.snap_tick(n["start"])
            end = max(start + self.snap, self.snap_tick(n["start"] + n["duration"]))
            return dict(n, start=start, duration=min(end, self.roll["total_ticks"]) - start)
        self.transform_selection("Quantize", snap)

    def legato_selection(self):
        notes = self.notes()
        starts = [n["start"] for n in notes]
        total = self.roll["total_ticks"]

        def extend(n):
            nxt = bisect.bisect_right(starts, n["start"])
            return dict(n, duration=(starts[nxt] if nxt < len(starts) else total) - n["start"])
        self.transform_selection("Legato", extend)

    def move_selection_to(self, target):
        if not self.selection or target == self.current:
            return
        moving = self.selected_notes()
        source = self.current
        ok, touched = self.edit(lambda d: S.move_to_voice(d, source, set(self.selection), target),
                                f"Move {len(moving)} notes to {target}", select=moving, voice=target)
        if ok:
            self.tracksChanged.emit()
            self.viewChanged.emit()

    def copy_selection(self, cut=False):
        notes = self.selected_notes()
        if not notes:
            return
        origin = min(n["start"] for n in notes)
        self.clipboard = [dict(n, start=n["start"] - origin) for n in notes]
        if cut:
            self.delete_selection()
        self.message.emit(f"{'Cut' if cut else 'Copied'} {len(notes)} note{'s' * (len(notes) != 1)}.", False)

    def paste(self):
        if not self.clipboard:
            return
        at = self.snap_tick(self.playhead, "floor")
        placed = [dict(n, start=n["start"] + at) for n in self.clipboard]
        total = self.roll["total_ticks"]
        placed = [dict(n, duration=min(n["duration"], total - n["start"])) for n in placed if n["start"] < total]
        if placed:
            self.place(set(), placed, f"Paste {len(placed)} notes")

    # ---- sheet-level edits ---------------------------------------------------------------------------------------
    def set_chord(self, tick, symbol, label=None):
        self.edit(lambda d: S.set_chord(d, tick, symbol), label or ("Remove chord" if symbol is None else f"Chord {symbol}"), "chords")

    def move_chord(self, old, new):
        symbol = next((c["symbol"] for c in self.roll["chords"] if c["start"] == old), None)
        if symbol is None or old == new:
            return

        def change(d):
            S.set_chord(d, old, None)
            S.set_chord(d, new, symbol)
        self.edit(change, f"Move chord {symbol}", "chords")

    def set_tempo(self, bpm):
        self.edit(lambda d: d.__setitem__("bpm", int(bpm)), f"Tempo {int(bpm)}", "structure")

    def transpose_to(self, key):
        self.edit(lambda d: S.transpose_score(d, key), f"Transpose to {key}", "all")

    def set_key_at(self, tick, key):
        self.edit(lambda d: S.set_key_change(d, tick, key), "Remove key change" if key is None else f"Key {key}", "structure")

    def structure(self, label, fn, *args):
        """A bar / section edit from score.py: fn(data, *args)."""
        return self.edit(lambda d: fn(d, *args), label, "structure")[0]

    def swap_voices(self):
        self.edit(S.swap_voices, "Swap Vocal and Ins", "all")

    def clear_voice(self, voice):
        self.edit(lambda d: d["roll"]["tracks"].__setitem__(voice, []), f"Clear {voice}", "all")

    def shift_voice_octave(self, voice, octaves):
        """Rewrite `voice` an octave up (a sheet written where it sounds -> YuE2's sheet octave) or down, in the text itself."""
        try:
            text = S.shift_voice_octaves(self.info["abc"], voice, octaves)
            self.doc.replace_text(text, f"{voice} line {'up' if octaves > 0 else 'down'} an octave")
        except AbcError as error:
            self.message.emit(str(error), True)
            return
        self._after_change("all")
        self.set_octave_up(voice, octaves > 0)       # the notes stay where they sound; only the writing moved

    def apply_text(self, text, label="Edit ABC text"):
        try:
            self.doc.replace_text(text, label)
        except AbcError as error:
            self.message.emit(str(error), True)
            return False
        self._after_change("all")
        return True

    # ---- view options ------------------------------------------------------------------------------------------
    def set_option(self, name, value):
        setattr(self, name, value)
        if name == "tempo":
            self.warp = self._warp_bars = None      # a tempo chosen by hand (or Q: again) is one tempo throughout
        if name in ("tempo", "metronome", "loop"):
            self.refresh_mix()
            self.schedule_remember()
        self.viewChanged.emit()

    def set_overlay(self, **values):
        self.overlay.update(values)
        self.viewChanged.emit()

    # ---- files ---------------------------------------------------------------------------------------------------
    def new_sheet(self):
        self.pause()
        self.doc.load(S.BLANK_SCORE)
        self._reset_tracks()
        self.octave_up, self.tempo, self.warp, self._warp_bars = default_octave_up(), None, None, None
        self._loaded()

    def open_sheet(self, path, text=None):
        """Open a sheet file (or `text` for it: a broken file fixed in the ABC panel, or a track's sheet decoded from its
        abc_tokens.npy, not on disk until saved), its recording and its settings."""
        fixed = text is not None
        if not fixed:
            try:
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except (OSError, UnicodeDecodeError) as error:
                self.message.emit(f"Cannot read {path}: {error}", True)
                return False
        self.pause()
        try:
            self.doc.load(text, os.path.abspath(path))
        except AbcError as error:
            self.brokenSheet.emit(os.path.abspath(path), text, str(error))
            return False
        if fixed:
            self.doc.saved_abc = None        # the file on disk is still the broken one until saved
        self._reset_tracks()
        state = self.settings.sheet(path)
        # the per-voice choices made for this sheet ("octave": only voices switched away from the default), else the
        # default; the legacy Vocal-only "vocal_up" recorded the default of its day, not a choice, so it is not read
        saved = state.get("octave") if isinstance(state.get("octave"), dict) else {}
        self.octave_up = {v: saved[v] if isinstance(saved.get(v), bool) else d for v, d in default_octave_up(path).items()}
        tempo = state.get("tempo")
        self.tempo = float(tempo) if isinstance(tempo, (int, float)) and 20 <= tempo <= 400 else None
        self.warp = self.valid_warp(state.get("warp"))
        self._warp_bars = list(self.roll["bar_starts"]) if self.warp else None
        for voice, saved in (state.get("voices") or {}).items():
            if voice in VOICES and isinstance(saved, dict):
                self.voice_track(voice).restore(saved)
        saved_audio = [a for a in state.get("audio") or [] if isinstance(a, dict) and os.path.exists(str(a.get("path")))]
        for entry in saved_audio:
            self.add_audio(entry["path"], entry)
        if not saved_audio:
            found = A.find_audio(path)
            if found:
                self.add_audio(found[0])
                self.message.emit(f"Recording found: {found[0]}", False)
            else:
                self.message.emit("No recording with this sheet's name was found: File ▸ Import Audio (Ctrl+I) to add it.", False)
        self._loaded()
        self.settings.remember(path, self._sheet_state())
        self.save_settings()
        return True

    def _reset_tracks(self):
        self.tracks = [VoiceTrack(v) for v in VOICES]
        self.overlay["source"] = None
        self.selection, self.playhead, self.play_from = set(), 0, 0

    def _loaded(self):
        self.current = "Vocal" if self.notes("Vocal") or not self.notes("Ins") else "Ins"
        self.snap = self.file_unit() if self.file_unit() >= S.PPQ // 8 else S.PPQ // 8
        self.refresh_mix()
        self.scoreChanged.emit("all")
        self.tracksChanged.emit()
        self.viewChanged.emit()
        self.selectionChanged.emit()
        self.playheadChanged.emit()
        self.fileChanged.emit()
        self.sheetOpened.emit()

    def save(self, path=None):
        path = os.path.abspath(path or self.doc.path)
        if os.path.exists(path) and path not in self._backed_up:
            os.makedirs(C.BACKUP_DIR, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            shutil.copy2(path, os.path.join(C.BACKUP_DIR, f"{stamp}_{os.path.basename(path)}"))
            self._backed_up.add(path)
        self.doc.save(path)
        self.settings.remember(path, self._sheet_state())
        self.save_settings()
        self.fileChanged.emit()
        self.message.emit(f"Saved {path}", False)

    def export_midi(self, path, voices, heard):
        """heard: each voice at the pitch shown and played (its octave_up shift), else as written in the sheet."""
        shift = {v: self.shift(v) for v in voices} if heard else {}
        try:
            S.atomic_write(path, S.export_midi(self.info, voices, shift))
        except AbcError as error:
            self.message.emit(str(error), True)
            return
        self.message.emit(f"MIDI written: {path}", False)

    def bounce(self, path):
        """The audible mix (respecting mute / solo) from bar 1 to the end of the song, as a 48 kHz wav."""
        import soundfile as sf

        mix = self.build_mix(loop=False)
        total = int(self.seconds(self.roll["total_ticks"]) * self.engine.sr) + self.engine.sr
        out = np.concatenate([render(mix, k, min(65536, total - k), self.engine.sr) for k in range(0, total, 65536)])
        sf.write(path, np.tanh(out), self.engine.sr, subtype="PCM_16")
        self.message.emit(f"Bounced {total / self.engine.sr:.1f} s to {path}", False)

    def _sheet_state(self):
        defaults = default_octave_up(self.doc.path)
        return {"octave": {v: on for v, on in self.octave_up.items() if on != defaults[v]}, "tempo": self.tempo,
                "warp": [[t, round(d, 4)] for t, d in self.warp] if self.warp else None,
                "voices": {t.voice: t.state() for t in self.tracks if t.kind == "voice"},
                "audio": [t.state() for t in self.audio_tracks()]}

    def schedule_remember(self):
        if self.doc.path:
            self._remember.start()

    def save_settings(self):
        if self.doc.path:
            self.settings.remember(self.doc.path, self._sheet_state())
        try:
            self.settings.save()
        except OSError as error:
            self.message.emit(f"Settings not saved: {error}", True)

    # ---- recordings ----------------------------------------------------------------------------------------------
    def add_audio(self, path, state=None):
        track = AudioTrack(os.path.abspath(path), AUDIO_COLORS[len(self.audio_tracks()) % len(AUDIO_COLORS)])
        if state:
            track.restore(state)
            if isinstance(state.get("offset"), (int, float)):
                track.offset = float(state["offset"])
            # settings from before the "aligned" flag: an offset somebody moved off 0 counts as aligned
            track.aligned = state.get("aligned") is True or ("aligned" not in state and track.offset != 0.0)
        self.tracks.append(track)
        self.tracksChanged.emit()
        self._run(lambda: self._load_audio(track.path), lambda result: self._audio_ready(track, result),
                  lambda error: self._audio_failed(track, error))
        self.schedule_remember()
        return track

    @staticmethod
    def _load_audio(path):
        samples = A.decode(path)
        return samples, A.Peaks(samples), A.envelope(samples, C.SAMPLE_RATE)

    def _audio_ready(self, track, result):
        if track not in self.tracks:
            return
        track.samples, track.peaks, track.env = result
        track.status = "ready"
        self.refresh_mix()
        self.audioChanged.emit()
        self.tracksChanged.emit()
        self.message.emit(f"Loaded {os.path.basename(track.path)} ({len(track.samples) / C.SAMPLE_RATE:.1f} s). "
                          "Computing its pitch spectrogram…", False)
        self._run(lambda: A.pitch_spectrogram(track.samples, C.SAMPLE_RATE), lambda r: self._spectro_ready(track, r),
                  lambda error: self.message.emit(f"Pitch spectrogram failed: {error}", True))

    def _audio_failed(self, track, error):
        track.status = "failed"
        self.tracksChanged.emit()
        self.message.emit(f"Cannot decode {track.path}: {error}", True)

    def _spectro_ready(self, track, result):
        track.spectro, track.onsets = (result["image"], result["hop"]), result["onsets"]
        self.audioChanged.emit()
        if not track.aligned and len(self.onset_ticks()) >= 8 and track in self.tracks:
            self.estimate_alignment(track, True)      # a recording nobody has aligned yet: put its bar 1 under the sheet's
        else:
            self.message.emit(f"Pitch spectrogram ready ({result['device']}).", False)

    def remove_track(self, track):
        if track.kind == "audio" and track in self.tracks:
            self.tracks.remove(track)
            self.refresh_mix()
            self.tracksChanged.emit()
            self.audioChanged.emit()
            self.schedule_remember()

    def set_offset(self, track, seconds):
        track.offset = round(float(seconds), 4)
        track.aligned = True
        self.refresh_mix()
        self.audioChanged.emit()
        self.schedule_remember()

    def track_changed(self):
        """A knob, mute or solo moved."""
        self.refresh_mix()
        self.tracksChanged.emit()
        self.schedule_remember()

    def _run(self, fn, done, failed):
        """fn() on a worker thread; done(result) or failed(error text) then runs on the UI thread."""
        def work():
            try:
                result = fn()
            except Exception as error:  # noqa: BLE001 - a decoder / CUDA failure is reported, never raised in a worker
                self._delivered.emit(failed, f"{type(error).__name__}: {error}")
                return
            self._delivered.emit(done, result)
        self._workers.submit(work)

    @Slot(object, object)
    def _deliver(self, callback, value):
        callback(value)

    def estimate_alignment(self, track, search_tempo=True):
        """Bar 1's time in `track` (and, with search_tempo, a refined BPM): the sheet's notes laid over the recording's pitch
        spectrogram, then its onsets. About a second of FFTs, so on the worker thread; applied unless the sheet changed."""
        if track.spectro is None:
            self.message.emit("Wait for the pitch spectrogram, then try again.", True)
            return
        image, hop = track.spectro
        info, notes, beats = self.info, [dict(n) for v in VOICES for n in self.notes(v)], self.beat_ticks()
        bars = list(self.roll["bar_starts"])
        self.message.emit(f"Aligning {track.name}…", False)
        self._run(lambda: A.estimate_alignment(image, track.onsets, hop, notes, beats, bars, info["bpm"], self.bpm, search_tempo,
                                               tempo_map=search_tempo),
                  lambda result: self._aligned(track, info, search_tempo, result),
                  lambda error: self.message.emit(f"Alignment failed: {error}", True))

    def _aligned(self, track, info, search_tempo, result):
        """Apply estimate_alignment's result: the playback tempo, bar 1's time in the recording and, where the recording
        leaves that tempo, the tempo map (anchors relative to bar 1; the first anchor's shift is folded into bar 1)."""
        if track not in self.tracks or info is not self.info:
            return
        if result is None:
            self.message.emit("Could not find an alignment.", True)
            return
        offset, bpm, anchors = result["offset"], result["tempo"], result["anchors"]
        if search_tempo:
            self.tempo = None if abs(bpm - self.info["bpm"]) < 1e-6 else bpm
            per_tick = 60.0 / (self.bpm * S.PPQ)
            if anchors:
                offset = anchors[0][1] - anchors[0][0] * per_tick          # bar 1 as the first anchor's shift puts it
            self.set_warp([(tick, seconds - offset - tick * per_tick) for tick, seconds in anchors])
        self.set_offset(track, offset)
        self.viewChanged.emit()
        self.message.emit(f"Aligned {track.name}: bar 1 at {offset:.3f} s, tempo {self.bpm:.2f} BPM (match {result['match']:.2f})"
                          + (f"; {self.warp_summary()}" if self.warp else "") + ". Fine-tune under Recordings (F3) or drag its clip.", False)

    def beat_ticks(self):
        roll = self.roll
        ticks = []
        for start, end, meter in zip(roll["bar_starts"], roll["bar_starts"][1:], roll["bar_meters"]):
            ticks += list(range(start, end, 4 * S.PPQ // meter[1]))
        return np.array(ticks, np.float64)

    def onset_ticks(self):
        return np.array(sorted(n["start"] for v in VOICES for n in self.notes(v)), np.float64)

    # ---- transcription ---------------------------------------------------------------------------------------------
    def transcribe(self, audio_path, cot="full", sung=False, sidecar=False):
        """SheetSage2-Refined on `audio_path` with the bundled transcriber (python -m synthabc.transcribe, the app's own
        interpreter, in its own process so the weights leave the GPU when it ends), then open the sheet it writes:
        <ini out_dir>/<song>.<cot>.ss2r[-sung].abc, or <song>.abc beside the recording (sidecar)."""
        if self._process is not None:
            self.message.emit("A transcription is already running.", True)
            return
        audio_path = os.path.abspath(audio_path)          # the transcriber runs from the SynthABC folder
        target = (os.path.splitext(audio_path)[0] + ".abc" if sidecar
                  else os.path.join(C.sheets_dir(), sheet_name(audio_path, cot, sung)))
        args = ["-m", "synthabc.transcribe", audio_path, "--cot", cot, "--overwrite"]
        args += ["--sung-octave"] if sung else []
        args += ["--sidecar"] if sidecar else []
        process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        if C.cuda_visible_devices():
            env.insert("CUDA_VISIBLE_DEVICES", C.cuda_visible_devices())
        env.insert("PYTHONUNBUFFERED", "1")
        process.setProcessEnvironment(env)
        process.setWorkingDirectory(C.APP_DIR)           # python -m finds the synthabc package from here
        process.setProcessChannelMode(QProcess.MergedChannels)
        process.readyReadStandardOutput.connect(
            lambda: self.transcribeLog.emit(bytes(process.readAllStandardOutput()).decode("utf-8", "replace")))

        def finished(code, _status):
            self._process = None
            if code == 0 and os.path.exists(target):
                if self.open_sheet(target) and not self.audio_tracks():
                    self.add_audio(audio_path)
                self.message.emit(f"SheetSage2-Refined wrote {target}", False)
            else:
                self.message.emit(f"Transcription failed (exit {code}); see the log.", True)
            self.transcribeLog.emit(f"\n[finished with exit code {code}]\n")
        process.finished.connect(finished)
        self._process = process
        self.transcribeLog.emit(f"$ {sys.executable} {' '.join(args)}\n")
        process.start(sys.executable, args)

    # ---- playback ----------------------------------------------------------------------------------------------
    def audible(self, track):
        solo = any(t.solo for t in self.tracks)
        return not track.mute and (track.solo or not solo)

    def build_mix(self, loop=True):
        sr = self.engine.sr

        def samples(ticks):                     # timeline samples of ticks: the playback tempo and the tempo map
            return np.round(self.seconds(np.asarray(ticks, np.float64)) * sr).astype(np.int64)

        synths, recordings = [], []
        for track in self.tracks:
            if not self.audible(track):
                continue
            if track.kind == "voice":
                notes = self.notes(track.voice)
                if notes:
                    starts = np.array([n["start"] for n in notes], np.float64)
                    ends = starts + np.array([n["duration"] for n in notes], np.float64)
                    pitches = np.array([n["pitch"] + self.shift(track.voice) for n in notes], np.float64)
                    synths.append(Synth(samples(starts), samples(ends), pitches, pan_gains(track.gain, track.pan),
                                        "lead" if track.voice == "Vocal" else "pluck"))
            elif track.samples is not None:
                recordings.append(Recording(track.samples, int(round(track.offset * sr)), pan_gains(track.gain * 0.85, track.pan)))
        clicks = accents = np.zeros(0)
        if self.metronome:
            beats = self.beat_ticks()
            clicks = samples(beats)
            accents = np.isin(beats, np.array(self.roll["bar_starts"], np.float64))
        span = None
        if loop and self.loop:
            span = tuple(int(v) for v in samples(self.loop_span()))
        return Mix(synths, recordings, clicks.astype(np.int64), accents.astype(bool), span)

    def loop_span(self):
        """The selection's extent, else the section under the playhead (ticks)."""
        notes = self.selected_notes()
        if notes:
            return min(n["start"] for n in notes), max(n["start"] + n["duration"] for n in notes)
        roll = self.roll
        section = roll["sections"][S.section_of_bar(roll, S.bar_of_tick(roll, self.playhead))]
        return roll["bar_starts"][section["start"]], roll["bar_starts"][section["start"] + section["bars"]]

    def refresh_mix(self):
        self.engine.mix = self.build_mix()

    def toggle_play(self):
        self.pause() if self.engine.playing else self.play()

    def play(self):
        if self.playhead >= self.roll["total_ticks"]:
            self.playhead = 0
        if self.loop:
            a, b = self.loop_span()
            if not a <= self.playhead < b:
                self.playhead = a
        self.refresh_mix()
        self.play_from = self.playhead
        self.engine.play(self.seconds(self.playhead))
        self._timer.start()
        self.viewChanged.emit()

    def pause(self):
        if not self.engine.playing:
            return
        self.engine.pause()
        self._timer.stop()
        self.playhead = int(min(self.roll["total_ticks"], self.tick_at(self.engine.position())))
        self.playheadChanged.emit()
        self.viewChanged.emit()

    def stop(self):
        playing = self.engine.playing
        self.pause()
        self.seek(self.play_from if playing else 0, reveal=True)

    def seek(self, tick, reveal=False):
        """Move the playhead. reveal: the views scroll to show it (a jump made from somewhere else: the arrangement's
        ruler, Home / End, a section in the side panel), not for a click the view itself is showing."""
        self.playhead = int(max(0, min(self.roll["total_ticks"], tick)))
        if self.engine.playing:
            self.play_from = self.playhead
            self.engine.seek(self.seconds(self.playhead))
        self.playheadChanged.emit()
        if reveal:
            self.revealRequested.emit(self.playhead)

    def _tick_playback(self):
        tick = self.tick_at(self.engine.position())
        if not self.loop and tick >= self.roll["total_ticks"]:
            self.pause()
            self.playhead = self.roll["total_ticks"]
        else:
            self.playhead = int(tick)
        self.playheadChanged.emit()

    def audition(self, pitch, voice=None):
        """Hear a written pitch of `voice` the way the synth plays it."""
        track = self.voice_track(voice or self.current)
        self.engine.audition(pitch + self.shift(voice), pan_gains(min(1.0, track.gain + 0.2), track.pan))

    def shutdown(self):
        self.save_settings()
        self.engine.shutdown()
        self._workers.shutdown(wait=False, cancel_futures=True)
        if self._process is not None:
            self._process.kill()
            self._process.waitForFinished(2000)
