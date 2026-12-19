"""Small line icons painted with QPainter (no image files): icon(name) -> QIcon, grey normally, green when checked."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

NORMAL, ACTIVE, DISABLED = "#b4b4b4", "#8cc63f", "#5a5a5a"


def _draw(p: QPainter, name: str):
    """Draw `name` in a 24 x 24 box with the painter's current pen/brush colour."""
    pen = p.pen()
    fill = pen.color()
    path = QPainterPath()
    if name == "pointer":
        path.moveTo(7, 4); path.lineTo(7, 19); path.lineTo(11, 15.5); path.lineTo(13.8, 21); path.lineTo(16, 20)
        path.lineTo(13.4, 14.6); path.lineTo(18.5, 14.2); path.closeSubpath()
        p.setBrush(Qt.NoBrush); p.drawPath(path)
    elif name == "pencil":
        path.moveTo(5, 19); path.lineTo(6, 15); path.lineTo(16, 5); path.lineTo(19, 8); path.lineTo(9, 18); path.closeSubpath()
        p.drawPath(path); p.drawLine(QPointF(14, 7), QPointF(17, 10))
    elif name == "warp":                       # a warp marker: flag on a line, over a waveform pulled sideways
        p.setBrush(fill); p.setPen(Qt.NoPen)
        path.moveTo(8, 4); path.lineTo(16, 4); path.lineTo(12, 9); path.closeSubpath(); p.drawPath(path)
        p.setPen(pen); p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(12, 9), QPointF(12, 20))
        wave = QPainterPath(QPointF(4, 16)); wave.cubicTo(7, 10, 9, 20, 12, 15); wave.cubicTo(15, 10, 17, 19, 20, 14)
        p.drawPath(wave)
    elif name in ("play", "pause", "stop"):
        p.setBrush(fill); p.setPen(Qt.NoPen)
        if name == "play":
            path.moveTo(8, 5.5); path.lineTo(18.5, 12); path.lineTo(8, 18.5); path.closeSubpath(); p.drawPath(path)
        elif name == "pause":
            p.drawRect(QRectF(7, 6, 3.5, 12)); p.drawRect(QRectF(13.5, 6, 3.5, 12))
        else:
            p.drawRect(QRectF(7, 7, 10, 10))
    elif name in ("to_start", "to_end"):
        p.setBrush(fill); p.setPen(Qt.NoPen)
        if name == "to_start":
            p.drawRect(QRectF(6, 6.5, 2.2, 11)); path.moveTo(18, 6.5); path.lineTo(9.5, 12); path.lineTo(18, 17.5)
        else:
            p.drawRect(QRectF(15.8, 6.5, 2.2, 11)); path.moveTo(6, 6.5); path.lineTo(14.5, 12); path.lineTo(6, 17.5)
        path.closeSubpath(); p.drawPath(path)
    elif name == "loop":
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(5, 8, 14, 9), 3, 3)
        p.setBrush(fill); p.setPen(Qt.NoPen)
        path.moveTo(15, 5); path.lineTo(19, 8); path.lineTo(15, 11); path.closeSubpath(); p.drawPath(path)
    elif name == "metronome":
        path.moveTo(8, 20); path.lineTo(10.5, 5); path.lineTo(13.5, 5); path.lineTo(16, 20); path.closeSubpath()
        p.drawPath(path); p.drawLine(QPointF(12, 16), QPointF(17.5, 8))
    elif name == "ghost":
        p.setBrush(Qt.NoBrush); p.drawRoundedRect(QRectF(4, 6, 10, 5), 1.5, 1.5)
        p.setBrush(fill); p.drawRoundedRect(QRectF(10, 13, 10, 5), 1.5, 1.5)
    elif name == "follow":
        p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(12, 12), 7, 7)
        p.setBrush(fill); p.drawEllipse(QPointF(12, 12), 2.5, 2.5)
    elif name == "menu":
        for y in (7, 12, 17):
            p.drawLine(QPointF(5, y), QPointF(19, y))
    elif name in ("chevron_down", "chevron_right"):
        if name == "chevron_down":
            path.moveTo(7, 9.5); path.lineTo(12, 14.5); path.lineTo(17, 9.5)
        else:
            path.moveTo(9.5, 7); path.lineTo(14.5, 12); path.lineTo(9.5, 17)
        p.setBrush(Qt.NoBrush); p.drawPath(path)
    elif name == "voice":
        p.setBrush(fill); p.drawEllipse(QPointF(9, 8.5), 3.2, 3.2)
        path.moveTo(3.5, 19.5); path.cubicTo(3.5, 13.5, 14.5, 13.5, 14.5, 19.5); path.closeSubpath(); p.drawPath(path)
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(12, 5, 7, 8), -60 * 16, 120 * 16); p.drawArc(QRectF(13, 2.5, 9, 13), -60 * 16, 120 * 16)
    elif name == "headphones":
        p.setBrush(Qt.NoBrush); p.drawArc(QRectF(5, 5, 14, 14), 0, 180 * 16)
        p.setBrush(fill); p.drawRoundedRect(QRectF(4.5, 12, 4, 7), 1.5, 1.5); p.drawRoundedRect(QRectF(15.5, 12, 4, 7), 1.5, 1.5)
    elif name == "note":
        p.setBrush(fill); p.drawEllipse(QPointF(9, 17), 3.2, 2.6)
        p.drawLine(QPointF(12, 17), QPointF(12, 5)); p.drawLine(QPointF(12, 5), QPointF(17, 8))
    elif name == "sheet":
        p.setBrush(Qt.NoBrush); p.drawRoundedRect(QRectF(6, 4, 12, 16), 1.5, 1.5)
        for y in (8.5, 12, 15.5):
            p.drawLine(QPointF(8.5, y), QPointF(15.5, y))
    elif name in ("wave", "audio"):
        for i, h in enumerate((3, 7, 11, 6, 9, 4, 2)):
            x = 5 + i * 2.3
            p.drawLine(QPointF(x, 12 - h / 2), QPointF(x, 12 + h / 2))
    elif name == "spectro":
        p.setBrush(Qt.NoBrush); p.drawRect(QRectF(4.5, 5, 15, 14))
        for x, y in ((7, 15), (10, 13), (13, 10), (16, 9)):
            p.drawLine(QPointF(x, y), QPointF(x + 2, y))
    elif name == "export":
        p.setBrush(Qt.NoBrush); path.moveTo(9, 9); path.lineTo(6, 9); path.lineTo(6, 19); path.lineTo(18, 19); path.lineTo(18, 9)
        path.lineTo(15, 9); p.drawPath(path); p.drawLine(QPointF(12, 15), QPointF(12, 4))
        p.drawLine(QPointF(8.5, 7.5), QPointF(12, 4)); p.drawLine(QPointF(15.5, 7.5), QPointF(12, 4))
    elif name == "gear":
        p.setBrush(Qt.NoBrush)
        for i in range(8):
            a = i * math.pi / 4
            p.drawLine(QPointF(12 + 6 * math.cos(a), 12 + 6 * math.sin(a)), QPointF(12 + 8.5 * math.cos(a), 12 + 8.5 * math.sin(a)))
        p.drawEllipse(QPointF(12, 12), 6, 6); p.drawEllipse(QPointF(12, 12), 2.3, 2.3)
    elif name in ("plus", "minus"):
        p.drawLine(QPointF(6, 12), QPointF(18, 12))
        if name == "plus":
            p.drawLine(QPointF(12, 6), QPointF(12, 18))
    elif name == "logo":
        p.setBrush(Qt.NoBrush)
        for i, x in enumerate((5, 9.5, 14, 18.5)):
            p.drawLine(QPointF(x - 2, 19), QPointF(x + 1.5, 5 + (i % 2) * 3))
    elif name == "magic":
        p.drawLine(QPointF(5, 19), QPointF(15, 9))
        for a, b in (((16, 4), (16, 8)), ((14, 6), (18, 6)), ((19, 10), (19, 13)), ((17.5, 11.5), (20.5, 11.5))):
            p.drawLine(QPointF(*a), QPointF(*b))
    else:
        p.drawRect(QRectF(5, 5, 14, 14))


def pixmap(name: str, colour: str = NORMAL, size: int = 24, scale: float = 2.0) -> QPixmap:
    pm = QPixmap(int(size * scale), int(size * scale))
    pm.setDevicePixelRatio(scale)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 24, size / 24)
    pen = QPen(QColor(colour), 1.6)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(QColor(colour))
    _draw(p, name)
    p.end()
    return pm


def app_pixmap(size: int = 256) -> QPixmap:
    """The application icon: a dark tile with piano-roll notes over a waveform."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 64, size / 64)
    p.setPen(QPen(QColor("#151515"), 1))
    p.setBrush(QColor("#2b2b2b"))
    p.drawRoundedRect(QRectF(2, 2, 60, 60), 12, 12)
    wave = QPainterPath(QPointF(8, 44))
    for i in range(1, 49):
        x = 8 + i
        wave.lineTo(x, 44 - 5 * math.sin(i * 0.55) * math.sin(i * 0.09 + 0.3))
    p.setPen(QPen(QColor("#9a9a9a"), 1.3))
    p.setBrush(Qt.NoBrush)
    p.drawPath(wave)
    p.setPen(QPen(QColor("#4f7a24"), 0.8))
    p.setBrush(QColor(ACTIVE))
    for x, y, w in ((9, 30, 12), (23, 22, 9), (34, 26, 8), (44, 16, 11)):
        p.drawRoundedRect(QRectF(x, y, w, 5), 1.5, 1.5)
    p.end()
    return pm


_cache = {}


def icon(name: str, colour: str = NORMAL, active: str = ACTIVE) -> QIcon:
    key = (name, colour, active)
    if key not in _cache:
        ic = QIcon()
        ic.addPixmap(pixmap(name, colour), QIcon.Normal, QIcon.Off)
        ic.addPixmap(pixmap(name, active), QIcon.Normal, QIcon.On)
        ic.addPixmap(pixmap(name, DISABLED), QIcon.Disabled, QIcon.Off)
        _cache[key] = ic
    return _cache[key]
