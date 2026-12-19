"""The right side: Synthesizer V's vertical icon bar and the panel it opens (note properties, sheet, recordings,
export). Every control calls a Session method; every page refreshes itself from the session's signals."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
                               QInputDialog, QLabel, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy,
                               QSlider, QSpinBox, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from .. import config as CFG
from .. import score as S
from ..abc_score import KEYS
from . import icons
from .theme import C


def _title(text):
    label = QLabel(text)
    label.setProperty("role", "title")
    return label


def _section(text):
    label = QLabel(text)
    label.setProperty("role", "section")
    return label


def _note(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "dim")
    return label


def _line():
    line = QFrame()
    line.setProperty("role", "line")
    line.setFixedHeight(1)
    return line


def _button(text, slot, tip=None):
    button = QPushButton(text)
    button.clicked.connect(slot)
    button.setFocusPolicy(Qt.NoFocus)
    if tip:
        button.setToolTip(tip)
    return button


def _grid(*rows):
    grid = QGridLayout()
    grid.setSpacing(6)
    for r, row in enumerate(rows):
        for c, widget in enumerate(row):
            if widget is not None:
                grid.addWidget(widget, r, c)
    return grid


class Page(QScrollArea):
    def __init__(self, title):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QPushButton { padding: 5px 8px; }")
        inner = QWidget()
        self.lay = QVBoxLayout(inner)
        self.lay.setContentsMargins(18, 14, 18, 14)
        self.lay.setSpacing(8)
        self.lay.addWidget(_title(title))
        self.setWidget(inner)

    def add(self, item):
        (self.lay.addLayout if hasattr(item, "addWidget") and not isinstance(item, QWidget) else self.lay.addWidget)(item)
        return item

    def finish(self):
        self.lay.addStretch(1)


class NotePage(Page):
    def __init__(self, session):
        super().__init__("Note Properties")
        s = self.s = session
        self.summary = self.add(QLabel())
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.RichText)
        self.add(_grid((_button("Octave ↑", lambda: s.nudge(semitones=12)), _button("Octave ↓", lambda: s.nudge(semitones=-12))),
                       (_button("Semitone ↑", lambda: s.nudge(semitones=1)), _button("Semitone ↓", lambda: s.nudge(semitones=-1))),
                       (_button("Quantize", s.quantize_selection, "Snap starts and ends to the grid"),
                        _button("Legato", s.legato_selection, "Stretch each note to the next one")),
                       (_button("Duplicate", s.duplicate_selection), _button("Delete", s.delete_selection))))
        self.move = self.add(_button("Move to Ins", lambda: s.move_selection_to(s.other_voice())))
        self.add(_line())
        self.add(_section("Octave"))
        self.octave_up = {}
        for v in ("Vocal", "Ins"):
            box = self.add(QCheckBox(f"{v}: written an octave above what sounds\n(show and play it −12)"))
            box.toggled.connect(lambda checked, voice=v: s.set_octave_up(voice, checked))
            self.octave_up[v] = box
        self.add(_note("Default: Vocal on (YuE2 sings it an octave below the sheet; '-sung' sheets: off), Ins off (YuE2 "
                       "mostly plays a SheetSage2 Ins line as written). Turn Ins on for a song whose instruments sound an "
                       "octave below their line. Only the view and playback move: with a voice on, a note placed on a "
                       "row is saved an octave above that row. Each sheet remembers what you switch; double-click a "
                       "track header to toggle."))
        self.add(_grid((_button("Rewrite this voice +12", lambda: s.shift_voice_octave(s.current, 1),
                                "Move the edited voice up an octave in the text (written where it sounds -> YuE2 sheet octave)"),
                        _button("Rewrite this voice −12", lambda: s.shift_voice_octave(s.current, -1),
                                "Move the edited voice down an octave in the text (YuE2 sheet octave -> where it sounds)"))))
        self.add(_line())
        self.add(_section("Voices"))
        self.add(_note("SheetSage2 marks each melody note as sung (Vocal, track 0) or played (Ins, track 1). On an "
                       "instrumental the Vocal staff is only rests carrying the chord symbols. When a note lands in the "
                       "wrong voice, move or swap it here."))
        self.add(_grid((_button("Swap Vocal ↔ Ins", s.swap_voices), None),
                       (_button("Clear Vocal", lambda: s.clear_voice("Vocal")), _button("Clear Ins", lambda: s.clear_voice("Ins")))))
        self.finish()
        for signal in (s.selectionChanged, s.scoreChanged, s.viewChanged):
            signal.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        s = self.s
        notes = s.selected_notes()
        roll = s.roll
        voice = f"<span style='color:{'#8cc63f' if s.current == 'Vocal' else '#e3b341'}'><b>{s.current}</b></span>"
        if not notes:
            text = f"{voice} · {len(s.notes())} notes<br><span style='color:{C['dim']}'>No selection. Click a note, drag a box, or Ctrl+A.</span>"
        elif len(notes) == 1:
            n = notes[0]
            bar = S.bar_of_tick(roll, n["start"])
            beat = 1 + (n["start"] - roll["bar_starts"][bar]) / (4 * S.PPQ / roll["bar_meters"][bar][1])
            sounding = S.note_name(n["pitch"] + s.shift())
            written = f" (written {S.note_name(n['pitch'])})" if s.shift() else ""
            text = (f"{voice} · <b>{sounding}</b>{written}<br>bar {bar + 1}, beat {beat:g} · "
                    f"{n['duration'] / S.PPQ:g} beats · {s.seconds(n['duration']):.3f} s")
        else:
            a, b = min(n["start"] for n in notes), max(n["start"] + n["duration"] for n in notes)
            lo, hi = min(n["pitch"] for n in notes) + s.shift(), max(n["pitch"] for n in notes) + s.shift()
            text = (f"{voice} · <b>{len(notes)} notes</b><br>{S.note_name(lo)} – {S.note_name(hi)} · bars "
                    f"{S.bar_of_tick(roll, a) + 1}–{S.bar_of_tick(roll, max(a, b - 1)) + 1}")
        self.summary.setText(text)
        self.move.setText(f"Move selection to {s.other_voice()}")
        for v, box in self.octave_up.items():
            box.blockSignals(True)
            box.setChecked(s.octave_up[v])
            box.blockSignals(False)


class SheetPage(Page):
    def __init__(self, session):
        super().__init__("Sheet")
        s = self.s = session
        self.path = self.add(QLabel())
        self.path.setWordWrap(True)
        self.path.setProperty("role", "dim")
        self.summary = self.add(QLabel())
        self.summary.setWordWrap(True)
        self.add(_line())
        self.tempo = QSpinBox()
        self.tempo.setRange(1, 1000)
        self.tempo.setSuffix(" BPM")
        self.key = QComboBox()
        self.key.addItems(list(KEYS))
        self.add(_grid((QLabel("Tempo (Q:)"), self.tempo, _button("Set", lambda: s.set_tempo(self.tempo.value()))),
                       (QLabel("Key"), self.key, _button("Transpose", lambda: s.transpose_to(self.key.currentText()),
                                                         "Move every note, chord and key change to this key"))))
        self.add(_note("Q: is the sheet's integer tempo. To fit a recording that drifts, set the playback tempo under "
                       "Recordings instead; the sheet keeps its Q:."))
        self.add(_line())
        self.add(_section("Sections"))
        self.sections = self.add(QListWidget())
        self.sections.setMinimumHeight(180)
        self.sections.itemClicked.connect(self._jump)
        self.sections.itemDoubleClicked.connect(lambda _: self._rename())

        def act(label, fn, *extra):
            return lambda: self._with_section(lambda i: s.structure(label, fn, i, *extra))
        self.add(_grid((_button("Rename…", self._rename), _button("Duplicate", act("Duplicate section", S.duplicate_section))),
                       (_button("Move up", act("Move section", S.move_section, -1)), _button("Move down", act("Move section", S.move_section, 1))),
                       (_button("+ Bar at end", act("Add bar", S.add_bar)), _button("Merge up", act("Merge sections", S.merge_section))),
                       (_button("Remove", act("Remove section", S.remove_section)), None)))
        self.add(_note("Right-click the ruler for bars (insert, delete, time signature, key) and the section strip for "
                       "section actions; double-click the chord lane to add or edit a chord."))
        self.finish()
        s.scoreChanged.connect(self.refresh)
        s.fileChanged.connect(self.refresh)
        self.refresh()

    def _with_section(self, fn):
        row = self.sections.currentRow()
        if row >= 0:
            fn(row)
            self.sections.setCurrentRow(min(row, self.sections.count() - 1))

    def _jump(self, item):
        roll = self.s.roll
        self.s.seek(roll["bar_starts"][roll["sections"][self.sections.row(item)]["start"]], reveal=True)

    def _rename(self):
        row = self.sections.currentRow()
        if row < 0:
            return
        name, ok = QInputDialog.getText(self, "Rename section", "Name", text=self.s.roll["sections"][row]["name"])
        if ok and name.strip():
            self.s.structure("Rename section", S.rename_section, row, name)

    def refresh(self, *_):
        s, info = self.s, self.s.info
        self.path.setText(s.doc.path or "untitled (File ▸ Save As)")
        seconds = s.seconds(s.roll["total_ticks"])
        self.summary.setText(f"{info['bars']} bars · {int(seconds // 60)}:{seconds % 60:04.1f} at {s.bpm:g} BPM · "
                             f"L:{info['unit']} · voices: {' + '.join(info['voices'])}\n"
                             f"Vocal {len(s.notes('Vocal'))} notes · Ins {len(s.notes('Ins'))} notes · {len(s.roll['chords'])} chords")
        self.tempo.setValue(info["bpm"])
        self.key.setCurrentText(info["key"])
        row = self.sections.currentRow()
        self.sections.clear()
        for section in s.roll["sections"]:
            QListWidgetItem(f"{section['name']}   ·   bars {section['start'] + 1}–{section['start'] + section['bars']}", self.sections)
        self.sections.setCurrentRow(min(max(row, 0), self.sections.count() - 1))


class AudioPage(Page):
    importRequested = Signal()
    transcribeRequested = Signal()

    def __init__(self, session):
        super().__init__("Recordings")
        s = self.s = session
        self.list = self.add(QListWidget())
        self.list.setMaximumHeight(110)
        self.list.currentRowChanged.connect(self._picked)
        self.add(_grid((_button("Import…", self.importRequested.emit), _button("Remove", self._remove))))
        self.add(_line())
        self.add(_section("Alignment"))
        self.offset = QDoubleSpinBox()
        self.offset.setRange(-600, 600)
        self.offset.setDecimals(3)
        self.offset.setSingleStep(0.01)
        self.offset.setSuffix(" s")
        self.offset.setKeyboardTracking(False)
        self.offset.valueChanged.connect(lambda v: self.track and abs(v - self.track.offset) > 1e-6 and s.set_offset(self.track, v))
        self.add(_grid((QLabel("Bar 1 at"), self.offset),))
        nudges = QHBoxLayout()
        nudges.setSpacing(4)
        for ms in (-100, -10, 10, 100):
            button = _button(f"{ms:+d}", lambda _=False, m=ms: self.track and s.set_offset(self.track, self.track.offset + m / 1000),
                             f"Move the recording's bar 1 by {ms:+d} ms")
            button.setMinimumWidth(10)
            nudges.addWidget(button)
        nudges.addWidget(QLabel("ms"))
        self.add(nudges)
        self.tempo = QDoubleSpinBox()
        self.tempo.setRange(20, 400)
        self.tempo.setDecimals(3)
        self.tempo.setSingleStep(0.05)
        self.tempo.setSuffix(" BPM")
        self.tempo.setKeyboardTracking(False)
        self.tempo.valueChanged.connect(self._tempo)
        self.add(_grid((QLabel("Tempo"), self.tempo, _button("= Q:", lambda: s.set_option("tempo", None),
                                                              "Play at the sheet's own Q: again, one tempo throughout"))))
        self.warp = QLabel("")
        self.warp.setWordWrap(True)
        self.warp_off = _button("One tempo", lambda: s.set_warp(None),
                                "Drop the tempo map: the sheet's clock runs straight at the tempo above")
        self.add(_grid((self.warp, self.warp_off),))
        self.add(_button("Auto-align bar 1", lambda: self.track and s.estimate_alignment(self.track, False)))
        self.add(_button("Auto-align bar 1 + tempo", lambda: self.track and s.estimate_alignment(self.track, True)))
        self.add(_note("Drag the clip in the arrangement to align by hand (Shift = fine). Auto-align lays the sheet's "
                       "notes over the recording's pitch spectrogram (then its onsets, for the last few ms); the sheet is "
                       "never changed, only where the recording sits under it. The playback tempo stretches the sheet's "
                       "timeline to the recording (the saved Q: is unchanged); where the recording clearly leaves that "
                       "tempo for two bars or more, a tempo map bends the timeline there too.\n\n"
                       "Warp markers by hand (Alt+drag, or the W tool, on the clip or in the piano roll): grab the audio "
                       "under the pointer and drop it on the beat it belongs under; the bar lines either side stay put. "
                       "Alt+click pins a beat as it is; Alt+click on a marker removes it."))
        self.add(_line())
        self.add(_section("Under the notes"))
        self.mode = QComboBox()
        for label, value in (("Waveform on notes", "wave"), ("Pitch spectrogram", "spectro"), ("Both", "both"), ("Nothing", "off")):
            self.mode.addItem(label, value)
        self.mode.currentIndexChanged.connect(lambda _: s.set_overlay(mode=self.mode.currentData()))
        self.cmap = QComboBox()
        self.cmap.addItem("Grey", "grey")
        self.cmap.addItem("Heat", "heat")
        self.cmap.currentIndexChanged.connect(lambda _: s.set_overlay(cmap=self.cmap.currentData()))
        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(5, 100)
        self.opacity.valueChanged.connect(lambda v: s.set_overlay(opacity=v / 100))
        self.contrast = QSlider(Qt.Horizontal)
        self.contrast.setRange(0, 100)
        self.contrast.valueChanged.connect(lambda v: s.set_overlay(contrast=v / 100))
        self.add(_grid((QLabel("Show"), self.mode), (QLabel("Colours"), self.cmap), (QLabel("Opacity"), self.opacity),
                       (QLabel("Contrast"), self.contrast)))
        self.add(_note("Waveform: the recording drawn along each note, as Synthesizer V draws its voice. Pitch "
                       "spectrogram: what actually sounds, one row per piano key (bright streak = a held pitch), for "
                       "checking a transcribed note; colours / contrast apply to it."))
        self.add(_line())
        self.add(_section("Transcribe"))
        self.add(_button("SheetSage2-Refined → new sheet…", self.transcribeRequested.emit,
                         "Run the bundled SheetSage2-Refined on this recording and open the sheet it writes"))
        self.finish()
        self.track = None
        for signal in (s.tracksChanged, s.audioChanged, s.viewChanged, s.scoreChanged):
            signal.connect(self.refresh)
        self.refresh()

    def _tempo(self, value):
        s = self.s
        if abs(value - s.bpm) > 1e-6:
            s.set_option("tempo", None if abs(value - s.info["bpm"]) < 1e-6 else value)

    def _picked(self, row):
        tracks = self.s.audio_tracks()
        self.track = tracks[row] if 0 <= row < len(tracks) else None
        if self.track is not None and self.track.samples is not None and self.track is not self.s.overlay_track():
            self.s.set_overlay(source=self.track)
            self.s.tracksChanged.emit()
        self._fill()

    def _remove(self):
        if self.track is not None:
            self.s.remove_track(self.track)

    def refresh(self, *_):
        s = self.s
        tracks = s.audio_tracks()
        current = s.overlay_track() or (tracks[0] if tracks else None)
        self.list.blockSignals(True)
        self.list.clear()
        for t in tracks:
            QListWidgetItem(f"{t.name}  ({t.status if t.samples is None else f'{len(t.samples) / CFG.SAMPLE_RATE:.0f} s'})", self.list)
        self.track = current
        self.list.setCurrentRow(tracks.index(current) if current in tracks else -1)
        self.list.blockSignals(False)
        self._fill()

    def _fill(self):
        s = self.s
        for widget, value in ((self.offset, self.track.offset if self.track else 0.0), (self.tempo, s.bpm),
                              (self.opacity, int(s.overlay["opacity"] * 100)), (self.contrast, int(s.overlay["contrast"] * 100))):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)
        for combo, value in ((self.mode, s.overlay["mode"]), (self.cmap, s.overlay["cmap"])):
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(value)))
            combo.blockSignals(False)
        self.offset.setEnabled(self.track is not None)
        self.warp.setText(s.warp_summary() or "one tempo throughout")
        self.warp_off.setEnabled(bool(s.warp))


class ExportPage(Page):
    saveRequested = Signal()
    saveAsRequested = Signal()
    midiRequested = Signal(list, bool)
    bounceRequested = Signal()

    def __init__(self, session):
        super().__init__("Save & Export")
        self.s = session
        self.add(_grid((_button("Save  (Ctrl+S)", self.saveRequested.emit), _button("Save As…", self.saveAsRequested.emit))))
        self.add(_note("Only the bars you changed are rewritten; every other bar keeps its text byte for byte. The first "
                       "save of a file each session copies the original to SynthABC/state/backups."))
        self.add(_line())
        self.add(_section("MIDI"))
        self.vocal, self.ins = QCheckBox("Vocal"), QCheckBox("Ins")
        self.vocal.setChecked(True)
        self.heard = QCheckBox("At the pitch shown and played (−12 for a\nvoice shown 8va↓), not as written")
        self.heard.setChecked(True)
        for widget in (self.vocal, self.ins, self.heard):
            self.add(widget)
        self.add(_button("Export MIDI…", lambda: self.midiRequested.emit(
            [v for v, box in (("Vocal", self.vocal), ("Ins", self.ins)) if box.isChecked()], self.heard.isChecked())))
        self.add(_note("One voice -> a type-0 file Synthesizer V imports directly; both -> one track each."))
        self.add(_line())
        self.add(_section("Bounce"))
        self.add(_button("Render what you hear to WAV…", self.bounceRequested.emit,
                         "The synth voices and recordings as mixed now (mute / solo / volume / pan)"))
        self.finish()


class Inspector(QWidget):
    """The page stack plus the icon bar; clicking the open page's icon folds the panel away."""

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.s = session
        self.notes, self.sheet, self.audio, self.export = NotePage(session), SheetPage(session), AudioPage(session), ExportPage(session)
        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(300)
        bar = QWidget()
        bar.setFixedWidth(50)
        bar.setStyleSheet(f"background: {C['window']};")
        col = QVBoxLayout(bar)
        col.setContentsMargins(4, 8, 4, 8)
        col.setSpacing(6)
        logo = QToolButton()
        logo.setIcon(icons.icon("logo", "#8cc63f"))
        logo.setIconSize(QSize(30, 30))
        logo.setEnabled(True)
        logo.setToolTip("SynthABC")
        col.addWidget(logo)
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        self.buttons = []
        for index, (name, tip, page) in enumerate((("note", "Note properties", self.notes), ("sheet", "Sheet", self.sheet),
                                                   ("headphones", "Recordings", self.audio), ("export", "Save & export", self.export))):
            self.stack.addWidget(page)
            button = QToolButton()
            button.setIcon(icons.icon(name))
            button.setIconSize(QSize(26, 26))
            button.setFixedSize(42, 42)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda checked, i=index: self.show_page(i, checked))
            col.addWidget(button)
            self.buttons.append(button)
        col.addStretch(1)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.stack, 1)
        lay.addWidget(bar)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.show_page(2, True)

    def show_page(self, index, visible=True):
        for i, button in enumerate(self.buttons):
            button.setChecked(visible and i == index)
        self.stack.setVisible(visible)
        if visible:
            self.stack.setCurrentIndex(index)
