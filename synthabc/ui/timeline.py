"""What the arrangement and the piano roll share: the ticks <-> pixels axis, and painting the bar ruler, the section
strip, the bar/beat grid and the playhead from the score's bar list."""

from __future__ import annotations

import bisect

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QPen

from ..score import PPQ, bar_of_tick
from .theme import color

MIN_PPQ, MAX_PPQ = 2.0, 1600.0     # pixels per quarter note


class Axis:
    """Ticks <-> x: `ppq` pixels per quarter note, `x0` content pixels scrolled off the left edge, `left` = screen x of
    the timeline's first column."""

    def __init__(self, ppq=96.0, left=0):
        self.ppq, self.x0, self.left = ppq, 0.0, left

    def x(self, tick):
        return self.left + tick * self.ppq / PPQ - self.x0

    def tick(self, x):
        return (x - self.left + self.x0) * PPQ / self.ppq

    def width(self, ticks):
        return ticks * self.ppq / PPQ

    def zoom(self, factor, anchor_x):
        tick = self.tick(anchor_x)
        self.ppq = max(MIN_PPQ, min(MAX_PPQ, self.ppq * factor))
        self.x0 = max(0.0, tick * self.ppq / PPQ - (anchor_x - self.left))

    def show(self, t0, t1, width):
        """Zoom and scroll so ticks [t0, t1] fill `width` pixels (with a little air)."""
        span = max(PPQ, t1 - t0)
        self.ppq = max(MIN_PPQ, min(MAX_PPQ, width * 0.94 * PPQ / span))
        self.x0 = max(0.0, (t0 - span * 0.03) * self.ppq / PPQ)


def visible_bars(roll, t0, t1):
    starts = roll["bar_starts"]
    first = bar_of_tick(roll, int(max(0, t0)))
    last = min(len(starts) - 2, bisect.bisect_right(starts, t1))
    return range(first, last + 1)


def _label_every(axis, roll):
    bar_px = axis.width(roll["bar_starts"][1] - roll["bar_starts"][0]) if len(roll["bar_starts"]) > 1 else 100
    for every in (1, 2, 4, 8, 16, 32, 64):
        if bar_px * every >= 34:
            return every
    return 128


def paint_ruler(p, rect, axis, session):
    """Bar numbers, beat ticks, and the meter / tempo / key wherever they are set or change (bar 1: '4/4 120')."""
    roll, info = session.roll, session.info
    p.fillRect(rect, color("ruler"))
    t0, t1 = axis.tick(rect.left()), axis.tick(rect.right())
    every = _label_every(axis, roll)
    font = QFont(p.font())
    font.setPointSizeF(8.5)
    p.setFont(font)
    keys = dict((t, k) for t, k in roll["key_changes"])
    metrics = p.fontMetrics()
    free_from = -1e9                       # labels never overlap: one that would start inside the last is skipped
    for bar in visible_bars(roll, t0, t1):
        start, end = roll["bar_starts"][bar], roll["bar_starts"][bar + 1]
        meter = roll["bar_meters"][bar]
        x = axis.x(start)
        changed_meter = bar == 0 or meter != roll["bar_meters"][bar - 1]
        key = keys.get(start)
        inline = [(t, k) for t, k in roll["key_changes"] if start < t < end]
        p.setPen(QPen(color("ruler_tick"), 1))
        p.drawLine(QPointF(x, rect.top() + 4), QPointF(x, rect.bottom()))
        beat = 4 * PPQ // meter[1]
        if axis.width(beat) >= 7:
            for t in range(start + beat, end, beat):
                bx = axis.x(t)
                p.drawLine(QPointF(bx, rect.bottom() - 4), QPointF(bx, rect.bottom()))
        special = changed_meter or key is not None or inline
        if (bar % every and not special) or x + 4 < free_from:
            continue
        text = str(bar + 1)
        if changed_meter:
            text += f"  {meter[0]}/{meter[1]}"
        if bar == 0:
            text += f"  {session.bpm:g}" if session.tempo else f"  {info['bpm']}"
            if session.warp:
                text += " ~"                       # a tempo map bends the timeline somewhere
        p.setPen(color("ruler_text"))
        p.drawText(QPointF(x + 4, rect.top() + 14), text)
        free_from = x + 4 + metrics.horizontalAdvance(text) + 8
        p.setPen(color("key_change"))
        for t, k in ([(start, key)] if key is not None else []) + inline:
            label = f"K:{k}"
            kx = max(free_from, axis.x(t) + 3)
            p.drawText(QPointF(kx, rect.top() + 14), label)
            free_from = kx + metrics.horizontalAdvance(label) + 8


def paint_sections(p, rect, axis, session, selected=None):
    """Section names as blocks spanning their bars."""
    roll = session.roll
    p.fillRect(rect, color("ruler"))
    font = QFont(p.font())
    font.setPointSizeF(8.5)
    p.setFont(font)
    for index, section in enumerate(roll["sections"]):
        a = axis.x(roll["bar_starts"][section["start"]])
        b = axis.x(roll["bar_starts"][section["start"] + section["bars"]])
        if b < rect.left() or a > rect.right():
            continue
        block = QRectF(a + 1, rect.top() + 2, max(1.0, b - a - 2), rect.height() - 3)
        p.setPen(Qt.NoPen)
        p.setBrush(color("#4d6630" if index == selected else "section_bg"))
        p.drawRoundedRect(block, 2, 2)
        p.setPen(color("section"))
        name = p.fontMetrics().elidedText(section["name"], Qt.ElideRight, int(max(0, block.width() - 8)))
        p.drawText(block.adjusted(max(0.0, rect.left() - a) + 5, 0, -3, 0), Qt.AlignVCenter | Qt.AlignLeft, name)


def paint_grid(p, rect, axis, session, snap=None):
    """Vertical lines: bars bright, beats dim, snap steps faint (only when they are far enough apart)."""
    roll = session.roll
    t0, t1 = axis.tick(rect.left()), axis.tick(rect.right())
    for bar in visible_bars(roll, t0, t1):
        start, end = roll["bar_starts"][bar], roll["bar_starts"][bar + 1]
        beat = 4 * PPQ // roll["bar_meters"][bar][1]
        if snap and axis.width(snap) >= 7 and snap < beat:
            p.setPen(QPen(color("line_snap"), 1))
            for t in range(start, end, snap):
                if (t - start) % beat:
                    x = axis.x(t)
                    p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        if axis.width(beat) >= 5:
            p.setPen(QPen(color("line_beat"), 1))
            for t in range(start + beat, end, beat):
                x = axis.x(t)
                p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        p.setPen(QPen(color("line_bar"), 1))
        x = axis.x(start)
        p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
    end_x = axis.x(roll["total_ticks"])
    if end_x < rect.right():
        p.fillRect(QRectF(max(end_x, rect.left()), rect.top(), rect.right() - max(end_x, rect.left()) + 1, rect.height()),
                   color("past_end", 200))
        p.setPen(QPen(color("line_bar"), 1))
        p.drawLine(QPointF(end_x, rect.top()), QPointF(end_x, rect.bottom()))


def paint_playhead(p, rect, axis, tick, handle=False):
    x = axis.x(tick)
    if rect.left() - 2 <= x <= rect.right() + 2:
        p.setPen(QPen(color("playhead"), 1.4))
        p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        if handle:
            p.setPen(Qt.NoPen)
            p.setBrush(color("playhead"))
            p.drawPolygon([QPointF(x - 5, rect.top()), QPointF(x + 5, rect.top()), QPointF(x, rect.top() + 6)])


def paint_markers(p, rect, axis, session, flags=True, alpha=255, active=None):
    """The tempo map's warp markers: a line down `rect` at each marker's tick (and, with `flags`, a small flag at the
    top). `active`: the marker being dragged, drawn brighter."""
    if not session.warp:
        return
    t0, t1 = axis.tick(rect.left() - 6), axis.tick(rect.right() + 6)
    for tick, _ in session.warp:
        if not t0 <= tick <= t1:
            continue
        x = axis.x(tick)
        bright = active is not None and abs(tick - active) < 1e-6
        p.setPen(QPen(color("warp", 255 if bright else alpha), 1.5 if bright else 1))
        p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        if flags:
            p.setPen(Qt.NoPen)
            p.setBrush(color("warp", 255 if bright else min(255, alpha + 60)))
            p.drawPolygon([QPointF(x - 4, rect.top()), QPointF(x + 4, rect.top()), QPointF(x, rect.top() + 6)])


class WarpDrag:
    """A warp-marker gesture on a recording (Alt+drag, or the warp tool), as in a DAW: the audio under the pointer is
    grabbed and dragged to the grid position where it belongs; a marker there pins it. The sheet's clock bends between
    the new marker and its neighbours; on a side with no marker the whole recording moves along, so a beat that is
    already right is pinned first (Alt+click). Pressed on an existing marker, the marker itself is moved (its audio stays
    bound to it). A press without a drag: on a marker removes it, elsewhere pins the grid position under the pointer as
    it is. `snap(tick)` -> the grid tick for a pointer tick."""

    def __init__(self, session, track, tick, tolerance, snap):
        self.s, self.track, self.snap = session, track, snap
        self.existing = session.marker_near(tick, tolerance)
        self.at = self.existing if self.existing is not None else snap(tick)
        self.audio = session.seconds(self.existing if self.existing is not None else tick) + track.offset
        self.moved = False

    def move(self, tick):
        s = self.s
        previous, self.at = self.at, self.snap(tick)
        self.moved = True
        s.set_marker(self.at, self.audio - self.track.offset - self.at * 60.0 / (s.bpm * PPQ), moving=previous)

    def release(self):
        s = self.s
        if not self.moved:
            if self.existing is not None:
                s.remove_marker(self.existing)
                s.message.emit("Warp marker removed.", False)
            else:
                s.set_marker(self.at)
                s.message.emit(f"Pinned {s.place_name(self.at)} where it is ({self.audio:.2f} s of the recording).", False)
        else:
            before, after = s.marker_neighbours(self.at)
            reach = (f"bends from {s.place_name(before)}" if before is not None else "moves everything before it") + " and " + \
                    (f"to {s.place_name(after)}" if after is not None else "everything after it")
            s.message.emit(f"Warp marker at {s.place_name(self.at)}: {self.audio:.2f} s of the recording ({s.deviation_at(self.at):+.2f} s "
                           f"from one tempo); {reach}. Alt+click a beat that is right to pin it.", False)
        s.tracksChanged.emit()
