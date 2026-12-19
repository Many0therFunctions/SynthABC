"""Small dialogs: the chord picker, the SheetSage2-Refined transcription options and its log."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QVBoxLayout)

from ..abc_score import CHORD, QUALITIES

ROOTS = ("C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B")


class ChordDialog(QDialog):
    """Root + quality (+ slash bass) from the chord vocabulary the YuE2 sheet dialect accepts. -> .symbol or None."""

    def __init__(self, symbol=None, parent=None, where=""):
        super().__init__(parent)
        self.setWindowTitle("Chord" + (f" at {where}" if where else ""))
        self.symbol, self.removed = None, False
        form = QFormLayout(self)
        self.root, self.quality, self.bass = QComboBox(), QComboBox(), QComboBox()
        self.root.addItems(ROOTS)
        for q in QUALITIES:
            self.quality.addItem(q or "maj", q)
        self.bass.addItem("—", "")
        self.bass.addItems(ROOTS)
        if symbol:
            body, _, bass = symbol.partition("/")
            root = body[:2] if len(body) > 1 and body[1] in "#b" else body[:1]
            self.root.setCurrentText(root)
            self.quality.setCurrentIndex(max(0, self.quality.findData(body[len(root):])))
            if bass:
                self.bass.setCurrentText(bass)
        form.addRow("Root", self.root)
        form.addRow("Quality", self.quality)
        form.addRow("Bass", self.bass)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        if symbol:
            remove = buttons.addButton("Remove", QDialogButtonBox.DestructiveRole)
            remove.clicked.connect(self._remove)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _accept(self):
        bass = self.bass.currentText()
        symbol = self.root.currentText() + self.quality.currentData() + (f"/{bass}" if bass != "—" else "")
        if CHORD.fullmatch(symbol):
            self.symbol = symbol
            self.accept()

    def _remove(self):
        self.removed = True
        self.accept()


class TranscribeDialog(QDialog):
    """Options for the bundled SheetSage2-Refined transcriber (python -m synthabc.transcribe)."""

    def __init__(self, audio_path, parent=None):
        super().__init__(parent)
        from .. import config as C
        from .. import tokens

        self.setWindowTitle("Transcribe with SheetSage2-Refined")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{audio_path}</b>"))
        lay.addWidget(QLabel(f"Runs SynthABC's bundled SheetSage2-Refined on {C.device()} and opens the sheet it writes.\n"
                             f"The recording stays attached. Model: {C.refined_dir()}"))
        form = QFormLayout()
        self.cot = QComboBox()
        self.cot.addItem("full (melody + chords)", "full")
        self.cot.addItem("melody (notes only)", "melody")
        self.sung = QCheckBox("Leave the Vocal line in the octave it is sung (-sung sheet)")
        self.sidecar = QCheckBox("Write it as <song>.abc beside the recording (the sheet ai-toolkit and\n"
                                 "mint then use for that song; replaces one already there)")
        # a minted track's recording is always audio.flac: a sheet named after it only tells songs apart beside it
        self.sidecar.setChecked(tokens.track_folder(audio_path) is not None)
        form.addRow("Sheet", self.cot)
        form.addRow("", self.sung)
        form.addRow("Save to", QLabel(f"{C.sheets_dir()}/<song>.<mode>.ss2r[-sung].abc"))
        form.addRow("", self.sidecar)
        lay.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Transcribe")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)


class LogDialog(QDialog):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 420)
        lay = QVBoxLayout(self)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        font = QFont("monospace")
        font.setStyleHint(QFont.Monospace)
        self.text.setFont(font)
        lay.addWidget(self.text)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.hide)
        row.addWidget(close)
        lay.addLayout(row)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, False)

    def append(self, text):
        self.text.moveCursor(self.text.textCursor().MoveOperation.End)
        self.text.insertPlainText(text)
        self.text.ensureCursorVisible()
