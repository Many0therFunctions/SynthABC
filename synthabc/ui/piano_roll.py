"""The piano roll: keyboard on the left, ruler / sections / chords on top, and the note grid with the recording's
pitch spectrogram (or its waveform, drawn on the notes) underneath.

Navigation: wheel scrolls up/down, Shift+wheel left/right, Ctrl+wheel zooms time, Ctrl+Shift+wheel zooms pitch,
middle-drag pans. Notes are edited in written pitch; rows show the sounding pitch (a YuE2-octave Vocal line one
octave down), so the notes sit on the recording."""

from __future__ import annotations

import bisect
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QButtonGroup, QComboBox, QInputDialog, QMenu, QScrollBar, QVBoxLayout, QWidget

from .. import config as CFG
from .. import score as S
from ..abc_score import KEYS
from ..audio import SPECTRO_RANGE_DB
from . import icons
from .dialogs import ChordDialog
from .theme import TRACK_COLORS, color
from .timeline import Axis, WarpDrag, paint_grid, paint_markers, paint_playhead, paint_ruler, paint_sections
from .widgets import PanelHeader, dim_label, tool_button

KEYS_W = 66
KEY_LABEL_MIN_ROW = 10          # row height (px) from which every key is labelled; below it only the Cs
RULER_H, SECTION_H, CHORD_H = 22, 18, 20
TOP = RULER_H + SECTION_H + CHORD_H
SB = 11
EDGE = 6
BLACK = {1, 3, 6, 8, 10}
TILE = 2048


def _lut(contrast, cmap):
    """Spectrogram byte (dB under its frame's loudest pitch, audio.SPECTRO_RANGE_DB) -> premultiplied BGRA. Contrast
    narrows the shown window from the whole range (0) to the top 6 dB (1)."""
    rel = -SPECTRO_RANGE_DB + SPECTRO_RANGE_DB * np.arange(256) / 255.0
    window = 6.0 + (SPECTRO_RANGE_DB - 6.0) * (1.0 - contrast)
    a = np.clip((rel + window) / window, 0, 1) ** 1.2
    a[0] = 0.0
    if cmap == "heat":
        stops = np.array([[0.0, 30, 10, 80], [0.35, 140, 30, 140], [0.7, 240, 120, 40], [1.0, 255, 240, 160]])
        rgb = np.stack([np.interp(a, stops[:, 0], stops[:, i]) for i in (1, 2, 3)], axis=1)
    else:
        rgb = np.full((256, 3), 225.0)
    alpha = a * 255
    bgra = np.stack([rgb[:, 2] * a, rgb[:, 1] * a, rgb[:, 0] * a, alpha], axis=1)
    return np.clip(bgra, 0, 255).astype(np.uint8)


class PianoRoll(QWidget):
    viewRangeChanged = Signal(float, float)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.s = session
        self.axis = Axis(ppq=110.0, left=KEYS_W)
        self.row_h = 18.0
        self.y0 = (127 - 79) * self.row_h
        self.tool = "select"
        self.drag = None
        self.preview, self.hidden = None, set()
        self.marquee = None
        self.hover_pitch = None
        self.chord_drag = None
        self._tiles, self._tiles_key = [], None
        self._last_playhead_x = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setMinimumHeight(200)
        self.hbar = QScrollBar(Qt.Horizontal, self)
        self.vbar = QScrollBar(Qt.Vertical, self)
        self.hbar.valueChanged.connect(self._hscrolled)
        self.vbar.valueChanged.connect(self._vscrolled)
        s = session
        s.scoreChanged.connect(self._score_changed)
        for signal in (s.selectionChanged, s.viewChanged, s.tracksChanged):
            signal.connect(self.update)
        s.audioChanged.connect(self._audio_changed)
        s.playheadChanged.connect(self._playhead_moved)
        s.revealRequested.connect(self.reveal)

    # ---- geometry ----------------------------------------------------------------------------------------------
    def grid(self):
        return QRectF(KEYS_W, TOP, max(1, self.width() - KEYS_W - SB), max(1, self.height() - TOP - SB))

    def y_of(self, pitch):
        """Screen y of the top of a (sounding, possibly fractional) pitch row."""
        return TOP + (127 - pitch) * self.row_h - self.y0

    def pitch_at(self, y):
        return 127 - math.floor((y - TOP + self.y0) / self.row_h)

    def note_rect(self, note, voice=None):
        voice = voice or self.s.current
        x = self.axis.x(note["start"])
        return QRectF(x, self.y_of(note["pitch"] + self.s.shift(voice)) + 1, max(2.0, self.axis.width(note["duration"])), self.row_h - 2)

    def visible_ticks(self, rect=None):
        g = self.grid() if rect is None else rect
        return self.axis.tick(g.left()), self.axis.tick(g.right())

    def resizeEvent(self, _):
        self.hbar.setGeometry(KEYS_W, self.height() - SB, self.width() - KEYS_W - SB, SB)
        self.vbar.setGeometry(self.width() - SB, TOP, SB, self.height() - TOP - SB)
        self._sync_bars()

    def _sync_bars(self):
        g = self.grid()
        content_w = self.axis.width(self.s.roll["total_ticks"]) + g.width() * 0.3
        content_h = 128 * self.row_h
        self.axis.x0 = max(0.0, min(self.axis.x0, content_w - g.width()))
        self.y0 = max(0.0, min(self.y0, content_h - g.height()))
        for bar, maximum, value, page in ((self.hbar, content_w - g.width(), self.axis.x0, g.width()),
                                          (self.vbar, content_h - g.height(), self.y0, g.height())):
            bar.blockSignals(True)
            bar.setRange(0, int(max(0, maximum)))
            bar.setPageStep(int(page))
            bar.setSingleStep(int(max(1, page / 20)))
            bar.setValue(int(value))
            bar.blockSignals(False)
        self.viewRangeChanged.emit(*self.visible_ticks())

    def _hscrolled(self, value):
        self.axis.x0 = float(value)
        self.viewRangeChanged.emit(*self.visible_ticks())
        self.update()

    def _vscrolled(self, value):
        self.y0 = float(value)
        self.update()

    def scroll_to(self, x0=None, y0=None):
        if x0 is not None:
            self.axis.x0 = max(0.0, x0)
        if y0 is not None:
            self.y0 = max(0.0, y0)
        self._sync_bars()
        self.update()

    # ---- view commands -----------------------------------------------------------------------------------------
    def zoom_time(self, factor, anchor_x=None):
        g = self.grid()
        self.axis.zoom(factor, g.center().x() if anchor_x is None else anchor_x)
        self._sync_bars()
        self.update()

    def zoom_pitch(self, factor, anchor_y=None):
        g = self.grid()
        anchor_y = g.center().y() if anchor_y is None else anchor_y
        pitch = 127 - (anchor_y - TOP + self.y0) / self.row_h
        self.row_h = max(6.0, min(48.0, self.row_h * factor))
        self.y0 = (127 - pitch) * self.row_h - (anchor_y - TOP)
        self._sync_bars()
        self.update()

    def fit_song(self):
        self.axis.show(0, self.s.roll["total_ticks"], self.grid().width())
        self._sync_bars()
        self.update()

    def reveal(self, tick, center=False):
        g = self.grid()
        x = self.axis.x(tick)
        if center or not g.left() + 20 <= x <= g.right() - 20:
            self.scroll_to(x0=self.axis.x0 + x - g.left() - (g.width() / 2 if center else g.width() * 0.1))

    def center_at(self, tick, pitch=None):
        """Put `tick` in the middle of the view; a sounding `pitch` that is off screen is brought to the middle too.
        The arrangement calls this when you click or drag in its lanes."""
        g = self.grid()
        y0 = None
        if pitch is not None and not g.top() + 2 * self.row_h <= self.y_of(pitch) <= g.bottom() - 3 * self.row_h:
            y0 = (127 - pitch) * self.row_h - (g.height() - self.row_h) / 2
        self.scroll_to(x0=self.axis.x0 + self.axis.x(tick) - g.center().x(), y0=y0)

    def center_on_notes(self):
        """Scroll so the current voice's notes (or both voices') fill the view vertically."""
        s = self.s
        pitches = [n["pitch"] + s.shift() for n in s.notes()] or [n["pitch"] + s.shift(v) for v in ("Vocal", "Ins") for n in s.notes(v)]
        g = self.grid()
        middle = (min(pitches) + max(pitches)) / 2 if pitches else 66
        self.scroll_to(y0=(127 - middle) * self.row_h - g.height() / 2)

    def zoom_to_selection(self):
        notes = self.s.selected_notes()
        if notes:
            self.axis.show(min(n["start"] for n in notes), max(n["start"] + n["duration"] for n in notes), self.grid().width())
            self._sync_bars()
            self.update()

    # ---- session events ----------------------------------------------------------------------------------------
    def _score_changed(self, scope):
        self._sync_bars()
        self.update()

    def _audio_changed(self):
        self.update()          # the tiles rebuild themselves only when the spectrogram image itself changed

    def _playhead_moved(self):
        s = self.s
        x = self.axis.x(s.playhead)
        g = self.grid()
        if s.engine.playing and s.follow and not self.drag and (x > g.right() - 8 or x < g.left()):
            self.scroll_to(x0=self.axis.x0 + x - g.left() - g.width() * 0.08)
            return
        old = self._last_playhead_x
        self._last_playhead_x = x
        for px in (old, x):
            if px is not None:
                self.update(int(px) - 7, 0, 15, self.height())

    # ---- painting ----------------------------------------------------------------------------------------------
    def paintEvent(self, event):
        p = QPainter(self)
        s = self.s
        dirty = QRectF(event.rect())
        g = self.grid()
        p.fillRect(dirty, color("window"))
        area = g.intersected(dirty)
        if not area.isEmpty():
            p.save()
            p.setClipRect(area)
            self._paint_rows(p, area)
            mode = s.overlay["mode"]
            if mode in ("spectro", "both"):
                self._paint_spectrogram(p, area)
            paint_grid(p, area, self.axis, s, s.snap)
            if s.ghost:
                self._paint_notes(p, area, s.other_voice(), ghost=True)
            if mode in ("wave", "both"):
                self._paint_waveforms(p, area)
            if s.overlay_track() is not None:
                active = self.drag["warp"].at if self.drag and self.drag["mode"] == "warp" else None
                paint_markers(p, area, self.axis, s, flags=False, alpha=110, active=active)
            self._paint_notes(p, area, s.current)
            if self.marquee is not None:
                p.setPen(QPen(color("marquee"), 1, Qt.DashLine))
                p.setBrush(color("marquee", 40))
                p.drawRect(self.marquee)
            paint_playhead(p, area, self.axis, s.playhead)
            p.restore()
        header = QRectF(KEYS_W, 0, g.width(), TOP)
        if header.intersects(dirty):
            p.save()
            p.setClipRect(header)
            paint_ruler(p, QRectF(KEYS_W, 0, g.width(), RULER_H), self.axis, s)
            paint_sections(p, QRectF(KEYS_W, RULER_H, g.width(), SECTION_H), self.axis, s)
            self._paint_chords(p, QRectF(KEYS_W, RULER_H + SECTION_H, g.width(), CHORD_H))
            paint_playhead(p, QRectF(KEYS_W, 0, g.width(), TOP), self.axis, s.playhead, handle=True)
            p.restore()
        keys = QRectF(0, TOP, KEYS_W, g.height())
        if keys.intersects(dirty):
            p.save()
            p.setClipRect(keys)
            self._paint_keyboard(p, keys)
            p.restore()
        self._paint_corner(p, QRectF(0, 0, KEYS_W, TOP))
        p.fillRect(QRectF(self.width() - SB, self.height() - SB, SB, SB), color("window"))
        p.fillRect(QRectF(0, self.height() - SB, KEYS_W, SB), color("window"))

    def _paint_rows(self, p, area):
        top, bottom = self.pitch_at(area.top()), self.pitch_at(area.bottom())
        for pitch in range(max(0, bottom), min(127, top) + 1):
            y = self.y_of(pitch)
            p.fillRect(QRectF(area.left(), y, area.width(), self.row_h), color("row_black" if pitch % 12 in BLACK else "row_white"))
            if pitch % 12 in (0, 5):          # the white-white boundaries B|C and E|F
                p.setPen(QPen(color("row_c" if pitch % 12 == 0 else "line_snap"), 1))
                p.drawLine(QPointF(area.left(), y + self.row_h - 0.5), QPointF(area.right(), y + self.row_h - 0.5))
            if pitch == self.hover_pitch:
                p.fillRect(QRectF(area.left(), y, area.width(), self.row_h), color("#ffffff", 9))

    def _ensure_tiles(self, track):
        image, hop = track.spectro
        key = (id(image), self.s.overlay["contrast"], self.s.overlay["cmap"])
        if key == self._tiles_key:
            return
        lut = _lut(self.s.overlay["contrast"], self.s.overlay["cmap"])
        flipped = image[::-1]
        self._tiles = []
        for a in range(0, flipped.shape[1], TILE):
            block = np.ascontiguousarray(lut[flipped[:, a:a + TILE]])
            h, w = block.shape[:2]
            self._tiles.append((a, QImage(block.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()))
        self._tiles_key = key

    def _paint_spectrogram(self, p, area):
        s = self.s
        track = s.overlay_track()
        if track is None or track.spectro is None:
            return
        self._ensure_tiles(track)
        image, hop = track.spectro
        rows = image.shape[0]
        per = CFG.SPECTRO_BINS_PER_SEMITONE
        top_midi = CFG.SPECTRO_LOW + (rows - 1) / per
        y_top = self.y_of(top_midi) + self.row_h / 2 - self.row_h / (2 * per)
        height = rows * self.row_h / per
        t0, t1 = self.visible_ticks(area)
        f0 = max(0, int((s.seconds(t0) + track.offset) / hop) - 1)
        f1 = int((s.seconds(t1) + track.offset) / hop) + 2

        def frame_x(frame):
            return self.axis.x(s.tick_at((frame - 0.5) * hop - track.offset))

        # frames -> x is linear only between warp markers: a tile is drawn in pieces cut at the markers' frames
        cuts = sorted((s.seconds(t) + track.offset) / hop + 0.5 for t, _ in s.warp) if s.warp else []
        p.save()
        p.setOpacity(s.overlay["opacity"])
        p.setRenderHint(QPainter.SmoothPixmapTransform, self.axis.ppq < 400)
        for a, tile in self._tiles:
            fa, fb = max(f0, a), min(f1, a + tile.width())
            if fb <= fa:
                continue
            edges = [fa] + [c for c in cuts if fa + 1 < c < fb - 1] + [fb]
            for lo, hi in zip(edges, edges[1:]):
                target = QRectF(frame_x(lo), y_top, frame_x(hi) - frame_x(lo), height)
                p.drawImage(target, tile, QRectF(lo - a, 0, hi - lo, rows))
        p.restore()

    def _paint_waveforms(self, p, area):
        """The recording's waveform drawn along each note, the way Synthesizer V draws its rendered voice."""
        s = self.s
        track = s.overlay_track()
        if track is None or track.peaks is None:
            return
        t0, t1 = self.visible_ticks(area)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(200, 200, 200, 95))
        scale = self.row_h * 1.4 / track.peaks.norm
        for _, note in self._visible(s.current, t0, t1):
            r = self.note_rect(note)
            x0, x1 = max(r.left(), area.left()), min(r.right(), area.right())
            if x1 - x0 < 2:
                continue
            step = 2.0
            count = int((x1 - x0) / step) + 1
            xs = x0 + np.arange(count) * step
            mins, maxs = track.peaks.columns((s.seconds(self.axis.tick(np.append(xs, x0 + count * step))) + track.offset) * CFG.SAMPLE_RATE)
            cy = r.center().y()
            path = QPainterPath(QPointF(xs[0], cy - maxs[0] * scale))
            for x, v in zip(xs[1:], maxs[1:]):
                path.lineTo(x, cy - v * scale)
            for x, v in zip(xs[::-1], mins[::-1]):
                path.lineTo(x, cy - v * scale)
            path.closeSubpath()
            p.drawPath(path)

    def _visible(self, voice, t0, t1):
        """-> [(index, note)] of `voice` overlapping ticks [t0, t1] (a voice is monophonic, so only one note that
        starts before t0 can reach into the range)."""
        notes = self.s.notes(voice)
        starts = [n["start"] for n in notes]
        i = max(0, bisect.bisect_left(starts, t0) - 1)
        out = []
        while i < len(notes) and notes[i]["start"] < t1:
            if notes[i]["start"] + notes[i]["duration"] > t0:
                out.append((i, notes[i]))
            i += 1
        return out

    def _paint_notes(self, p, area, voice, ghost=False):
        s = self.s
        t0, t1 = self.visible_ticks(area)
        base = QColor(TRACK_COLORS[voice])
        font = QFont(p.font())
        font.setPointSizeF(max(6.5, min(9.0, self.row_h * 0.5)))
        p.setFont(font)
        if ghost:
            fill = QColor(base)
            fill.setAlpha(55)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            for _, note in self._visible(voice, t0, t1):
                p.drawRoundedRect(self.note_rect(note, voice), 2, 2)
            return
        dark = base.darker(170)
        light = base.lighter(135)
        items = [(i, n) for i, n in self._visible(voice, t0, t1) if i not in self.hidden]
        for i, note in items:
            self._paint_note(p, note, base, dark, i in s.selection)
        if self.preview:
            for note in self.preview:
                self._paint_note(p, note, light, dark, True)

    def _paint_note(self, p, note, fill, edge, selected):
        r = self.note_rect(note)
        p.setPen(QPen(QColor("#ffffff") if selected else edge, 1.6 if selected else 1))
        p.setBrush(fill.lighter(118) if selected else fill)
        p.drawRoundedRect(r, 2.5, 2.5)
        if r.width() > 26 and self.row_h >= 12:
            p.setPen(QColor("#1a2410"))
            p.drawText(r.adjusted(4, 0, -2, 0), Qt.AlignVCenter | Qt.AlignLeft, S.note_name(note["pitch"] + self.s.shift()))

    def _paint_chords(self, p, rect):
        s = self.s
        p.fillRect(rect, color("ruler"))
        chords = s.roll["chords"]
        font = QFont(p.font())
        font.setPointSizeF(8.5)
        p.setFont(font)
        t0, t1 = self.axis.tick(rect.left()), self.axis.tick(rect.right())
        starts = [c["start"] for c in chords]
        for i in range(max(0, bisect.bisect_left(starts, t0) - 1), len(chords)):
            chord = chords[i]
            if chord["start"] > t1:
                break
            start = self.chord_drag["tick"] if self.chord_drag and self.chord_drag["from"] == chord["start"] else chord["start"]
            x = self.axis.x(start)
            nxt = self.axis.x(chords[i + 1]["start"]) if i + 1 < len(chords) else rect.right() + 200
            width = min(p.fontMetrics().horizontalAdvance(chord["symbol"]) + 10, max(8.0, nxt - x - 2))
            box = QRectF(x + 1, rect.top() + 2, width, rect.height() - 4)
            p.setPen(Qt.NoPen)
            p.setBrush(color("#556b38" if self.chord_drag and self.chord_drag["from"] == chord["start"] else "chord_bg"))
            p.drawRoundedRect(box, 2, 2)
            label = p.fontMetrics().elidedText(chord["symbol"], Qt.ElideRight, int(max(0, box.width() - 5)))
            if label.strip("…"):              # a lone ellipsis says nothing: a box that narrow stays blank (zoom in to read it)
                p.setPen(color("chord"))
                p.drawText(box.adjusted(4, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, label)

    def _paint_keyboard(self, p, rect):
        top, bottom = self.pitch_at(rect.top()), self.pitch_at(rect.bottom())
        font = QFont(p.font())
        font.setPointSizeF(max(6.5, min(8.5, self.row_h * 0.48)))
        p.setFont(font)
        selected = {n["pitch"] + self.s.shift() for n in self.s.selected_notes()}
        p.fillRect(rect, color("key_white"))
        for pitch in range(max(0, bottom), min(127, top) + 1):
            y = self.y_of(pitch)
            row = QRectF(0, y, KEYS_W, self.row_h)
            if pitch % 12 in BLACK:
                p.fillRect(QRectF(0, y + 1, KEYS_W * 0.6, self.row_h - 2), color("key_black"))
            if pitch == self.hover_pitch or pitch in selected:
                p.fillRect(QRectF(KEYS_W * (0.6 if pitch % 12 in BLACK else 0), y, KEYS_W, self.row_h), color("key_hover", 150))
            if pitch % 12 in (0, 5):
                p.setPen(QPen(color("key_edge"), 1))
                p.drawLine(QPointF(0, y + self.row_h - 0.5), QPointF(KEYS_W, y + self.row_h - 0.5))
            if pitch % 12 == 0 or self.row_h >= KEY_LABEL_MIN_ROW:     # every key once the rows are tall enough to read
                font.setBold(pitch % 12 == 0)
                p.setFont(font)
                p.setPen(color("key_label_c" if pitch % 12 == 0 else "key_label"))
                p.drawText(row.adjusted(0, 0, -4, 0), Qt.AlignVCenter | Qt.AlignRight, S.note_name(pitch))
        p.setPen(QPen(color("border"), 1))
        p.drawLine(QPointF(KEYS_W - 0.5, rect.top()), QPointF(KEYS_W - 0.5, rect.bottom()))

    def _paint_corner(self, p, rect):
        s = self.s
        p.fillRect(rect, color("ruler"))
        p.setPen(QColor(TRACK_COLORS[s.current]))
        font = QFont(p.font())
        font.setPointSizeF(9)
        font.setBold(True)
        p.setFont(font)
        p.drawText(rect.adjusted(6, 4, -4, -TOP / 2), Qt.AlignLeft | Qt.AlignVCenter, s.current)
        font.setBold(False)
        font.setPointSizeF(7.5)
        p.setFont(font)
        p.setPen(color("dim"))
        p.drawText(rect.adjusted(6, TOP / 2 - 6, -4, -4), Qt.AlignLeft | Qt.AlignVCenter,
                   "shown 8va↓" if s.shift() else "as written")

    # ---- hit testing -------------------------------------------------------------------------------------------
    def region(self, x, y):
        if x < KEYS_W:
            return "corner" if y < TOP else "keys"
        if y < RULER_H:
            return "ruler"
        if y < RULER_H + SECTION_H:
            return "sections"
        if y < TOP:
            return "chords"
        return "grid" if self.grid().contains(QPointF(x, y)) else None

    def note_at(self, x, y):
        """-> (index, part) of the current voice's note under (x, y); part = body | left | right."""
        tick = self.axis.tick(x)
        for i, note in reversed(self._visible(self.s.current, tick - 1, tick + 1)):
            r = self.note_rect(note)
            if r.adjusted(-2, 0, 2, 0).contains(QPointF(x, y)):
                edge = min(EDGE, r.width() / 3)
                if x >= r.right() - edge:
                    return i, "right"
                if x <= r.left() + edge:
                    return i, "left"
                return i, "body"
        return None

    def chord_at(self, x):
        chords = self.s.roll["chords"]
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        metrics = QFontMetrics(font)
        for chord in reversed(chords):
            cx = self.axis.x(chord["start"])
            if cx <= x <= cx + metrics.horizontalAdvance(chord["symbol"]) + 10:
                return chord
        return None

    # ---- mouse -------------------------------------------------------------------------------------------------
    def mousePressEvent(self, event):
        self.setFocus()
        x, y = event.position().x(), event.position().y()
        button, mods = event.button(), event.modifiers()
        if button == Qt.MiddleButton:
            self.drag = {"mode": "pan", "x": x, "y": y, "x0": self.axis.x0, "y0": self.y0}
            self.setCursor(Qt.ClosedHandCursor)
            return
        region = self.region(x, y)
        s = self.s
        if region == "ruler":
            if button == Qt.LeftButton:
                s.seek(max(0, self.axis.tick(x)))
                self.drag = {"mode": "scrub"}
            elif button == Qt.RightButton:
                self._bar_menu(event.globalPosition().toPoint(), self.axis.tick(x))
        elif region == "sections":
            roll = s.roll
            bar = S.bar_of_tick(roll, int(max(0, self.axis.tick(x))))
            index = S.section_of_bar(roll, bar)
            if button == Qt.LeftButton:
                s.seek(roll["bar_starts"][roll["sections"][index]["start"]], reveal=True)
            elif button == Qt.RightButton:
                self._section_menu(event.globalPosition().toPoint(), index, bar)
        elif region == "chords":
            chord = self.chord_at(x)
            if button == Qt.LeftButton and chord:
                self.chord_drag = {"from": chord["start"], "tick": chord["start"], "x": x}
            elif button == Qt.RightButton:
                self._chord_menu(event.globalPosition().toPoint(), chord, self.axis.tick(x))
        elif region == "keys" and button == Qt.LeftButton:
            pitch = self.pitch_at(y)
            s.engine.audition(pitch)
            self.drag = {"mode": "keys", "pitch": pitch}
        elif region == "corner" and button == Qt.LeftButton:
            s.set_current(s.other_voice())
        elif region == "grid":
            self._grid_press(event, x, y, button, mods)

    def _grid_press(self, event, x, y, button, mods):
        s = self.s
        if button == Qt.LeftButton and (mods & Qt.AltModifier or self.tool == "warp"):
            track = s.overlay_track()           # a warp marker: drag the recording under the pointer onto the grid
            if track is not None:
                tick = self.axis.tick(x)
                snap = (lambda t: t) if mods & Qt.ShiftModifier else s.snap_tick
                self.drag = {"mode": "warp", "warp": WarpDrag(s, track, tick, self.axis.tick(x + 6) - tick, snap)}
                self.setCursor(Qt.SplitHCursor)
            return
        hit = self.note_at(x, y)
        if button == Qt.RightButton:
            if hit and self.tool == "pencil":
                s.select([hit[0]])
                s.delete_selection()
            elif hit:
                if hit[0] not in s.selection:
                    s.select([hit[0]])
                self._note_menu(event.globalPosition().toPoint())
            else:
                self._empty_menu(event.globalPosition().toPoint(), x, y)
            return
        if button != Qt.LeftButton:
            return
        if hit:
            index, part = hit
            if mods & Qt.ControlModifier:
                s.select(s.selection ^ {index})
                return
            if mods & Qt.ShiftModifier:
                s.select([index], add=True)
            elif index not in s.selection:
                s.select([index])
            order = sorted(s.selection)
            self.drag = {"mode": "move" if part == "body" else f"resize-{part}", "x": x, "y": y, "anchor": order.index(index),
                         "indices": order, "notes": [dict(s.notes()[i]) for i in order], "heard": None}
            s.audition(s.notes()[index]["pitch"])
            return
        if self.tool == "pencil":
            self._start_draw(x, y)
        else:
            base = set() if not mods & (Qt.ShiftModifier | Qt.ControlModifier) else set(s.selection)
            self.drag = {"mode": "marquee", "x": x, "y": y, "base": base, "toggle": bool(mods & Qt.ControlModifier)}
            if not base:
                s.select([])

    def _start_draw(self, x, y):
        s = self.s
        start = s.snap_tick(self.axis.tick(x), "floor")
        written = self.pitch_at(y) - s.shift()
        if not 0 <= written <= 127 or start >= s.roll["total_ticks"]:
            return
        length = min(s.note_length, s.roll["total_ticks"] - start)
        note = {"start": start, "duration": max(1, length), "pitch": written}
        self.drag = {"mode": "draw", "x": x, "note": note}
        self.preview = [note]
        s.audition(written)
        self.update()

    def mouseDoubleClickEvent(self, event):
        x, y = event.position().x(), event.position().y()
        region = self.region(x, y)
        s = self.s
        if region == "grid" and event.button() == Qt.LeftButton and not self.note_at(x, y):
            self._start_draw(x, y)
            self._finish_drag()
        elif region == "chords" and event.button() == Qt.LeftButton:
            chord = self.chord_at(x)
            self._edit_chord(chord["start"] if chord else s.snap_tick(self.axis.tick(x), "floor"), chord)
        elif region == "sections":
            roll = s.roll
            index = S.section_of_bar(roll, S.bar_of_tick(roll, int(max(0, self.axis.tick(x)))))
            self._rename_section(index)

    def mouseMoveEvent(self, event):
        x, y = event.position().x(), event.position().y()
        s = self.s
        drag = self.drag
        if self.chord_drag:
            self.chord_drag["tick"] = max(0, min(s.roll["total_ticks"] - 1, s.snap_tick(self.axis.tick(x))))
            self.update()
            return
        if drag is None:
            self._hover(x, y)
            return
        mode = drag["mode"]
        if mode == "pan":
            self.scroll_to(x0=drag["x0"] - (x - drag["x"]), y0=drag["y0"] - (y - drag["y"]))
        elif mode == "warp":
            drag["warp"].move(self.axis.tick(x))
        elif mode == "scrub":
            s.seek(max(0, self.axis.tick(x)))
        elif mode == "keys":
            pitch = self.pitch_at(y)
            if pitch != drag["pitch"] and 0 <= pitch <= 127:
                drag["pitch"] = pitch
                s.engine.audition(pitch)
            self.hover_pitch = pitch
            self.update(0, TOP, KEYS_W, self.height())
        elif mode == "marquee":
            self._update_marquee(x, y)
        elif mode == "draw":
            note = drag["note"]
            end = max(note["start"] + s.snap, s.snap_tick(self.axis.tick(x), "ceil"))
            note["duration"] = max(1, min(end, s.roll["total_ticks"]) - note["start"])
            self.update()
        elif mode in ("move", "resize-left", "resize-right"):
            self._update_edit(x, y, event.modifiers())
        self._autoscroll(x, y)

    def _hover(self, x, y):
        region = self.region(x, y)
        pitch = self.pitch_at(y) if region in ("grid", "keys") else None
        if pitch != self.hover_pitch:
            self.hover_pitch = pitch
            self.update()
        if region == "grid":
            hit = self.note_at(x, y)
            if self.tool == "warp" or QApplication.keyboardModifiers() & Qt.AltModifier:
                self.setCursor(Qt.SplitHCursor)
            elif hit and hit[1] in ("left", "right"):
                self.setCursor(Qt.SizeHorCursor)
            elif hit:
                self.setCursor(Qt.SizeAllCursor if self.tool == "select" else Qt.PointingHandCursor)
            else:
                self.setCursor(Qt.CrossCursor if self.tool == "pencil" else Qt.ArrowCursor)
        elif region == "ruler":
            self.setCursor(Qt.SizeHorCursor)
        else:
            self.setCursor(Qt.ArrowCursor)

    def _update_marquee(self, x, y):
        drag, s = self.drag, self.s
        rect = QRectF(QPointF(drag["x"], drag["y"]), QPointF(x, y)).normalized()
        self.marquee = rect
        t0, t1 = self.axis.tick(rect.left()), self.axis.tick(rect.right())
        hits = {i for i, n in self._visible(s.current, t0, t1) if self.note_rect(n).intersects(rect)}
        s.select(drag["base"] ^ hits if drag["toggle"] else drag["base"] | hits)
        self.update()

    def _update_edit(self, x, y, mods):
        s, drag = self.s, self.drag
        notes = drag["notes"]
        anchor = notes[drag["anchor"]]
        total = s.roll["total_ticks"]
        dx = self.axis.tick(x) - self.axis.tick(drag["x"])
        if drag["mode"] == "move":
            dt = s.snap_tick(anchor["start"] + dx) - anchor["start"]
            dt = max(-min(n["start"] for n in notes), min(total - max(n["start"] + n["duration"] for n in notes), dt))
            dp = -round((y - drag["y"]) / self.row_h)
            dp = max(-min(n["pitch"] for n in notes), min(127 - max(n["pitch"] for n in notes), dp))
            self.preview = [dict(n, start=n["start"] + dt, pitch=n["pitch"] + dp) for n in notes]
            if dp != drag["heard"]:
                drag["heard"] = dp
                if dp:
                    s.audition(anchor["pitch"] + dp)
        elif drag["mode"] == "resize-right":
            end = anchor["start"] + anchor["duration"]
            delta = s.snap_tick(end + dx) - end
            self.preview = [dict(n, duration=max(min(s.snap, n["duration"]), min(total - n["start"], n["duration"] + delta)))
                            for n in notes]
        else:
            delta = s.snap_tick(anchor["start"] + dx) - anchor["start"]
            delta = max(-min(n["start"] for n in notes), delta)
            self.preview = [dict(n, start=n["start"] + d, duration=n["duration"] - d)
                            for n in notes for d in (min(delta, n["duration"] - min(s.snap, n["duration"])),)]
        self.hidden = set(drag["indices"])
        self.update()

    def _autoscroll(self, x, y):
        g = self.grid()
        if self.drag and self.drag["mode"] in ("move", "resize-left", "resize-right", "draw", "marquee", "scrub"):
            dx = -20 if x < g.left() else 20 if x > g.right() else 0
            dy = -self.row_h if y < g.top() and self.drag["mode"] != "scrub" else self.row_h if y > g.bottom() else 0
            if dx or dy:
                self.scroll_to(x0=self.axis.x0 + dx, y0=self.y0 + dy)

    def mouseReleaseEvent(self, event):
        if self.chord_drag:
            drag, self.chord_drag = self.chord_drag, None
            if drag["tick"] != drag["from"]:
                self.s.move_chord(drag["from"], drag["tick"])
            self.update()
            return
        if self.drag and self.drag["mode"] in ("pan", "warp"):
            self.unsetCursor()
        if self.drag and self.drag["mode"] == "warp":
            drag, self.drag = self.drag, None
            drag["warp"].release()
            self.update()
            return
        self._finish_drag()

    def _finish_drag(self):
        drag, self.drag = self.drag, None
        s = self.s
        preview, self.preview, self.hidden, self.marquee = self.preview, None, set(), None
        if drag is None:
            self.update()
            return
        mode = drag["mode"]
        if mode == "draw" and preview:
            s.note_length = preview[0]["duration"]
            s.place(set(), preview, "Add note")
        elif mode in ("move", "resize-left", "resize-right") and preview and preview != drag["notes"]:
            if mode != "move" and len(preview) == 1:
                s.note_length = preview[0]["duration"]
            s.place(set(drag["indices"]), preview, "Move notes" if mode == "move" else "Resize notes")
        elif mode == "keys":
            self.hover_pitch = None
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta()
        mods = event.modifiers()
        x, y = event.position().x(), event.position().y()
        steps = (delta.y() or delta.x()) / 120.0
        if mods & Qt.ControlModifier and mods & Qt.ShiftModifier:
            self.zoom_pitch(1.12 ** steps, y)
        elif mods & Qt.ControlModifier:
            self.zoom_time(1.18 ** steps, x if x >= KEYS_W else None)
        elif mods & Qt.ShiftModifier or (delta.x() and not delta.y()):
            pixels = event.pixelDelta()
            amount = (pixels.y() or pixels.x()) if not pixels.isNull() else steps * 90
            self.scroll_to(x0=self.axis.x0 - amount)
        else:
            pixels = event.pixelDelta()
            amount = pixels.y() if not pixels.isNull() else steps * 3 * self.row_h
            self.scroll_to(y0=self.y0 - amount)
        event.accept()

    def leaveEvent(self, _):
        if self.hover_pitch is not None and not self.drag:
            self.hover_pitch = None
            self.update()

    # ---- keyboard ----------------------------------------------------------------------------------------------
    def keyPressEvent(self, event):
        s, key, mods = self.s, event.key(), event.modifiers()
        if key in (Qt.Key_Up, Qt.Key_Down):
            step = 12 if mods & Qt.ShiftModifier else 1
            s.nudge(semitones=step if key == Qt.Key_Up else -step)
        elif key in (Qt.Key_Left, Qt.Key_Right):
            sign = 1 if key == Qt.Key_Right else -1
            if mods & Qt.ControlModifier:
                s.transform_selection("Resize notes", lambda n: dict(n, duration=max(1, min(s.roll["total_ticks"] - n["start"],
                                                                                         n["duration"] + sign * s.snap))))
            else:
                s.nudge(ticks=sign * s.snap)
        elif key == Qt.Key_Escape:
            s.select([])
        elif key == Qt.Key_Tab:
            s.set_current(s.other_voice())
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def focusNextPrevChild(self, _):
        return False   # Tab switches the voice instead of moving focus

    # ---- menus -------------------------------------------------------------------------------------------------
    def _note_menu(self, pos):
        s = self.s
        menu = QMenu(self)
        count = len(s.selection)
        menu.addAction(f"Delete {count} note{'s' * (count != 1)}", s.delete_selection)
        menu.addAction("Duplicate", s.duplicate_selection)
        menu.addAction("Copy", s.copy_selection)
        menu.addAction("Cut", lambda: s.copy_selection(cut=True))
        menu.addSeparator()
        menu.addAction("Octave up", lambda: s.nudge(semitones=12))
        menu.addAction("Octave down", lambda: s.nudge(semitones=-12))
        menu.addAction("Quantize to snap", s.quantize_selection)
        menu.addAction("Legato (fill gaps)", s.legato_selection)
        menu.addSeparator()
        menu.addAction(f"Move to {s.other_voice()}", lambda: s.move_selection_to(s.other_voice()))
        menu.addAction("Loop these notes", lambda: (s.set_option("loop", True), s.play()))
        menu.exec(pos)

    def _empty_menu(self, pos, x, y):
        s = self.s
        tick = self.axis.tick(x)
        menu = QMenu(self)
        paste = menu.addAction("Paste here", lambda: (s.seek(s.snap_tick(tick, "floor")), s.paste()))
        paste.setEnabled(bool(s.clipboard))
        menu.addAction("Add note here", lambda: (self._start_draw(x, y), self._finish_drag()))
        menu.addAction(f"Select all {s.current} notes", s.select_all)
        menu.addAction("Play from here", lambda: (s.seek(tick), s.play()))
        menu.addSeparator()
        menu.addAction(f"Edit {s.other_voice()} instead", lambda: s.set_current(s.other_voice()))
        menu.exec(pos)

    def _bar_menu(self, pos, tick):
        s = self.s
        roll = s.roll
        bar = S.bar_of_tick(roll, int(max(0, tick)))
        start = roll["bar_starts"][bar]
        meter = roll["bar_meters"][bar]
        menu = QMenu(self)
        menu.addSection(f"Bar {bar + 1}  ({meter[0]}/{meter[1]})")
        menu.addAction("Play from this bar", lambda: (s.seek(start), s.play()))
        menu.addAction("Insert empty bar before", lambda: s.structure("Insert bar", S.insert_bar, bar))
        menu.addAction("Insert empty bar after", lambda: s.structure("Insert bar", S.insert_bar, bar + 1)
                       if bar + 1 < len(roll["bar_meters"]) else s.structure("Add bar", S.add_bar, len(roll["sections"]) - 1))
        menu.addAction("Delete this bar", lambda: s.structure("Delete bar", S.delete_bar, bar))
        menu.addAction("Time signature…", lambda: self._set_meter(bar))
        menu.addSeparator()
        menu.addAction("Key from this bar on…", lambda: self._set_key(start))
        if any(t == start and t > 0 for t, _ in roll["key_changes"]):
            menu.addAction("Remove the key change here", lambda: s.set_key_at(start, None))
        menu.addAction("Start a new section here…", lambda: self._split_section(bar))
        menu.exec(pos)

    def _section_menu(self, pos, index, bar):
        s = self.s
        sections = s.roll["sections"]
        menu = QMenu(self)
        menu.addSection(f"Section {index + 1}: {sections[index]['name']}")
        menu.addAction("Rename…", lambda: self._rename_section(index))
        menu.addAction("Duplicate", lambda: s.structure("Duplicate section", S.duplicate_section, index))
        menu.addAction("Add a bar at its end", lambda: s.structure("Add bar", S.add_bar, index))
        earlier = menu.addAction("Move earlier", lambda: s.structure("Move section", S.move_section, index, -1))
        earlier.setEnabled(index > 0)
        later = menu.addAction("Move later", lambda: s.structure("Move section", S.move_section, index, 1))
        later.setEnabled(index < len(sections) - 1)
        merge = menu.addAction("Merge into the previous section", lambda: s.structure("Merge sections", S.merge_section, index))
        merge.setEnabled(index > 0)
        menu.addAction("Start a new section at this bar…", lambda: self._split_section(bar))
        remove = menu.addAction("Remove section", lambda: s.structure("Remove section", S.remove_section, index))
        remove.setEnabled(len(sections) > 1)
        menu.exec(pos)

    def _chord_menu(self, pos, chord, tick):
        s = self.s
        menu = QMenu(self)
        at = chord["start"] if chord else s.snap_tick(tick, "floor")
        menu.addAction("Edit chord…" if chord else "Add chord here…", lambda: self._edit_chord(at, chord))
        if chord:
            menu.addAction("Remove chord", lambda: s.set_chord(chord["start"], None))
        menu.addSeparator()
        menu.addAction("Remove all chords", lambda: s.edit(lambda d: d["roll"].__setitem__("chords", []), "Remove all chords", "chords"))
        menu.exec(pos)

    # ---- small dialogs -----------------------------------------------------------------------------------------
    def _where(self, tick):
        roll = self.s.roll
        bar = S.bar_of_tick(roll, int(tick))
        beat = 1 + (tick - roll["bar_starts"][bar]) / (4 * S.PPQ / roll["bar_meters"][bar][1])
        return f"bar {bar + 1}, beat {beat:g}"

    def _edit_chord(self, tick, chord):
        dialog = ChordDialog(chord["symbol"] if chord else None, self, self._where(tick))
        if dialog.exec():
            self.s.set_chord(tick, None if dialog.removed else dialog.symbol)

    def _rename_section(self, index):
        name, ok = QInputDialog.getText(self, "Rename section", "Name", text=self.s.roll["sections"][index]["name"])
        if ok and name.strip():
            self.s.structure("Rename section", S.rename_section, index, name)

    def _split_section(self, bar):
        name, ok = QInputDialog.getText(self, "New section", f"Name of the section starting at bar {bar + 1}", text="verse")
        if ok and name.strip():
            self.s.structure("New section", S.split_section, bar, name.strip())

    def _set_key(self, tick):
        keys = list(KEYS)
        current = S.key_at(self.s.info, tick)
        key, ok = QInputDialog.getItem(self, "Key", f"Key from {self._where(tick)} on (notes keep their pitch; only the "
                                       "spelling changes)", keys, keys.index(current), False)
        if ok:
            self.s.set_key_at(int(tick), key)

    def _set_meter(self, bar):
        meter = self.s.roll["bar_meters"][bar]
        text, ok = QInputDialog.getText(self, "Time signature", f"Bar {bar + 1} (its notes must fit)", text=f"{meter[0]}/{meter[1]}")
        if ok:
            try:
                n, d = (int(v) for v in text.strip().split("/"))
            except ValueError:
                self.s.message.emit("Write the time signature as n/d, e.g. 3/4.", True)
                return
            self.s.structure("Time signature", S.set_bar_meter, bar, [n, d])


SNAPS = (("1/4 note", 256), ("1/8 note", 128), ("1/16 note", 64), ("1/32 note", 32), ("1/64 note", 16))
OVERLAYS = (("Waveform on notes", "wave"), ("Pitch spectrogram", "spectro"), ("Both", "both"), ("No recording", "off"))


class PianoRollPanel(QWidget):
    """'Piano Roll' title bar (tools, voice, overlay, snap, transport) over the PianoRoll."""

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.s = session
        self.roll = PianoRoll(session)
        self.header = PanelHeader("Piano Roll")
        h = self.header
        self.select_button = h.add(tool_button("pointer", "Select / move / resize (V)", checkable=True, checked=True))
        self.pencil_button = h.add(tool_button("pencil", "Draw notes (B); right-click deletes", checkable=True))
        self.warp_button = h.add(tool_button("warp", "Warp markers (W): drag the recording under the pointer onto the grid; "
                                             "click pins a grid position, click on a marker removes it (Alt does the same in any tool)",
                                             checkable=True))
        self.buttons = {"select": self.select_button, "pencil": self.pencil_button, "warp": self.warp_button}
        for name, button in self.buttons.items():
            button.clicked.connect(lambda _=False, n=name: self.set_tool(n))     # clicked: user only, not setChecked
        group = QButtonGroup(self)
        group.setExclusive(True)
        for button in self.buttons.values():
            group.addButton(button)
        h.gap()
        self.voice = QComboBox()
        self.voice.addItems(["Vocal", "Ins"])
        self.voice.setToolTip("The voice you edit (Tab switches)")
        self.voice.currentTextChanged.connect(session.set_current)
        h.add(self.voice)
        self.ghost = h.add(tool_button("ghost", "Show the other voice's notes faintly (G)", lambda v: session.set_option("ghost", v), True, True))
        h.gap()
        self.overlay = QComboBox()
        for label, value in OVERLAYS:
            self.overlay.addItem(label, value)
        self.overlay.setToolTip("What of the recording to show under the notes")
        self.overlay.currentIndexChanged.connect(lambda _: session.set_overlay(mode=self.overlay.currentData()))
        h.add(self.overlay)
        h.gap()
        h.add(dim_label("SNAP:"))
        self.snap = QComboBox()
        for label, ticks in SNAPS:
            self.snap.addItem(label, ticks)
        self.snap.currentIndexChanged.connect(lambda _: session.set_option("snap", self.snap.currentData()))
        h.add(self.snap)
        h.gap(14)
        self.loop = h.add(tool_button("loop", "Loop the selected notes, else the section under the playhead (L)",
                                      lambda v: session.set_option("loop", v), True))
        self.play = h.add(tool_button("play", "Play / pause (Space)", session.toggle_play))
        h.add(tool_button("stop", "Stop: back to where playback started (Enter)", session.stop))
        h.add(tool_button("to_start", "To the start (Home)", lambda: session.seek(0, reveal=True)))
        h.add(tool_button("to_end", "To the end (End)", lambda: session.seek(session.roll["total_ticks"], reveal=True)))
        self.metronome = h.add(tool_button("metronome", "Metronome", lambda v: session.set_option("metronome", v), True))
        self.follow = h.add(tool_button("follow", "Follow the playhead while playing", lambda v: session.set_option("follow", v), True, True), right=True)
        h.add(tool_button("menu", "Fit the whole song (Ctrl+0)", self.roll.fit_song), right=True)
        h.toggled.connect(self.roll.setVisible)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(h)
        lay.addWidget(self.roll, 1)
        session.viewChanged.connect(self.sync)
        session.tracksChanged.connect(self.sync)
        session.engine.stateChanged.connect(self.sync)
        self.sync()

    toolChanged = Signal(str)

    def set_tool(self, tool):
        self.roll.tool = tool
        self.buttons[tool].setChecked(True)
        self.toolChanged.emit(tool)

    def sync(self):
        s = self.s
        self.voice.blockSignals(True)
        self.voice.setCurrentText(s.current)
        self.voice.blockSignals(False)
        for combo, value in ((self.snap, s.snap), (self.overlay, s.overlay["mode"])):
            combo.blockSignals(True)
            index = combo.findData(value)
            if index < 0 and combo is self.snap:
                combo.addItem(f"1/{4 * S.PPQ // value} note", value)
                index = combo.count() - 1
            combo.setCurrentIndex(index)
            combo.blockSignals(False)
        for button, value in ((self.ghost, s.ghost), (self.loop, s.loop), (self.metronome, s.metronome), (self.follow, s.follow)):
            button.blockSignals(True)
            button.setChecked(value)
            button.blockSignals(False)
        self.play.setIcon(icons.icon("pause" if s.engine.playing else "play"))
