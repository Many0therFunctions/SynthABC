"""The main window: Synthesizer V's layout (arrangement over piano roll, the ABC text where its Parameters panel
sits, the side panel with its icon bar on the right) and its menu bar (File, Edit, View, Modify, Auto-Process,
Project, Transport, Help). Menu actions call the Session; the panels follow its signals."""

from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QFileDialog, QInputDialog, QLabel, QMainWindow, QMenu, QMessageBox, QSplitter

from .. import audio as A
from .. import config as CFG
from .. import score as S
from .. import tokens as T
from ..abc_score import KEYS
from ..session import Session
from .abc_panel import AbcPanel
from .arrangement import ArrangementPanel
from .dialogs import LogDialog, TranscribeDialog
from .inspector import Inspector
from .piano_roll import PianoRollPanel

AUDIO_FILTER = "Audio (" + " ".join(f"*{e}" for e in CFG.AUDIO_EXTS) + ");;All files (*)"
SHEET_FILTER = f"ABC sheets and minted tracks (*.abc *.txt {T.TOKENS_FILE} result.json);;All files (*)"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.s = s = Session(self)
        self.setAcceptDrops(True)
        self.resize(1680, 1000)
        self.arrangement = ArrangementPanel(s)
        self.piano = PianoRollPanel(s)
        self.roll = self.piano.roll
        self.abc = AbcPanel(s)
        self.inspector = Inspector(s)
        self.log = None
        left = QSplitter(Qt.Vertical)
        left.addWidget(self.arrangement)
        left.addWidget(self.piano)
        left.addWidget(self.abc)
        left.setSizes([250, 650, 34])
        left.setStretchFactor(1, 1)
        left.setChildrenCollapsible(False)
        self.split = QSplitter(Qt.Horizontal)
        self.split.addWidget(left)
        self.split.addWidget(self.inspector)
        self.split.setSizes([1300, 380])
        self.split.setStretchFactor(0, 1)
        self.left = left
        self.setCentralWidget(self.split)
        self.status_text = QLabel()
        self.position = QLabel()
        self.statusBar().addWidget(self.status_text, 1)
        self.statusBar().addPermanentWidget(self.position)
        self._build_menus()
        self.roll.viewRangeChanged.connect(self.arrangement.set_view_range)
        self.arrangement.navigate.connect(self.roll.center_at)
        self.abc.header.toggled.connect(self._abc_toggled)
        self.arrangement.add_button.clicked.connect(self.import_audio)
        self.arrangement.track_menu_handler = self.track_menu
        self.piano.toolChanged.connect(lambda tool: setattr(self.arrangement.canvas, "warp_tool", tool == "warp"))
        self.inspector.audio.importRequested.connect(self.import_audio)
        self.inspector.audio.transcribeRequested.connect(self.transcribe)
        self.inspector.export.saveRequested.connect(self.save)
        self.inspector.export.saveAsRequested.connect(self.save_as)
        self.inspector.export.midiRequested.connect(self.export_midi)
        self.inspector.export.bounceRequested.connect(self.bounce)
        s.message.connect(self.show_message)
        s.fileChanged.connect(self.update_title)
        s.playheadChanged.connect(self.update_position)
        s.transcribeLog.connect(self._log)
        s.scoreChanged.connect(lambda _: self.update_position())
        s.sheetOpened.connect(lambda: QTimer.singleShot(0, self._initial_view))
        QTimer.singleShot(0, self._initial_view)
        ui = s.settings.data["ui"]
        try:
            if isinstance(ui.get("geometry"), str):
                self.restoreGeometry(QByteArray.fromBase64(ui["geometry"].encode()))
            if isinstance(ui.get("split"), list) and len(ui["split"]) == 2:
                self.split.setSizes([int(v) for v in ui["split"]])
        except (TypeError, ValueError):
            pass
        self.update_title()
        self.update_position()

    # ---- menus -------------------------------------------------------------------------------------------------
    def _action(self, menu, text, slot, shortcut=None, checkable=False, checked=False, tip=None):
        action = QAction(text, self)
        if shortcut:
            action.setShortcuts([QKeySequence(k) for k in (shortcut if isinstance(shortcut, (list, tuple)) else [shortcut])])
        action.setCheckable(checkable)
        if checkable:
            action.setChecked(checked)
            action.toggled.connect(slot)
        else:
            action.triggered.connect(lambda _=False: slot())
        if tip:
            action.setStatusTip(tip)
        menu.addAction(action)
        self.addAction(action)
        return action

    def _build_menus(self):
        s, roll = self.s, self.roll
        bar = self.menuBar()
        m = bar.addMenu("&File")
        self._action(m, "New sheet", self.new, "Ctrl+N")
        self._action(m, "Open sheet…", self.open, "Ctrl+O")
        self.recent = m.addMenu("Open recent")
        self.recent.aboutToShow.connect(self._fill_recent)
        self._action(m, "Save", self.save, "Ctrl+S")
        self._action(m, "Save as…", self.save_as, "Ctrl+Shift+S")
        self._action(m, "Revert to saved", self.revert)
        m.addSeparator()
        self._action(m, "Import audio…", self.import_audio, "Ctrl+I")
        m.addSeparator()
        self._action(m, "Export MIDI…", lambda: self.export_midi(["Vocal"], True), "Ctrl+E")
        self._action(m, "Render what you hear to WAV…", self.bounce, "Ctrl+Shift+E")
        m.addSeparator()
        self._action(m, "Quit", self.close, "Ctrl+Q")

        m = bar.addMenu("&Edit")
        self.undo_action = self._action(m, "Undo", s.undo, "Ctrl+Z")
        self.redo_action = self._action(m, "Redo", s.redo, ["Ctrl+Shift+Z", "Ctrl+Y"])
        m.addSeparator()
        self._action(m, "Cut", lambda: s.copy_selection(cut=True), "Ctrl+X")
        self._action(m, "Copy", s.copy_selection, "Ctrl+C")
        self._action(m, "Paste at playhead", s.paste, "Ctrl+V")
        self._action(m, "Duplicate", s.duplicate_selection, "Ctrl+D")
        self._action(m, "Delete", s.delete_selection, ["Delete", "Backspace"])
        m.addSeparator()
        self._action(m, "Select all notes of this voice", s.select_all, "Ctrl+A")
        self._action(m, "Deselect", lambda: s.select([]))
        m.addSeparator()
        self._action(m, "Select tool", lambda: self.piano.set_tool("select"), "V")
        self._action(m, "Pencil tool", lambda: self.piano.set_tool("pencil"), "B")
        self._action(m, "Warp tool (tempo-map markers)", lambda: self.piano.set_tool("warp"), "W")
        self._action(m, "Switch voice (Vocal / Ins)", lambda: s.set_current(s.other_voice()))

        m = bar.addMenu("&View")
        self._action(m, "Zoom in", lambda: roll.zoom_time(1.35), ["Ctrl+=", "Ctrl++"])
        self._action(m, "Zoom out", lambda: roll.zoom_time(1 / 1.35), "Ctrl+-")
        self._action(m, "Taller rows", lambda: roll.zoom_pitch(1.2), "Ctrl+Shift+=")
        self._action(m, "Shorter rows", lambda: roll.zoom_pitch(1 / 1.2), "Ctrl+Shift+-")
        self._action(m, "Fit the whole song", roll.fit_song, "Ctrl+0")
        self._action(m, "Zoom to selection", roll.zoom_to_selection, "Shift+Z")
        self._action(m, "Centre on the notes", roll.center_on_notes, "C")
        m.addSeparator()
        self.ghost_action = self._action(m, "Show the other voice", lambda v: s.set_option("ghost", v), "G", True, s.ghost)
        self.follow_action = self._action(m, "Follow the playhead", lambda v: s.set_option("follow", v), "F", True, s.follow)
        overlay = m.addMenu("Under the notes")
        for label, mode in (("Waveform on notes", "wave"), ("Pitch spectrogram", "spectro"), ("Both", "both"), ("Nothing", "off")):
            self._action(overlay, label, lambda m_=mode: s.set_overlay(mode=m_))
        self._action(m, "Cycle what is under the notes", self._cycle_overlay, "O")
        m.addSeparator()
        self._action(m, "Show the ABC text", lambda: self.abc.header.set_open(not self.abc.header.open), "F8")
        self._action(m, "Side panel: note properties", lambda: self.inspector.show_page(0), "F1")
        self._action(m, "Side panel: sheet", lambda: self.inspector.show_page(1), "F2")
        self._action(m, "Side panel: recordings", lambda: self.inspector.show_page(2), "F3")
        self._action(m, "Side panel: save & export", lambda: self.inspector.show_page(3), "F4")

        m = bar.addMenu("&Modify")
        self._action(m, "Quantize to snap", s.quantize_selection, "Q")
        self._action(m, "Legato (fill gaps)", s.legato_selection, "Ctrl+L")
        self._action(m, "Octave up", lambda: s.nudge(semitones=12))
        self._action(m, "Octave down", lambda: s.nudge(semitones=-12))
        self._action(m, "Move selection to the other voice", lambda: s.move_selection_to(s.other_voice()), "Ctrl+M")
        m.addSeparator()
        self._action(m, "Swap Vocal and Ins", s.swap_voices)
        self._action(m, "Clear Vocal", lambda: s.clear_voice("Vocal"))
        self._action(m, "Clear Ins", lambda: s.clear_voice("Ins"))
        self._action(m, "Remove all chords", lambda: s.edit(lambda d: d["roll"].__setitem__("chords", []), "Remove all chords", "chords"))
        m.addSeparator()
        for v in ("Vocal", "Ins"):
            self._action(m, f"Rewrite {v} line +12 (where it sounds → YuE2 sheet octave)", lambda voice=v: s.shift_voice_octave(voice, 1))
            self._action(m, f"Rewrite {v} line −12 (YuE2 sheet octave → where it sounds)", lambda voice=v: s.shift_voice_octave(voice, -1))

        m = bar.addMenu("&Auto-Process")
        self._action(m, "Transcribe the recording with SheetSage2-Refined…", self.transcribe)
        self._action(m, "Transcribe another audio file with SheetSage2-Refined…", lambda: self.transcribe(pick=True))
        m.addSeparator()
        self._action(m, "Auto-align recording: bar 1", lambda: self._align(False))
        self._action(m, "Auto-align recording: bar 1 + tempo", lambda: self._align(True))

        m = bar.addMenu("&Project")
        self._action(m, "Tempo (Q:)…", self.ask_tempo)
        self._action(m, "Transpose to key…", self.ask_transpose)
        self.octave_actions = {v: self._action(m, f"{v}: show and play an octave below what is written",
                                               lambda on, voice=v: s.set_octave_up(voice, on), None, True, s.octave_up[v])
                               for v in ("Vocal", "Ins")}
        self._action(m, "Toggle that for the voice being edited", lambda: s.set_octave_up(s.current, not s.octave_up[s.current]), "8")
        m.addSeparator()
        self._action(m, "Add a bar to the section under the playhead", lambda: s.structure(
            "Add bar", S.add_bar, S.section_of_bar(s.roll, S.bar_of_tick(s.roll, s.playhead))))
        self._action(m, "Insert a bar at the playhead", lambda: s.structure("Insert bar", S.insert_bar, S.bar_of_tick(s.roll, s.playhead)))
        self._action(m, "Delete the bar under the playhead", lambda: s.structure("Delete bar", S.delete_bar, S.bar_of_tick(s.roll, s.playhead)))

        m = bar.addMenu("&Transport")
        self._action(m, "Play / pause", s.toggle_play, "Space")
        self._action(m, "Stop", s.stop, ["Return", "Enter"])
        self._action(m, "To the start", lambda: s.seek(0, reveal=True), "Home")
        self._action(m, "To the end", lambda: s.seek(s.roll["total_ticks"], reveal=True), "End")
        self.loop_action = self._action(m, "Loop selection / section", lambda v: s.set_option("loop", v), "L", True, s.loop)
        self.metro_action = self._action(m, "Metronome", lambda v: s.set_option("metronome", v), "K", True, s.metronome)

        m = bar.addMenu("&Help")
        self._action(m, "Mouse && keys", self.show_help, "Shift+F1")
        self._action(m, "About SynthABC", lambda: QMessageBox.about(self, "SynthABC", ABOUT))
        s.viewChanged.connect(self._sync_actions)
        s.fileChanged.connect(self._sync_actions)

    def _sync_actions(self):
        s = self.s
        for action, value in ((self.ghost_action, s.ghost), (self.follow_action, s.follow), (self.loop_action, s.loop),
                              (self.metro_action, s.metronome), *((a, s.octave_up[v]) for v, a in self.octave_actions.items())):
            action.blockSignals(True)
            action.setChecked(value)
            action.blockSignals(False)
        self.undo_action.setText(f"Undo {s.doc.undo_stack[-1][1]}" if s.doc.undo_stack else "Undo")
        self.redo_action.setText(f"Redo {s.doc.redo_stack[-1][1]}" if s.doc.redo_stack else "Redo")
        self.undo_action.setEnabled(bool(s.doc.undo_stack))
        self.redo_action.setEnabled(bool(s.doc.redo_stack))

    def _fill_recent(self):
        self.recent.clear()
        for path in self.s.settings.data["recent"]:
            if isinstance(path, str):
                self.recent.addAction(path, lambda p=path: self.open(p))
        if not self.recent.actions():
            self.recent.addAction("(nothing yet)").setEnabled(False)

    def _cycle_overlay(self):
        modes = ["wave", "spectro", "both", "off"]
        self.s.set_overlay(mode=modes[(modes.index(self.s.overlay["mode"]) + 1) % len(modes)])

    # ---- files -------------------------------------------------------------------------------------------------
    def _last_dir(self, key):
        value = self.s.settings.data["ui"].get(key)
        return value if isinstance(value, str) and os.path.isdir(value) else os.path.expanduser("~")

    def _remember_dir(self, key, path):
        self.s.settings.data["ui"][key] = os.path.dirname(os.path.abspath(path))

    def confirm_discard(self):
        if not self.s.doc.dirty:
            return True
        answer = QMessageBox.question(self, "Unsaved changes", "Save the changes to this sheet first?",
                                      QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self.save()
        return answer == QMessageBox.Discard

    def new(self):
        if self.confirm_discard():
            self.s.new_sheet()

    def open(self, path=None):
        """A sheet file, or a minted track (its folder, or any file in it: abc_tokens.npy, audio.flac, result.json...)."""
        if not self.confirm_discard():
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Open ABC sheet or minted track", self._last_dir("sheet_dir"), SHEET_FILTER)
            if not path:
                return
        self._remember_dir("sheet_dir", path)
        folder = T.track_folder(path)
        if folder is None or path.lower().endswith(CFG.SHEET_EXTS) and os.path.isfile(path):
            self.s.open_sheet(path)
        else:
            self.open_track(folder)

    def open_track(self, folder):
        """A track folder's score.abc; without one, the sheet decoded from its abc_tokens.npy (the ids the AR saw), unsaved as
        score.abc there until Ctrl+S. A track minted without a sheet (cot off) has only its recording to transcribe."""
        score, ids = os.path.join(folder, T.SCORE_FILE), os.path.join(folder, T.TOKENS_FILE)
        if os.path.isfile(score):
            self.s.open_sheet(score)
            return
        try:
            abc = T.sheet_from_tokens(ids) if os.path.isfile(ids) else ""
        except T.TokensError as error:
            self.show_message(str(error), True)
            return
        if abc:
            self.s.open_sheet(score, text=abc)
            self.show_message(f"Sheet read from {T.TOKENS_FILE}; Ctrl+S writes it as {score}", False)
            return
        audio = A.find_audio(score)
        if not audio:
            self.show_message(f"{folder} has no sheet (minted without one) and no audio.flac.", True)
            return
        answer = QMessageBox.question(self, "No sheet in this track",
                                      f"This track was minted without a sheet (its {T.TOKENS_FILE} is empty).\n"
                                      f"Transcribe its recording with SheetSage2-Refined?")
        if answer == QMessageBox.Yes:
            self.transcribe(path=audio[0])

    def save(self):
        if not self.s.doc.path:
            return self.save_as()
        self.s.save()
        return True

    def save_as(self):
        start = self.s.doc.path or os.path.join(self._last_dir("sheet_dir"), "untitled.abc")
        path, _ = QFileDialog.getSaveFileName(self, "Save ABC sheet", start, SHEET_FILTER)
        if not path:
            return False
        self._remember_dir("sheet_dir", path)
        self.s.save(path)
        return True

    def revert(self):
        if self.s.doc.path and self.s.doc.dirty:
            if QMessageBox.question(self, "Revert", "Drop every change since the last save?") == QMessageBox.Yes:
                self.s.doc.saved_abc = self.s.info["abc"]
                self.s.open_sheet(self.s.doc.path)

    def import_audio(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import a recording", self._last_dir("audio_dir"), AUDIO_FILTER)
        if path:
            self._remember_dir("audio_dir", path)
            self.s.add_audio(path)
            self.inspector.show_page(2)

    def export_midi(self, voices, heard):
        if not voices:
            self.show_message("Choose at least one voice to export.", True)
            return
        base = os.path.splitext(self.s.doc.path or "untitled.abc")[0] + ("" if voices != ["Vocal"] else ".vocal") + ".mid"
        path, _ = QFileDialog.getSaveFileName(self, "Export MIDI", base, "MIDI (*.mid)")
        if path:
            self.s.export_midi(path, voices, heard)

    def bounce(self):
        base = os.path.splitext(self.s.doc.path or "untitled.abc")[0] + ".preview.wav"
        path, _ = QFileDialog.getSaveFileName(self, "Render to WAV", base, "WAV (*.wav)")
        if path:
            self.s.bounce(path)

    # ---- auto-process ------------------------------------------------------------------------------------------
    def transcribe(self, pick=False, path=None):
        """The shown recording (``pick``: ask for a file; ``path``: this one) through the bundled SheetSage2-Refined."""
        track = self.s.overlay_track()
        if path is None and track is not None and not pick:
            path = track.path
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Audio to transcribe", self._last_dir("audio_dir"), AUDIO_FILTER)
            if not path:
                return
        if not os.path.isfile(os.path.join(CFG.refined_dir(), "config.json")):
            self.show_message(f"No SheetSage2-Refined model folder at {CFG.refined_dir()}: put it there, or set [models] refined "
                              f"in {CFG.INI_FILE}.", True)
            return
        dialog = TranscribeDialog(path, self)
        if not dialog.exec() or not self.confirm_discard():
            return
        if self.log is None:
            self.log = LogDialog("SheetSage2-Refined", self)
        self.log.text.clear()
        self.log.show()
        self.s.transcribe(path, dialog.cot.currentData(), dialog.sung.isChecked(), dialog.sidecar.isChecked())

    def _log(self, text):
        if self.log is not None:
            self.log.append(text)

    def _align(self, tempo):
        track = self.s.overlay_track()
        if track is None:
            self.show_message("Import the recording first.", True)
            return
        self.s.estimate_alignment(track, tempo)

    def track_menu(self, track, pos, tick=None):
        s = self.s
        menu = QMenu(self)
        if track is not None and track.kind == "audio":
            menu.addSection(track.name)
            menu.addAction("Show under the notes", lambda: (s.set_overlay(source=track), s.tracksChanged.emit()))
            menu.addAction("Auto-align bar 1", lambda: s.estimate_alignment(track, False))
            menu.addAction("Auto-align bar 1 + tempo", lambda: s.estimate_alignment(track, True))
            if tick is not None:
                canvas = self.arrangement.canvas
                beat = canvas.beat_snap(tick)
                marker = s.marker_near(tick, canvas.axis.tick(8) - canvas.axis.tick(0))
                if marker is None:
                    menu.addAction(f"Pin the recording at {s.place_name(beat)} (warp marker)", lambda: s.set_marker(beat))
                else:
                    menu.addAction("Remove this warp marker", lambda: s.remove_marker(marker))
            if s.warp:
                menu.addAction("One tempo (remove all warp markers)", lambda: s.set_warp(None))
            menu.addAction("Transcribe with SheetSage2-Refined…", lambda: (s.set_overlay(source=track), self.transcribe()))
            menu.addAction("Remove this recording", lambda: s.remove_track(track))
            menu.addSeparator()
        elif track is not None:
            menu.addSection(track.voice)
            menu.addAction(f"Edit {track.voice}", lambda: s.set_current(track.voice))
            menu.addAction(f"Clear {track.voice}", lambda: s.clear_voice(track.voice))
            shown = menu.addAction("Show and play an octave below what is written",
                                   lambda on: s.set_octave_up(track.voice, on))
            shown.setCheckable(True)
            shown.setChecked(s.octave_up[track.voice])
            menu.addSeparator()
        menu.addAction("Import a recording…", self.import_audio)
        menu.addAction("Swap Vocal and Ins", s.swap_voices)
        menu.exec(pos)

    # ---- project dialogs ---------------------------------------------------------------------------------------
    def ask_tempo(self):
        bpm, ok = QInputDialog.getInt(self, "Tempo", "Q: (quarter notes per minute, written in the sheet)", self.s.info["bpm"], 1, 1000)
        if ok:
            self.s.set_tempo(bpm)

    def ask_transpose(self):
        keys = list(KEYS)
        key, ok = QInputDialog.getItem(self, "Transpose", "Move every note, chord and key change to", keys, keys.index(self.s.info["key"]), False)
        if ok:
            self.s.transpose_to(key)

    # ---- status ------------------------------------------------------------------------------------------------
    def show_message(self, text, error=False):
        self.status_text.setStyleSheet(f"color: {'#ff8a80' if error else '#a8a8a8'};")
        self.status_text.setText(text)
        if not error:
            QTimer.singleShot(12000, lambda t=text: self.status_text.text() == t and self.status_text.setText(""))

    def update_title(self):
        doc = self.s.doc
        name = os.path.basename(doc.path) if doc.path else "untitled"
        self.setWindowTitle(f"SynthABC - {name}{' *' if doc.dirty else ''}")

    def update_position(self):
        s = self.s
        roll = s.roll
        tick = s.playhead
        bar = S.bar_of_tick(roll, tick)
        beat = 1 + (tick - roll["bar_starts"][bar]) / (4 * S.PPQ / roll["bar_meters"][bar][1])
        sec = s.seconds(tick)
        self.position.setText(f"bar {bar + 1} · beat {beat:.2f}   {int(sec // 60)}:{sec % 60:06.3f}   snap 1/{4 * S.PPQ // s.snap}")

    def _abc_toggled(self, open_):
        """Opening the ABC panel gives it room taken from the piano roll; closing hands it back."""
        sizes = self.left.sizes()
        if open_ and sizes[2] < 200:
            take = min(300 - sizes[2], max(0, sizes[1] - 250))
            sizes[1], sizes[2] = sizes[1] - take, sizes[2] + take
            self.left.setSizes(sizes)

    def _initial_view(self):
        self.roll.fit_song()
        self.roll.zoom_time(2.5, self.roll.grid().left())
        self.roll.center_on_notes()
        self.arrangement.fit()

    def show_help(self):
        QMessageBox.information(self, "Mouse & keys", HELP)

    # ---- window ------------------------------------------------------------------------------------------------
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith(CFG.AUDIO_EXTS):
                self.s.add_audio(path)
            elif path.lower().endswith(CFG.SHEET_EXTS) or T.track_folder(path):     # a sheet, or a minted track's folder / file
                self.open(path)

    def closeEvent(self, event):
        if not self.confirm_discard():
            event.ignore()
            return
        ui = self.s.settings.data["ui"]
        ui["geometry"] = bytes(self.saveGeometry().toBase64()).decode()
        ui["split"] = self.split.sizes()
        self.s.shutdown()
        event.accept()


ABOUT = ("<b>SynthABC</b> — a Synthesizer V-style editor for the two-voice ABC sheets that YuE2, SheetSage2 and "
         "SheetSage2-Refined write.<br><br>The score model (parsing, minimal rewriting, transposition, structure edits) "
         "is adapted from ComfyUI-FL-YuE2 (Apache-2.0). Look and feel after Synthesizer V Studio; no code from it.")

HELP = """Piano roll
  Wheel: scroll up / down      Shift+wheel: left / right
  Ctrl+wheel: zoom time       Ctrl+Shift+wheel: taller / shorter rows
  Middle-drag: pan            Click the ruler: move the playhead (drag to scrub)

Notes (Select tool, V)
  Click: select · Shift+click: add · Ctrl+click: toggle · drag empty space: box select
  Drag a note: move (snapped) · drag its left / right edge: resize · double-click empty space: new note
  Arrows: move by the snap / a semitone · Shift+Up/Down: octave · Ctrl+Left/Right: shorten / lengthen
  Delete, Ctrl+C / X / V (paste at the playhead), Ctrl+D duplicate, Q quantize, Ctrl+M move to the other voice
Pencil tool (B): drag to draw a note of that length · right-click deletes
A voice holds one note at a time: a note you place trims whatever it overlaps.
Warp tool (W), or Alt in any tool, here or on the recording's clip: drag the audio under the pointer onto the beat it
  belongs under (a warp marker; Shift: no snap) · click: pin a beat as it is · click on a marker: remove it

Tab: switch Vocal / Ins (or click the corner, or the track)   G: show the other voice   O: what is under the notes
Chord lane: double-click to add / edit, drag to move, right-click for more
Ruler: right-click for bars (insert, delete, time signature, key from here, new section)
Section strip: click to jump, double-click to rename, right-click for section actions

Space play / pause · Enter stop · Home / End · L loop · K metronome · Ctrl+S save · Ctrl+Z / Ctrl+Shift+Z"""
