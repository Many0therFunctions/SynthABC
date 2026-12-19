"""Small widgets shared by the panels: the rotary knob, the collapsible panel title bar, tool buttons."""

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

from . import icons
from .theme import C


def tool_button(icon_name, tip, slot=None, checkable=False, checked=False, size=26):
    button = QToolButton()
    button.setIcon(icons.icon(icon_name))
    button.setIconSize(QSize(size - 6, size - 6))
    button.setFixedSize(size, size)
    button.setToolTip(tip)
    button.setCheckable(checkable)
    button.setChecked(checked)
    button.setFocusPolicy(Qt.NoFocus)
    if slot:
        (button.toggled if checkable else button.clicked).connect(slot)
    return button


class Knob(QWidget):
    """A small rotary knob like the track mixer's: drag up/down (Shift = fine), wheel, double-click resets."""

    valueChanged = Signal(float)
    released = Signal()

    def __init__(self, minimum, maximum, default, fmt, parent=None):
        super().__init__(parent)
        self.minimum, self.maximum, self.default, self.fmt = minimum, maximum, default, fmt
        self.value = default
        self.setFixedSize(26, 26)
        self.setCursor(Qt.SizeVerCursor)
        self._drag = None
        self._update_tip()

    def set_value(self, value, emit=False):
        value = max(self.minimum, min(self.maximum, value))
        if value != self.value:
            self.value = value
            self._update_tip()
            self.update()
            if emit:
                self.valueChanged.emit(value)

    def _update_tip(self):
        self.setToolTip(self.fmt(self.value))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(3, 3, 20, 20)
        p.setPen(QPen(QColor("#151515"), 1))
        p.setBrush(QColor("#1b1b1b"))
        p.drawEllipse(r)
        frac = (self.value - self.minimum) / (self.maximum - self.minimum)
        angle = math.radians(-135 + 270 * frac)
        c = r.center()
        p.setPen(QPen(QColor("#f2f2f2"), 2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(c, QPointF(c.x() + 7.5 * math.sin(angle), c.y() - 7.5 * math.cos(angle)))

    def mousePressEvent(self, event):
        self._drag = (event.position().y(), self.value)

    def mouseMoveEvent(self, event):
        if self._drag:
            y, start = self._drag
            scale = 0.002 if event.modifiers() & Qt.ShiftModifier else 0.01
            self.set_value(start + (y - event.position().y()) * scale * (self.maximum - self.minimum), emit=True)

    def mouseReleaseEvent(self, _):
        if self._drag:
            self._drag = None
            self.released.emit()

    def mouseDoubleClickEvent(self, _):
        self.set_value(self.default, emit=True)
        self.released.emit()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        self.set_value(self.value + steps * 0.05 * (self.maximum - self.minimum), emit=True)
        self.released.emit()


class SmallToggle(QToolButton):
    """The M / S buttons: a letter in a small square, filled with `on` colour when checked."""

    def __init__(self, text, on, tip):
        super().__init__()
        self.setText(text)
        self.setCheckable(True)
        self.setFixedSize(QSize(18, 18))
        self.setToolTip(tip)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet(f"QToolButton {{ background: #3e3e3e; border: 1px solid #1e1e1e; border-radius: 1px; font-size: 10px;"
                           f" color: #cfcfcf; padding: 0; }} QToolButton:checked {{ background: {on}; color: #111; }}")


class PanelHeader(QWidget):
    """'v Title' bar on top of a panel, with room for tools on the right. Clicking the title collapses the panel."""

    toggled = Signal(bool)

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setFixedHeight(32)
        self.setAutoFillBackground(True)
        self.setStyleSheet(f"background: {C['header']};")
        self.open = True
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 0, 8, 0)
        lay.setSpacing(4)
        self.chevron = QToolButton()
        self.chevron.setIcon(icons.icon("chevron_down"))
        self.chevron.setFocusPolicy(Qt.NoFocus)
        self.chevron.clicked.connect(lambda: self.set_open(not self.open))
        self.label = QLabel(title)
        self.label.setStyleSheet("font-size: 14px; font-weight: 600; color: #eeeeee; background: transparent; padding-right: 10px;")
        self.label.mousePressEvent = lambda _: self.set_open(not self.open)
        lay.addWidget(self.chevron)
        lay.addWidget(self.label)
        self.tools = QHBoxLayout()
        self.tools.setSpacing(2)
        lay.addLayout(self.tools)
        lay.addStretch(1)
        self.right = QHBoxLayout()
        self.right.setSpacing(2)
        lay.addLayout(self.right)

    def set_open(self, value):
        self.open = value
        self.chevron.setIcon(icons.icon("chevron_down" if value else "chevron_right"))
        self.toggled.emit(value)

    def add(self, widget, right=False):
        (self.right if right else self.tools).addWidget(widget)
        return widget

    def gap(self, width=10):
        spacer = QWidget()
        spacer.setFixedWidth(width)
        spacer.setStyleSheet("background: transparent;")
        self.tools.addWidget(spacer)


def dim_label(text):
    label = QLabel(text)
    label.setProperty("role", "dim")
    label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
    return label
