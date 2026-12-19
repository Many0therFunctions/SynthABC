"""The bottom panel (where Synthesizer V keeps its Parameters): the sheet's ABC text. It follows every edit made in
the piano roll; typing here and pressing Apply (Ctrl+Enter) re-reads the whole sheet as one undoable edit. A sheet
that does not parse opens here with the reason, so it can be fixed and applied."""

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .theme import C
from .widgets import PanelHeader


class AbcHighlighter(QSyntaxHighlighter):
    RULES = ((r"^[A-Z]:.*$", "#7fb4d8", False), (r"^V:.*$", "#8cc63f", True), (r"^%.*$", "#8a8a8a", False),
             (r'"[^"]*"', "#e3b341", False), (r"\[K:[^\]]*\]", "#f0c060", True), (r"\|", "#6b6b6b", False))

    def __init__(self, document):
        super().__init__(document)
        self.rules = []
        for pattern, colour, bold in self.RULES:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(colour))
            if bold:
                fmt.setFontWeight(QFont.Bold)
            self.rules.append((QRegularExpression(pattern), fmt))

    def highlightBlock(self, text):
        for regex, fmt in self.rules:
            it = regex.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), fmt)


class AbcPanel(QWidget):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.s = session
        self.broken_path = None
        self._loading = False
        self.dirty = False
        self.header = PanelHeader("ABC Source")
        self.status = QLabel()
        self.status.setStyleSheet(f"color: {C['dim']}; background: transparent;")
        self.header.add(self.status)
        apply = QPushButton("Apply  (Ctrl+Enter)")
        apply.clicked.connect(self.apply)
        revert = QPushButton("Revert")
        revert.clicked.connect(self.revert)
        for button in (apply, revert):
            button.setFocusPolicy(Qt.NoFocus)
            self.header.add(button, right=True)
        self.text = QPlainTextEdit()
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFont("monospace")
        font.setStyleHint(QFont.Monospace)
        font.setPointSizeF(10)
        self.text.setFont(font)
        self.text.setStyleSheet("background: #232323; border: none;")
        self.highlighter = AbcHighlighter(self.text.document())
        self.text.textChanged.connect(self._edited)
        QShortcut(QKeySequence("Ctrl+Return"), self.text, self.apply)
        QShortcut(QKeySequence("Ctrl+Enter"), self.text, self.apply)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.text)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.header)
        outer.addWidget(body, 1)
        self.body = body
        self.header.toggled.connect(self._toggled)
        session.scoreChanged.connect(self.follow)
        session.brokenSheet.connect(self.show_broken)
        self.follow()
        self.header.set_open(False)

    def _toggled(self, open_):
        self.body.setVisible(open_)
        self.setMaximumHeight(16777215 if open_ else self.header.height())

    def _edited(self):
        if not self._loading:
            self.dirty = True
            self.status.setText("edited — Apply to use it, Revert to drop it")

    def _set(self, text):
        self._loading = True
        scroll = self.text.verticalScrollBar().value()
        self.text.setPlainText(text)
        self.text.verticalScrollBar().setValue(scroll)
        self._loading = False

    def follow(self, *_):
        if self.dirty:
            self.status.setText("the sheet changed while you were editing the text — Revert to reload it")
            return
        self.broken_path = None
        self._set(self.s.info["abc"])
        self.status.setText(self.s.info["summary"])

    def show_broken(self, path, text, error):
        self.broken_path = path
        self._set(text)
        self.dirty = True
        self.status.setText(f"<span style='color:#ff8a80'>{error}</span>")
        self.header.set_open(True)

    def apply(self):
        text = self.text.toPlainText()
        if self.broken_path:
            ok = self.s.open_sheet(self.broken_path, text=text)
        else:
            ok = self.s.apply_text(text)
        if ok:
            self.dirty, self.broken_path = False, None
            self.follow()

    def revert(self):
        self.dirty, self.broken_path = False, None
        self.follow()
