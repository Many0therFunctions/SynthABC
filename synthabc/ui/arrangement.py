"""The arrangement: one row per track (the two ABC voices, then the recordings) with Synthesizer V's track header
(colour strip, name, volume and pan knobs, mute / solo) and the song's timeline: bar ruler, sections, the notes in
miniature, and each recording as a waveform clip. Drag a clip sideways to put its bar 1 under the sheet's bar 1."""

from __future__ import annotations

import bisect
import os

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QScrollBar, QVBoxLayout, QWidget

from .. import config as CFG
from . import icons
from .theme import C, color
from .timeline import Axis, WarpDrag, paint_grid, paint_markers, paint_playhead, paint_ruler, paint_sections
from .widgets import Knob, PanelHeader, SmallToggle, tool_button

ROW_H = 62
LANE_PAD = 7                       # a voice lane draws its notes between LANE_PAD and ROW_H - LANE_PAD
HEADER_W = 300
RULER_H, SECTION_H = 22, 16
TOP = RULER_H + SECTION_H
SB = 10


class TrackHeader(QWidget):
    def __init__(self, session, track, panel):
        super().__init__(panel.track_area)
        self.s, self.track, self.panel = session, track, panel
        self.setFixedHeight(ROW_H)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(34, 6, 10, 6)
        lay.setSpacing(8)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.name = QLabel(track.name)
        self.name.setStyleSheet("font-size: 13px; color: #e6e6e6;")
        self.sub = QLabel()
        self.sub.setStyleSheet(f"color: {C['dim']}; font-size: 11px;")
        text.addWidget(self.name)
        text.addWidget(self.sub)
        lay.addLayout(text, 1)
        self.volume = Knob(0.0, 2.0, track.gain, lambda v: f"Volume {v * 100:.0f} %")
        self.pan = Knob(-1.0, 1.0, track.pan, lambda v: "Pan centre" if abs(v) < 0.01 else f"Pan {'L' if v < 0 else 'R'} {abs(v) * 100:.0f}")
        self.volume.set_value(track.gain)
        self.pan.set_value(track.pan)
        for knob, attr in ((self.volume, "gain"), (self.pan, "pan")):
            knob.valueChanged.connect(lambda v, a=attr: (setattr(track, a, v), session.refresh_mix()))
            knob.released.connect(session.track_changed)
            lay.addWidget(knob)
        buttons = QVBoxLayout()
        buttons.setSpacing(3)
        self.mute = SmallToggle("M", C["mute_on"], "Mute")
        self.solo = SmallToggle("S", C["solo_on"], "Solo")
        for button, attr in ((self.mute, "mute"), (self.solo, "solo")):
            button.setChecked(getattr(track, attr))
            button.toggled.connect(lambda v, a=attr: (setattr(track, a, v), session.track_changed()))
            buttons.addWidget(button)
        lay.addLayout(buttons)
        self.refresh()

    def refresh(self):
        s, t = self.s, self.track
        if t.kind == "voice":
            count = len(s.notes(t.voice))
            octave = " · shown 8va↓" if s.octave_up[t.voice] else " · as written"
            self.sub.setText(f"ABC · {count} notes{octave}")
            self.sub.setToolTip("Double-click: show and play this voice an octave below what is written, or as written")
        else:
            state = {"loading": "decoding…", "failed": "could not decode"}.get(t.status, f"bar 1 at {t.offset:.3f} s")
            self.sub.setText(state)
            self.sub.setToolTip(t.path)
            self.name.setToolTip(t.path)
        self.update()

    def selected(self):
        t = self.track
        return (t.kind == "voice" and t.voice == self.s.current) or (t.kind == "audio" and t is self.s.overlay_track())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), color("track_selected" if self.selected() else "track"))
        strip = QRectF(0, 0, 26, self.height())
        p.fillRect(strip, QColor(self.track.color))
        pm = icons.pixmap("voice" if self.track.kind == "voice" else "headphones", "#1c1c1c", 18)
        p.drawPixmap(QPointF(4, 6), pm)
        p.setPen(QPen(QColor("#1c1c1c"), 1.4))
        for y in (40, 44, 48):
            p.drawLine(QPointF(8, y), QPointF(18, y))
        p.setPen(QPen(color("border"), 1))
        p.drawLine(QPointF(0, self.height() - 0.5), QPointF(self.width(), self.height() - 0.5))

    def mousePressEvent(self, event):
        t, s = self.track, self.s
        if event.button() == Qt.LeftButton:
            if t.kind == "voice":
                s.set_current(t.voice)
            elif t.samples is not None:
                s.set_overlay(source=t)
                s.tracksChanged.emit()
        elif event.button() == Qt.RightButton:
            self.panel.track_menu(t, event.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, event):
        if self.track.kind == "voice":
            self.s.set_octave_up(self.track.voice, not self.s.octave_up[self.track.voice])


class ArrangementCanvas(QWidget):
    """Ruler, sections and the track lanes."""

    def __init__(self, session, panel):
        super().__init__(panel)
        self.s, self.panel = session, panel
        self.axis = Axis(ppq=22.0, left=0)
        self.drag = None
        self.view_range = None
        self.warp_tool = False         # the piano roll's warp tool: a plain drag on a clip places a warp marker (as Alt does)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_OpaquePaintEvent)

    def beat_snap(self, tick, fine=False):
        """The nearest beat (Shift: the piano roll's snap grid) for a warp marker placed from the arrangement."""
        if fine:
            return self.s.snap_tick(tick)
        beats = self.s.beat_ticks()
        if not len(beats):
            return tick
        i = int(np.clip(np.searchsorted(beats, tick), 1, len(beats) - 1))
        return float(beats[i] if abs(beats[i] - tick) < abs(beats[i - 1] - tick) else beats[i - 1])

    def lane_y(self, index):
        return TOP + index * ROW_H - self.panel.y0

    def track_at(self, y):
        index = int((y - TOP + self.panel.y0) // ROW_H)
        return self.s.tracks[index] if 0 <= index < len(self.s.tracks) and y >= TOP else None

    def clip_rect(self, track, y):
        s = self.s
        start = s.tick_at(-track.offset)
        length = len(track.samples) / CFG.SAMPLE_RATE if track.samples is not None else 0
        end = s.tick_at(length - track.offset)
        return QRectF(self.axis.x(start), y + 3, max(2.0, self.axis.x(end) - self.axis.x(start)), ROW_H - 7)

    def paintEvent(self, event):
        p = QPainter(self)
        s = self.s
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), color("window"))
        body = QRectF(0, TOP, w, h - TOP)
        p.save()
        p.setClipRect(body)
        for i, track in enumerate(s.tracks):
            y = self.lane_y(i)
            selected = (track.kind == "voice" and track.voice == s.current) or track is s.overlay_track()
            p.fillRect(QRectF(0, y, w, ROW_H), color("lane_selected" if selected else "lane"))
        bottom = self.lane_y(len(s.tracks))
        if bottom < h:
            p.fillRect(QRectF(0, bottom, w, h - bottom), color("past_end"))
        paint_grid(p, QRectF(0, TOP, w, min(h, bottom) - TOP), self.axis, s)
        for i, track in enumerate(s.tracks):
            y = self.lane_y(i)
            if y > h or y + ROW_H < TOP:
                continue
            if track.kind == "voice":
                self._paint_voice(p, track, y)
            else:
                self._paint_clip(p, track, y)
            p.setPen(QPen(color("border"), 1))
            p.drawLine(QPointF(0, y + ROW_H - 0.5), QPointF(w, y + ROW_H - 0.5))
        if self.view_range:
            index = next((i for i, t in enumerate(s.tracks) if t.kind == "voice" and t.voice == s.current), 0)
            a, b = (self.axis.x(t) for t in self.view_range)
            p.setPen(QPen(color("#ffffff", 70), 1))
            p.setBrush(color("#ffffff", 14))
            p.drawRect(QRectF(a, self.lane_y(index) + 1, b - a, ROW_H - 3))
        paint_playhead(p, body, self.axis, s.playhead)
        p.restore()
        paint_ruler(p, QRectF(0, 0, w, RULER_H), self.axis, s)
        paint_sections(p, QRectF(0, RULER_H, w, SECTION_H), self.axis, s)
        paint_playhead(p, QRectF(0, 0, w, TOP), self.axis, s.playhead, handle=True)

    def lane_pitches(self, track):
        """The sounding pitches a voice lane spans, top to bottom: (lo, hi), or None when the voice has no notes."""
        notes = self.s.notes(track.voice)
        if not notes:
            return None
        shift = self.s.shift(track.voice)
        return min(n["pitch"] for n in notes) + shift - 1, max(n["pitch"] for n in notes) + shift + 1

    def lane_y_of(self, top, pitch, span):
        lo, hi = span
        return top + LANE_PAD + (ROW_H - 2 * LANE_PAD) * (hi - pitch) / max(1, hi - lo)

    def pitch_at(self, track, y):
        """The sounding pitch a voice lane draws at screen height y (None without notes)."""
        span = self.lane_pitches(track)
        if span is None:
            return None
        lo, hi = span
        top = self.lane_y(self.s.tracks.index(track))
        return round(max(lo, min(hi, hi - (y - top - LANE_PAD) * (hi - lo) / (ROW_H - 2 * LANE_PAD))))

    def _paint_voice(self, p, track, y):
        s = self.s
        notes = s.notes(track.voice)
        span = self.lane_pitches(track)
        if span is None:
            return
        shift = s.shift(track.voice)
        t0, t1 = self.axis.tick(0), self.axis.tick(self.width())
        starts = [n["start"] for n in notes]
        fill = QColor(track.color)
        if not s.audible(track):
            fill.setAlpha(90)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        for i in range(max(0, bisect.bisect_left(starts, t0) - 1), len(notes)):
            n = notes[i]
            if n["start"] > t1:
                break
            ny = self.lane_y_of(y, n["pitch"] + shift, span)
            p.drawRect(QRectF(self.axis.x(n["start"]), ny - 1.5, max(1.5, self.axis.width(n["duration"]) - 1), 3))

    def _paint_clip(self, p, track, y):
        s = self.s
        base = QColor(track.color)
        if track.samples is None:
            p.setPen(color("dim"))
            p.drawText(QRectF(8, y, 400, ROW_H), Qt.AlignVCenter, "decoding…" if track.status == "loading" else "could not decode")
            return
        r = self.clip_rect(track, y)
        fill = QColor(base)
        fill.setAlpha(70 if s.audible(track) else 30)
        p.setPen(QPen(base, 1))
        p.setBrush(fill)
        p.drawRoundedRect(r, 3, 3)
        title = QRectF(r.left(), r.top(), r.width(), 15)
        head = QColor(base)
        head.setAlpha(170)
        p.fillRect(title.intersected(QRectF(0, 0, self.width(), self.height())), head)
        font = QFont(p.font())
        font.setPointSizeF(8)
        p.setFont(font)
        p.setPen(QColor("#111111"))
        p.drawText(QRectF(max(r.left(), 0) + 4, r.top(), 600, 15), Qt.AlignVCenter, os.path.basename(track.path))
        x0, x1 = max(r.left(), 0.0), min(r.right(), float(self.width()))
        if x1 - x0 < 2:
            return
        count = int(x1 - x0)
        xs = x0 + np.arange(count)
        mins, maxs = track.peaks.columns((s.seconds(self.axis.tick(np.append(xs, x0 + count))) + track.offset) * CFG.SAMPLE_RATE)
        mid, half = r.top() + 15 + (r.height() - 15) / 2, (r.height() - 17) / 2 / track.peaks.norm
        path = QPainterPath(QPointF(xs[0], mid - maxs[0] * half))
        for x, v in zip(xs[1:], maxs[1:]):
            path.lineTo(x, mid - min(v * half, (r.height() - 17) / 2))
        for x, v in zip(xs[::-1], mins[::-1]):
            path.lineTo(x, mid - max(v * half, -(r.height() - 17) / 2))
        path.closeSubpath()
        wave = QColor(base).lighter(150)
        wave.setAlpha(210 if s.audible(track) else 90)
        p.setPen(Qt.NoPen)
        p.setBrush(wave)
        p.drawPath(path)
        if track is s.overlay_track():          # the tempo map belongs to the sheet; shown on the recording it was made for
            active = self.drag["warp"].at if self.drag and self.drag["mode"] == "warp" else None
            paint_markers(p, QRectF(x0, r.top() + 15, x1 - x0, r.height() - 15), self.axis, s, alpha=170, active=active)

    # ---- mouse -------------------------------------------------------------------------------------------------
    # The white box on the edited voice's lane is what the piano roll shows. A click in a lane outside that box brings
    # the piano roll there (on a voice lane also to the pitch clicked); dragging carries the view along. On a recording's
    # clip a drag moves the clip instead (its alignment) and a plain click navigates like anywhere else; with Alt (or the
    # warp tool) it places a warp marker: the audio under the pointer is dragged to the beat it belongs under.
    CLICK_SLOP = 4                     # pixels the pointer may move before a press on a clip becomes a clip drag

    def _view_from(self, tick, pitch):
        """A press at `tick` starts moving the piano roll's view: outside the box the view first jumps there. -> the
        offset from the pointer to the view's centre, kept while dragging."""
        t0, t1 = self.view_range or (tick, tick)
        if t0 <= tick <= t1:
            return (t0 + t1) / 2 - tick
        self.panel.navigate.emit(tick, pitch)
        return 0.0

    def mousePressEvent(self, event):
        x, y = event.position().x(), event.position().y()
        s = self.s
        if event.button() == Qt.MiddleButton:
            self.drag = {"mode": "pan", "x": x, "x0": self.axis.x0}
            return
        if y < TOP:
            if event.button() == Qt.LeftButton:
                s.seek(max(0, self.axis.tick(x)), reveal=True)
                self.drag = {"mode": "scrub"}
            return
        track = self.track_at(y)
        if track is None:
            return
        if event.button() == Qt.RightButton:
            self.panel.track_menu(track, event.globalPosition().toPoint(), self.axis.tick(x))
            return
        if event.button() != Qt.LeftButton:
            return
        tick = self.axis.tick(x)
        if track.kind == "voice":
            s.set_current(track.voice)
            self.drag = {"mode": "view", "grab": self._view_from(tick, self.pitch_at(track, y))}
            return
        if track.samples is not None:
            s.set_overlay(source=track)
            s.tracksChanged.emit()
            if self.clip_rect(track, self.lane_y(s.tracks.index(track))).contains(QPointF(x, y)):
                if event.modifiers() & Qt.AltModifier or self.warp_tool:
                    fine = bool(event.modifiers() & Qt.ShiftModifier)
                    tolerance = self.axis.tick(x + 6) - tick
                    self.drag = {"mode": "warp", "warp": WarpDrag(s, track, tick, tolerance, lambda t: self.beat_snap(t, fine))}
                    self.setCursor(Qt.SplitHCursor)
                    return
                self.drag = {"mode": "clip-press", "x": x, "tick": tick, "track": track, "offset": track.offset}
                return
        self.drag = {"mode": "view", "grab": self._view_from(tick, None)}

    def mouseMoveEvent(self, event):
        x, y = event.position().x(), event.position().y()
        drag, s = self.drag, self.s
        if drag is None:
            track = self.track_at(y)
            over_clip = (track is not None and track.kind == "audio" and track.samples is not None
                         and self.clip_rect(track, self.lane_y(s.tracks.index(track))).contains(QPointF(x, y)))
            warping = over_clip and (event.modifiers() & Qt.AltModifier or self.warp_tool)
            self.setCursor(Qt.SplitHCursor if warping else Qt.OpenHandCursor if over_clip else Qt.SizeHorCursor if y < TOP else Qt.ArrowCursor)
            return
        if drag["mode"] == "warp":
            drag["warp"].move(self.axis.tick(x))
            return
        if drag["mode"] == "scrub":
            s.seek(max(0, self.axis.tick(x)), reveal=True)
        elif drag["mode"] == "pan":
            self.axis.x0 = max(0.0, drag["x0"] - (x - drag["x"]))
            self.panel.sync_bar()
            self.update()
        elif drag["mode"] == "view":
            self.panel.navigate.emit(self.axis.tick(x) + drag["grab"], None)
        elif drag["mode"] == "clip-press" and abs(x - drag["x"]) > self.CLICK_SLOP:
            drag["mode"] = "clip"
            self.setCursor(Qt.ClosedHandCursor)
        if drag["mode"] == "clip":
            moved = s.seconds(self.axis.tick(x)) - s.seconds(self.axis.tick(drag["x"]))
            if event.modifiers() & Qt.ShiftModifier:
                moved *= 0.1
            drag["track"].offset = round(drag["offset"] - moved, 4)
            s.refresh_mix()
            s.audioChanged.emit()

    def mouseReleaseEvent(self, _):
        drag, self.drag = self.drag, None
        if drag and drag["mode"] == "clip":
            self.unsetCursor()
            self.s.set_offset(drag["track"], drag["track"].offset)
            self.s.tracksChanged.emit()
        elif drag and drag["mode"] == "clip-press":
            self._view_from(drag["tick"], None)
        elif drag and drag["mode"] == "warp":
            self.unsetCursor()
            drag["warp"].release()

    def mouseDoubleClickEvent(self, event):
        x, y = event.position().x(), event.position().y()
        track = self.track_at(y)
        if track is not None and track.kind == "voice" and event.button() == Qt.LeftButton:
            self.s.set_current(track.voice)
            self.panel.navigate.emit(self.axis.tick(x), self.pitch_at(track, y))      # centre there even inside the box

    def wheelEvent(self, event):
        self.panel.wheel(event, event.position().x())


class ArrangementPanel(QWidget):
    navigate = Signal(float, object)      # (tick, sounding pitch or None): centre the piano roll there

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.s = session
        self.y0 = 0.0
        self.headers = []
        self.header = PanelHeader("Arrangement")
        h = self.header
        self.loop = h.add(tool_button("loop", "Loop", lambda v: session.set_option("loop", v), True))
        self.play = h.add(tool_button("play", "Play / pause (Space)", session.toggle_play))
        h.add(tool_button("stop", "Stop", session.stop))
        h.add(tool_button("to_start", "To the start", lambda: session.seek(0, reveal=True)))
        h.add(tool_button("to_end", "To the end", lambda: session.seek(session.roll["total_ticks"], reveal=True)))
        h.add(tool_button("menu", "Fit the whole song", self.fit), right=True)
        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.column = QWidget()
        self.column.setFixedWidth(HEADER_W)
        self.column.setStyleSheet(f"background: {C['window']};")
        self.column.wheelEvent = lambda event: self.wheel(event, None)
        self.track_area = QWidget(self.column)
        self.add_button = tool_button("plus", "Import a recording (Ctrl+I)", None)
        self.add_button.setParent(self.column)
        self.add_button.move(HEADER_W - 64, 6)
        self.menu_button = tool_button("menu", "Track menu", lambda: self.track_menu(None, self.menu_button.mapToGlobal(self.menu_button.rect().bottomLeft())))
        self.menu_button.setParent(self.column)
        self.menu_button.move(HEADER_W - 34, 6)
        right = QWidget()
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(0)
        self.bar = QScrollBar(Qt.Horizontal)
        self.bar.setFixedHeight(SB)
        self.bar.valueChanged.connect(self._scrolled)
        self.canvas = ArrangementCanvas(session, self)
        rlay.addWidget(self.bar)
        rlay.addWidget(self.canvas, 1)
        row.addWidget(self.column)
        row.addWidget(right, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(h)
        lay.addWidget(body, 1)
        h.toggled.connect(body.setVisible)
        session.tracksChanged.connect(self.rebuild)
        session.scoreChanged.connect(lambda _: (self.refresh_headers(), self.sync_bar(), self.canvas.update()))
        for signal in (session.audioChanged, session.viewChanged, session.selectionChanged):
            signal.connect(self.refresh)
        session.playheadChanged.connect(self._playhead)
        session.revealRequested.connect(self.reveal)
        session.engine.stateChanged.connect(lambda playing: self.play.setIcon(icons.icon("pause" if playing else "play")))
        session.viewChanged.connect(lambda: (self.loop.blockSignals(True), self.loop.setChecked(session.loop), self.loop.blockSignals(False)))
        self.track_menu_handler = None
        self.rebuild()

    def rebuild(self):
        if [h.track for h in self.headers] == self.s.tracks:
            self.refresh()
            return
        for header in self.headers:
            header.deleteLater()
        self.headers = [TrackHeader(self.s, t, self) for t in self.s.tracks]
        for header in self.headers:
            header.setFixedWidth(HEADER_W)
            header.show()
        self.layout_headers()
        self.sync_bar()
        self.canvas.update()

    def refresh_headers(self):
        for header in self.headers:
            header.refresh()

    def refresh(self):
        self.refresh_headers()
        self.canvas.update()

    def layout_headers(self):
        visible = self.canvas.height() - TOP
        self.y0 = max(0.0, min(self.y0, len(self.headers) * ROW_H - visible))
        self.track_area.setGeometry(0, SB + TOP, HEADER_W, max(0, self.column.height() - SB - TOP))
        for i, header in enumerate(self.headers):
            header.move(0, int(i * ROW_H - self.y0))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout_headers()
        self.sync_bar()

    def sync_bar(self):
        width = self.canvas.width()
        content = self.canvas.axis.width(self.s.roll["total_ticks"]) + width * 0.3
        self.canvas.axis.x0 = max(0.0, min(self.canvas.axis.x0, content - width))
        self.bar.blockSignals(True)
        self.bar.setRange(0, int(max(0, content - width)))
        self.bar.setPageStep(max(1, width))
        self.bar.setValue(int(self.canvas.axis.x0))
        self.bar.blockSignals(False)

    def _scrolled(self, value):
        self.canvas.axis.x0 = float(value)
        self.canvas.update()

    def fit(self):
        self.canvas.axis.show(0, self.s.roll["total_ticks"], self.canvas.width())
        self.sync_bar()
        self.canvas.update()

    def set_view_range(self, t0, t1):
        self.canvas.view_range = (t0, t1)
        self.canvas.update()

    def wheel(self, event, x):
        delta = event.angleDelta()
        mods = event.modifiers()
        steps = (delta.y() or delta.x()) / 120.0
        if mods & Qt.ControlModifier:
            self.canvas.axis.zoom(1.2 ** steps, x if x is not None else self.canvas.width() / 2)
            self.sync_bar()
        elif mods & Qt.ShiftModifier or (delta.x() and not delta.y()):
            self.canvas.axis.x0 = max(0.0, self.canvas.axis.x0 - steps * 80)
            self.sync_bar()
        else:
            self.y0 -= steps * ROW_H / 2
            self.layout_headers()
        self.canvas.update()
        event.accept()

    def _playhead(self):
        s = self.s
        if s.engine.playing and s.follow:
            self.reveal(s.playhead)
        self.canvas.update()

    def reveal(self, tick):
        """Scroll so `tick` is on screen (8 % in from the left edge when it was not)."""
        x = self.canvas.axis.x(tick)
        if not 0 <= x <= self.canvas.width() - 8:
            self.canvas.axis.x0 = max(0.0, self.canvas.axis.x0 + x - self.canvas.width() * 0.08)
            self.sync_bar()
            self.canvas.update()

    def track_menu(self, track, pos, tick=None):
        """`tick`: where on the timeline the menu was asked for (a right-click on a lane), None from a header."""
        if self.track_menu_handler:
            self.track_menu_handler(track, pos, tick)
