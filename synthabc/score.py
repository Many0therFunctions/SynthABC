"""The editable score: ABC text <-> piano-roll data, plus every edit the editor makes on that data.

inspect_score / build_score / the MIDI writer come from ComfyUI-FL-YuE2 (yue2/score_editor.py, Apache-2.0), and
transpose_score / rearrange from its piano roll (web/piano_roll.js), ported to Python. build_score rewrites only the
bars whose music changed: every other bar keeps its original text byte for byte, and the result is re-parsed and
must reproduce the requested roll exactly.

A score is the dict inspect_score returns ("info"); its "roll" holds the music in ticks (PPQ per quarter note):
  tracks       {"Vocal": [{"start", "duration", "pitch"}], "Ins": [...]}   written MIDI pitches, monophonic
  chords       [{"start", "symbol"}]                                        (they live in the Vocal voice)
  key_changes  [[tick, key], ...]                                           starts at tick 0
  sections     [{"name", "comments", "bars", "start"}]
  bar_starts / bar_meters / bar_sources / total_ticks
Every edit below takes such a dict ("data", a deep copy) and changes it in place; build_score then writes it.
"""

from __future__ import annotations

import bisect
import copy
import math
import os
import re
import struct
from functools import reduce

from .abc_score import (AbcError, CHORD, DURATIONS, KEYS, NATURAL, QUALITIES, TOKEN, VOICE_DEFS, VOICES,
                        key_accidentals, meter_value, parse)


PPQ = 256  # ticks per quarter note; the ABC parser works in exact quarter-note fractions
MAX_TEXT = 2_000_000

DEFAULT_SCORE = '''X:1
T:
M:4/4
L:1/16
Q:1/4=88
V: Vocal clef=treble name="Vocal Melody" snm="Vocal"
V: Ins clef=treble name="Ins Melody" snm="Inst."
K:Am
% verse
V: Vocal
"Am7"z16|"Dm7"z16|"G7"z16|"Cmaj7"z16|
V: Ins
E2A2c4B2A2G4|F2A2d4c2A2F4|G2B2d4c2B2A4|E2G2c4B2G2E4|
% outro
V: Vocal
"Fmaj7"z16|"Dm7"z16|"E7"z16|"Am7"z16|
V: Ins
F2A2c4A2G2F4|D2F2A4G2F2D4|E2^G2B4A2G2E4|A8z8|
'''

BLANK_SCORE = '''X:1
T:
M:4/4
L:1/16
Q:1/4=120
V: Vocal clef=treble name="Vocal Melody" snm="Vocal"
V: Ins clef=treble name="Ins Melody" snm="Inst."
K:C
% verse
V: Vocal
Z4|
V: Ins
Z4|
% chorus
V: Vocal
Z4|
V: Ins
Z4|
'''

SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")


def note_name(pitch: int) -> str:
    return SHARP_NAMES[pitch % 12] + str(pitch // 12 - 1)


def pitch_class(name: str) -> int:
    """'C#' / 'Bb' / 'F##' -> 0-11 (a key's trailing 'm' must be stripped first: tonic())."""
    return (NATURAL[name[0]] + name[1:].count("#") - name[1:].count("b")) % 12


def tonic(key: str) -> str:
    return key[:-1] if key.endswith("m") else key


# ---- ABC text -> roll ------------------------------------------------------------------------------------------

def _bars_of(line):
    bars = []
    for bar in line[:-1].split("|"):
        bar = bar.strip()
        rest = re.fullmatch(r"Z([2-4])?", bar)
        bars.extend(["Z"] * int(rest.group(1) or 1) if rest else [bar])
    return bars


def _layout(lines, head, voices):
    """Group the (already validated) music body exactly as written: comments, per-voice lines, per-bar text."""
    groups, comments, cursor, first = [], [], head, 0
    while cursor < len(lines):
        if lines[cursor].startswith("% "):
            comments.append(lines[cursor])
            cursor += 1
            continue
        group = {"comments": comments, "line": {}, "bar_text": {}}
        for voice in voices:
            cursor += 1
            while lines[cursor].startswith(("M:", "K:")):
                cursor += 1
            group["line"][voice] = lines[cursor]
            group["bar_text"][voice] = _bars_of(lines[cursor])
            cursor += 1
        count = len(group["bar_text"][voices[0]])
        group["bars"] = list(range(first, first + count))
        first += count
        groups.append(group)
        comments = []
    return groups


def _key_at(changes, tick):
    """The key in force at `tick`; `changes` is a sorted [[tick, key], ...] timeline starting at 0."""
    return changes[bisect.bisect_right([t for t, _ in changes], tick) - 1][1]


def key_at(info, tick):
    return _key_at(info["roll"]["key_changes"], tick)


def _normalize_keys(changes):
    out = []
    for tick, key in sorted(changes, key=lambda change: change[0]):
        if out and out[-1][0] == tick:
            out[-1] = [tick, key]
        elif not out or out[-1][1] != key:
            out.append([tick, key])
    return out


def _analyze(text):
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        raise AbcError(f"Supply ABC text of at most {MAX_TEXT:,} characters.")
    text = text.replace("\r\n", "\n").strip() + "\n"
    score = parse(text)
    lines = text.splitlines()
    groups = _layout(lines, score.head, score.present)
    vocal = score.voices["Vocal"]
    bar_starts = [int(start * PPQ) for start, _, _ in vocal.bars] + [int(vocal.time * PPQ)]
    sections = []
    for group in groups:
        if group["comments"] or not sections:
            name = group["comments"][-1][2:] if group["comments"] else "section"
            sections.append({"name": name, "comments": group["comments"], "bars": 0, "start": group["bars"][0],
                             "vocal": [], "instrumental": []})
        rests = ["Z"] * len(group["bars"])
        sections[-1]["bars"] += len(group["bars"])
        sections[-1]["vocal"] += group["bar_text"].get("Vocal", rests)
        sections[-1]["instrumental"] += group["bar_text"].get("Ins", rests)
    roll = {"tracks": {name: [{"start": int(t * PPQ), "duration": int(d * PPQ), "pitch": pitch} for t, pitch, d in voice.notes]
                       for name, voice in score.voices.items()},
            "chords": [{"start": int(t * PPQ), "symbol": symbol} for t, symbol in vocal.chords],
            "key_changes": _normalize_keys([[int(t * PPQ), key] for t, key in vocal.keys]),
            "sections": [{"name": s["name"], "comments": s["comments"], "bars": s["bars"], "start": s["start"]} for s in sections],
            "bar_starts": bar_starts, "bar_meters": [list(meter) for _, _, meter in vocal.bars],
            "bar_sources": list(range(len(vocal.bars))), "total_ticks": bar_starts[-1]}
    seconds = float(vocal.time * 60 / score.bpm)
    instrumental = not vocal.notes
    summary = f"Valid native ABC: {len(vocal.bars)} bars, {score.bpm} BPM, approximately {seconds:.1f} seconds."
    summary += " Vocal part contains rests only." if instrumental else " Vocal melody present."
    info = {"abc": text, "summary": summary, "bpm": score.bpm, "meter": lines[2][2:], "unit": lines[3][2:],
            "key": lines[score.head - 1][2:], "title": lines[1][2:], "voices": list(score.present),
            "seconds": seconds, "bars": len(vocal.bars), "instrumental": instrumental,
            "sections": [{"name": s["name"], "vocal": s["vocal"], "instrumental": s["instrumental"]} for s in sections],
            "keys": list(KEYS), "qualities": list(QUALITIES), "roll": roll}
    return info, lines, groups, score


def inspect_score(text):
    return _analyze(text)[0]


# ---- roll -> ABC text --------------------------------------------------------------------------------------------

class _Bars:
    """Per-bar musical content of one roll, used to decide which bars still match their original text."""

    def __init__(self, roll, bar_starts):
        self.roll, self.bar_starts = roll, bar_starts
        self.tracks = {name: sorted(notes, key=lambda note: note["start"]) for name, notes in roll["tracks"].items()}
        self.note_starts = {name: [note["start"] for note in notes] for name, notes in self.tracks.items()}
        self.chords = {chord["start"]: chord["symbol"] for chord in roll["chords"]}
        self.keys = _normalize_keys(roll["key_changes"])

    def notes(self, voice, start, end):
        notes, starts = self.tracks[voice], self.note_starts[voice]
        index = max(0, bisect.bisect_left(starts, start) - 1)  # melodies are monophonic, so one earlier note can sustain in
        out = []
        while index < len(notes) and notes[index]["start"] < end:
            note = notes[index]
            if note["start"] + note["duration"] > start:
                out.append(note)
            index += 1
        return out

    def inline_keys(self, start, end):
        return [(tick, key) for tick, key in self.keys if start < tick < end]

    def content(self, voice, index):
        start, end = self.bar_starts[index], self.bar_starts[index + 1]
        notes = tuple((max(start, n["start"]) - start, min(end, n["start"] + n["duration"]) - start, n["pitch"],
                       n["start"] < start, n["start"] + n["duration"] > end) for n in self.notes(voice, start, end))
        chords = tuple((t - start, s) for t, s in sorted(self.chords.items()) if start <= t < end) if voice == "Vocal" else ()
        keys = tuple((t - start, k) for t, k in self.inline_keys(start, end))
        return notes, chords, keys, _key_at(self.keys, start), end - start


def _render_bar(bars, voice, index, unit):
    """Write one bar natively: key-relative spelling with the bar-local accidental carry the parser applies."""
    start, end = bars.bar_starts[index], bars.bar_starts[index + 1]
    notes = bars.notes(voice, start, end)
    inline = dict(bars.inline_keys(start, end))
    chords = {t: s for t, s in bars.chords.items() if start <= t < end} if voice == "Vocal" else {}
    key_acc, carried = key_accidentals(_key_at(bars.keys, start)), {}

    def spell(pitch):
        best = None
        for letter, base in NATURAL.items():
            for alteration in (-1, 0, 1):
                if (base + alteration) % 12 == pitch % 12:
                    effective = carried.get(letter, key_acc[letter])
                    candidate = (alteration != effective, abs(alteration), alteration < 0, letter, alteration, effective)
                    best = min(best, candidate) if best else candidate
        _, _, _, letter, alteration, effective = best
        accidental = ""
        if alteration != effective:
            accidental = {0: "=", 1: "^", -1: "_"}[alteration]
            carried[letter] = alteration
        steps = (pitch - alteration - 60 - NATURAL[letter]) // 12
        return (accidental + letter).lower() + "'" * (steps - 1) if steps >= 1 else accidental + letter + "," * -steps

    edges = {start, end, *inline, *chords}
    for note in notes:
        edges.update((max(start, note["start"]), min(end, note["start"] + note["duration"])))
    edges = sorted(edges)
    parts, cursor = [], 0
    for a, b in zip(edges, edges[1:]):
        if a in inline:
            key_acc, carried = key_accidentals(inline[a]), {}
            parts.append(f"[K:{inline[a]}]")
        if a in chords:
            parts.append(f'"{chords[a]}"')
        while cursor < len(notes) and notes[cursor]["start"] + notes[cursor]["duration"] <= a:
            cursor += 1
        note = notes[cursor] if cursor < len(notes) and notes[cursor]["start"] <= a else None
        remaining = (b - a) // unit
        for length in sorted(DURATIONS, reverse=True):
            while remaining >= length:
                remaining -= length
                tied = note is not None and (remaining > 0 or b < note["start"] + note["duration"])
                parts.append((spell(note["pitch"]) if note else "z") + ("" if length == 1 else str(length)) + ("-" if tied else ""))
    return "".join(parts)


def _integer(value, label, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise AbcError(f"{label} must be an integer between {minimum} and {maximum}.")
    return value


def build_score(data):
    """Apply a piano-roll edit to the ABC it came from, rewriting only the bars whose music changed.

    `data` is an inspect_score() result whose `roll` the editor modified; `data["abc"]` is the text that
    roll was read from. Every bar records the original bar it came from (`bar_sources`, None for a new
    bar). A bar whose notes, chords, key context and length still match its source keeps its original
    text byte for byte; a line whose bars all match keeps its original line (Z rests included). Only
    changed bars are re-spelled. The result is re-parsed and must reproduce the requested roll exactly.
    A voice the sheet does not declare (a vocals-only sheet's Ins) is written once it has notes.
    """
    info, lines, groups, parsed = _analyze(data["abc"])
    bpm = _integer(data["bpm"], "Tempo", 1, 1000)
    roll = data["roll"]
    sections = roll["sections"]
    if not isinstance(sections, list) or not 1 <= len(sections) <= 256:
        raise AbcError("Supply 1–256 sections.")
    count = sum(_integer(section["bars"], "Section bars", 1, 256) for section in sections)
    if count > 1024:
        raise AbcError("The score editor supports at most 1024 bars.")
    meters, sources = roll["bar_meters"], roll["bar_sources"]
    if not (isinstance(meters, list) and isinstance(sources, list) and len(meters) == len(sources) == count):
        raise AbcError("Every bar needs a time signature.")
    bar_starts = [0]
    for meter in meters:
        n, d = meter_value(f"{meter[0]}/{meter[1]}") if isinstance(meter, list) and len(meter) == 2 else meter_value("")
        if 4 * PPQ * n % d or 4 * PPQ * n // d > 128 * PPQ:
            raise AbcError("Time signature does not fit the editor grid (at most 128 beats per bar).")
        bar_starts.append(bar_starts[-1] + 4 * PPQ * n // d)
    for source in sources:
        if source is not None:
            _integer(source, "Bar source", 0, info["bars"] - 1)
    total = bar_starts[-1]

    for name in VOICES:
        notes = roll["tracks"][name]
        if not isinstance(notes, list) or len(notes) > 20000:
            raise AbcError("Too many notes.")
        end = 0
        for note in sorted(notes, key=lambda note: note["start"]):
            start = _integer(note["start"], "Note position", 0, total - 1)
            _integer(note["duration"], "Note length", 1, total)
            _integer(note["pitch"], "MIDI pitch", 0, 127)
            if start < end:
                raise AbcError(f"{name}: notes overlap. Each melody can play one note at a time.")
            end = start + note["duration"]
            if end > total:
                raise AbcError("A note extends past the end of the song.")
    seen = set()
    for chord in roll["chords"]:
        if _integer(chord["start"], "Chord position", 0, total - 1) in seen:
            raise AbcError("Only one chord can start at each position.")
        seen.add(chord["start"])
        if not isinstance(chord["symbol"], str) or not CHORD.fullmatch(chord["symbol"]):
            raise AbcError("Choose a supported chord.")
    key_changes = roll["key_changes"]
    if not isinstance(key_changes, list) or not key_changes or min(t for t, _ in key_changes) != 0:
        raise AbcError("The key timeline must start at the beginning of the song.")
    for tick, key in key_changes:
        _integer(tick, "Key change position", 0, total - 1)
        if key not in KEYS:
            raise AbcError("Choose a supported major or minor key.")

    file_voices = parsed.present
    voices = tuple(v for v in VOICES if v in file_voices or roll["tracks"][v])
    if roll["chords"] and "Vocal" not in voices:
        voices = ("Vocal", *voices)

    # Keep the source L: unless an edit needs a finer grid; a finer L: changes every duration, so then every bar is rewritten.
    denominator = int(lines[3][4:])
    ticks = [*bar_starts, *(c["start"] for c in roll["chords"]), *(t for t, _ in key_changes),
             *(v for notes in roll["tracks"].values() for n in notes for v in (n["start"], n["duration"]))]
    grid = reduce(math.gcd, ticks, 4 * PPQ // denominator)
    rewrite_all = grid < 4 * PPQ // denominator
    if rewrite_all:
        denominator = 4 * PPQ // (grid & -grid)
        if denominator > 1024:
            raise AbcError("Notes are finer than a 1/1024 note.")
    unit = 4 * PPQ // denominator

    new, old = _Bars(roll, bar_starts), _Bars(info["roll"], info["roll"]["bar_starts"])
    old_text = {voice: [text for group in groups for text in group["bar_text"][voice]] for voice in file_voices}
    group_of = {group["bars"][0]: group for group in groups}
    forced = set()

    def reusable(voice, index):
        source = sources[index]
        return (voice in file_voices and not rewrite_all and source is not None and (voice, index) not in forced
                and new.content(voice, index) == old.content(voice, source))

    def emit():
        out = ["X:1", lines[1], f"M:{meters[0][0]}/{meters[0][1]}", f"L:1/{denominator}", f"Q:1/4={bpm}",
               *(VOICE_DEFS[voice] for voice in voices), f"K:{_key_at(new.keys, 0)}"]
        active_meter, active_key, offset = meters[0], _key_at(new.keys, 0), 0
        for position, section in enumerate(sections):
            name = section["name"]
            if not isinstance(name, str) or len(name) > 100:
                raise AbcError("Section names must be text of at most 100 characters.")
            comments = section.get("comments") or []
            if comments and comments[-1][2:] == name or not comments and name == "section" and position == 0:
                out.extend(comments)
            else:
                out.append("% " + " ".join(name.split()))
            index, end = offset, offset + section["bars"]

            def continues(i):  # bar i can share a line with bar i - 1: same meter, no key change on the barline
                return meters[i] == meters[i - 1] and _key_at(new.keys, bar_starts[i]) == _key_at(new.keys, bar_starts[i] - 1)

            while index < end:
                group = group_of.get(sources[index])
                span = len(group["bars"]) if group else 0
                if not (group and index + span <= end and sources[index:index + span] == group["bars"]
                        and all(continues(i) for i in range(index + 1, index + span))):
                    span = 1  # a fresh group: up to 4 bars, broken where the meter or key changes or an original line resumes
                    while index + span < end and span < 4 and continues(index + span) and sources[index + span] not in group_of:
                        span += 1
                    group = None
                key = _key_at(new.keys, bar_starts[index])
                for voice in voices:
                    out.append(f"V: {voice}")
                    if meters[index] != active_meter:
                        out.append(f"M:{meters[index][0]}/{meters[index][1]}")
                    if key != active_key:
                        out.append(f"K:{key}")
                    kept = [reusable(voice, i) for i in range(index, index + span)]
                    if group and all(kept):
                        out.append(group["line"][voice])
                    else:
                        out.append("|".join(old_text[voice][sources[i]] if keep else _render_bar(new, voice, i, unit)
                                            for i, keep in zip(range(index, index + span), kept)) + "|")
                active_meter, active_key = meters[index + span - 1], _key_at(new.keys, bar_starts[index + span] - 1)
                index += span
            offset = end
        return "\n".join(out) + "\n"

    def melody(tracks):
        return {name: sorted((n["start"], n["duration"], n["pitch"]) for n in tracks[name]) for name in VOICES}

    for _ in range(4):
        result = inspect_score(emit())
        got = _Bars(result["roll"], bar_starts)
        mismatched = {(voice, i) for voice in VOICES for i in range(count) if got.content(voice, i) != new.content(voice, i)}
        if not mismatched and melody(result["roll"]["tracks"]) == melody(roll["tracks"]):
            return result
        # A reused neighbour can depend on how an edited bar spelled a tied note; rewrite those bars too and try again.
        forced |= mismatched or {(voice, i) for voice in VOICES for i in range(count)}
    raise AbcError("Could not write this edit as ABC without changing other notes.")


# ---- note edits --------------------------------------------------------------------------------------------------

def carve(notes, placed):
    """Monophonic insert: `placed` goes in as given; any other note it overlaps is cut back around it (the part before
    and the part after each placed note survive as notes of the same pitch, a fully covered note disappears).
    -> (sorted notes, number of notes trimmed or removed)."""
    spans = sorted((p["start"], p["start"] + p["duration"]) for p in placed)
    out, touched = [], 0
    for note in notes:
        pieces = [(note["start"], note["start"] + note["duration"])]
        for s, e in spans:
            pieces = [part for a, b in pieces for part in (((a, b),) if e <= a or s >= b else ((a, min(b, s)), (max(a, e), b)))
                      if part[1] > part[0]]
        touched += pieces != [(note["start"], note["start"] + note["duration"])]
        out += [dict(note, start=a, duration=b - a) for a, b in pieces]
    return sorted(out + [dict(p) for p in placed], key=lambda n: n["start"]), touched


def place_notes(data, voice, remove, placed):
    """Replace the notes at indices `remove` of `voice` by `placed`, carving the rest around them. -> notes touched."""
    roll = data["roll"]
    total = roll["total_ticks"]
    for note in placed:
        if not 0 <= note["pitch"] <= 127:
            raise AbcError("That would move a note outside the MIDI range.")
        if note["start"] < 0 or note["duration"] < 1 or note["start"] + note["duration"] > total:
            raise AbcError("Notes must stay inside the song.")
    keep = [n for i, n in enumerate(roll["tracks"][voice]) if i not in remove]
    roll["tracks"][voice], touched = carve(keep, placed)
    return touched


def move_to_voice(data, voice, indices, target):
    """Move the notes at `indices` from `voice` into `target`, carving the target voice around them."""
    notes = data["roll"]["tracks"][voice]
    moving = [dict(notes[i]) for i in sorted(indices)]
    data["roll"]["tracks"][voice] = [n for i, n in enumerate(notes) if i not in indices]
    data["roll"]["tracks"][target], touched = carve(data["roll"]["tracks"][target], moving)
    return touched


def swap_voices(data):
    tracks = data["roll"]["tracks"]
    tracks["Vocal"], tracks["Ins"] = tracks["Ins"], tracks["Vocal"]


def set_chord(data, tick, symbol):
    """Put `symbol` at `tick` (None removes the chord there)."""
    if symbol is not None and not CHORD.fullmatch(symbol):
        raise AbcError(f"Unsupported chord {symbol!r}.")
    chords = [c for c in data["roll"]["chords"] if c["start"] != tick]
    if symbol is not None:
        chords.append({"start": tick, "symbol": symbol})
    data["roll"]["chords"] = sorted(chords, key=lambda c: c["start"])


def set_key_change(data, tick, key):
    """Respell from `tick` on in `key` (sounding pitches unchanged); key None removes the change at `tick`."""
    changes = [c for c in data["roll"]["key_changes"] if c[0] != tick or tick == 0]
    if key is not None:
        if key not in KEYS:
            raise AbcError(f"Unsupported key {key!r}.")
        changes = [c for c in changes if c[0] != tick] + [[tick, key]]
    data["roll"]["key_changes"] = _normalize_keys(changes)
    data["key"] = data["roll"]["key_changes"][0][1]


def transpose_score(data, key):
    """Move every note, chord and key change by the shortest interval to the new home key (rhythm untouched)."""
    if key not in KEYS:
        raise AbcError(f"Unsupported key {key!r}.")
    delta = (pitch_class(tonic(key)) - pitch_class(tonic(data["key"]))) % 12
    if delta > 6:
        delta -= 12
    notes = [note for track in data["roll"]["tracks"].values() for note in track]
    if any(not 0 <= note["pitch"] + delta <= 127 for note in notes):
        raise AbcError("That key would move a note outside the supported pitch range.")
    for note in notes:
        note["pitch"] += delta
    names = FLAT_NAMES if "b" in key or key in ("F", "Dm", "Gm", "Cm", "Fm") else SHARP_NAMES
    for chord in data["roll"]["chords"]:
        chord["symbol"] = re.sub(r"(^|/)([A-G](?:bb|##|b|#)?)",
                                 lambda m: m[1] + names[(pitch_class(m[2]) + delta) % 12], chord["symbol"])
    # Every modulation moves by the same interval. KEYS lists 15 majors then 15 minors from 7 flats to 7 sharps;
    # of two enharmonic names (Gb/F#) keep the one with fewer accidentals.
    order = list(KEYS)

    def spell(name):
        target = (pitch_class(tonic(name)) + delta) % 12
        options = [k for k in order if k.endswith("m") == name.endswith("m") and pitch_class(tonic(k)) == target]
        return min(options, key=lambda k: abs(order.index(k) % 15 - 7))

    data["roll"]["key_changes"] = [[tick, key if i == 0 else spell(name)] for i, (tick, name) in enumerate(data["roll"]["key_changes"])]
    data["key"] = key


# ---- structure edits ---------------------------------------------------------------------------------------------

def rearrange(data, bars, sections):
    """The single structural edit. `bars` lists the new bar order: {"from": i} keeps (or repeats) bar i with its notes,
    chords, key and time signature; {"meter": [n, d]} is a new empty bar; {"from": i, "meter": [n, d]} keeps bar i's
    content under a new time signature. `sections` is the new section list, whose bar counts add up to len(bars).
    Each kept bar remembers its original ABC bar (bar_sources), so build_score can reuse that bar's text untouched."""
    roll = data["roll"]
    old, old_keys = roll["bar_starts"], roll["key_changes"]

    def length(bar):
        if "meter" in bar:
            return 4 * PPQ * bar["meter"][0] // bar["meter"][1]
        return old[bar["from"] + 1] - old[bar["from"]]

    starts = [0]
    for bar in bars:
        starts.append(starts[-1] + length(bar))

    def place(items):
        out = []
        for j, bar in enumerate(bars):
            f = bar.get("from")
            if f is None:
                continue
            for item in items:
                if old[f] <= item["start"] < old[f + 1]:
                    moved = dict(item, start=item["start"] + starts[j] - old[f])
                    if moved["start"] >= starts[j + 1]:
                        raise AbcError(f"Bar {f + 1} holds music past its new time signature's end.")
                    out.append(moved)
        return out

    for note in (n for track in roll["tracks"].values() for n in track):
        first = bisect.bisect_right(old, note["start"]) - 1
        end = note["start"] + note["duration"]
        for j, bar in enumerate(bars):
            if bar.get("from") != first:
                continue
            if "meter" in bar and end > starts[j + 1] - starts[j] + old[first] and end <= old[first + 1]:
                raise AbcError(f"A note in bar {first + 1} runs past its new time signature's end.")
            k = 1
            while first + k < len(old) and end > old[first + k]:
                if "meter" in bar or j + k >= len(bars) or bars[j + k].get("from") != first + k or "meter" in bars[j + k]:
                    raise AbcError("A sustained note crosses this bar or section boundary. Shorten it before changing the structure.")
                k += 1
    roll["tracks"] = {name: place(notes) for name, notes in roll["tracks"].items()}
    roll["chords"] = place(roll["chords"])
    # Keys: the song's opening key, then each kept bar's key at its barline, then changes written inside bars.
    # Sorted by position and that priority; at equal positions the later entry wins, and repeats of the current key drop out.
    keys = [(0, 0, old_keys[0][1])]
    keys += [(starts[j], 1, _key_at(old_keys, old[bar["from"]])) for j, bar in enumerate(bars) if bar.get("from") is not None]
    keys += [(item["start"], 2, item["key"]) for item in place([{"start": t, "key": k} for t, k in old_keys if t > 0])]
    keys.sort(key=lambda item: (item[0], item[1]))
    changes = []
    for start, _, key in keys:
        if changes and changes[-1][0] == start:
            changes.pop()
        if not changes or changes[-1][1] != key:
            changes.append([start, key])
    roll["key_changes"] = changes
    roll["bar_meters"] = [list(bar["meter"]) if "meter" in bar else list(roll["bar_meters"][bar["from"]]) for bar in bars]
    roll["bar_sources"] = [roll["bar_sources"][bar["from"]] if bar.get("from") is not None and "meter" not in bar else None
                           for bar in bars]
    roll["bar_starts"], roll["total_ticks"] = starts, starts[-1]
    start, placed = 0, []
    for section in sections:
        placed.append(dict(section, start=start))
        start += section["bars"]
    roll["sections"] = placed


def keep(a, b):
    return [{"from": i} for i in range(a, b)]


def section_of_bar(roll, bar):
    return next(i for i, s in enumerate(roll["sections"]) if s["start"] <= bar < s["start"] + s["bars"])


def bar_of_tick(roll, tick):
    return max(0, min(len(roll["bar_meters"]) - 1, bisect.bisect_right(roll["bar_starts"], tick) - 1))


def _resized(sections, index, delta):
    return [dict(s, bars=s["bars"] + delta) if i == index else s for i, s in enumerate(sections)]


def add_bar(data, section):
    """An empty bar at the end of `section`, in that section's last time signature."""
    roll = data["roll"]
    s = roll["sections"][section]
    end, n = s["start"] + s["bars"], len(roll["bar_meters"])
    rearrange(data, keep(0, end) + [{"meter": roll["bar_meters"][end - 1]}] + keep(end, n), _resized(roll["sections"], section, 1))


def insert_bar(data, bar):
    """An empty bar before `bar` (same time signature), in `bar`'s section."""
    roll = data["roll"]
    n = len(roll["bar_meters"])
    rearrange(data, keep(0, bar) + [{"meter": roll["bar_meters"][bar]}] + keep(bar, n),
              _resized(roll["sections"], section_of_bar(roll, bar), 1))


def delete_bar(data, bar):
    roll = data["roll"]
    n = len(roll["bar_meters"])
    if n == 1:
        raise AbcError("A score needs at least one bar.")
    index = section_of_bar(roll, bar)
    sections = [s for s in _resized(roll["sections"], index, -1) if s["bars"]]
    rearrange(data, keep(0, bar) + keep(bar + 1, n), sections)


def set_bar_meter(data, bar, meter):
    roll = data["roll"]
    n, d = meter_value(f"{meter[0]}/{meter[1]}")
    rearrange(data, keep(0, bar) + [{"from": bar, "meter": [n, d]}] + keep(bar + 1, len(roll["bar_meters"])), roll["sections"])


def duplicate_section(data, index):
    roll = data["roll"]
    s = roll["sections"][index]
    end = s["start"] + s["bars"]
    sections = list(roll["sections"])
    sections.insert(index + 1, dict(s))
    rearrange(data, keep(0, end) + keep(s["start"], end) + keep(end, len(roll["bar_meters"])), sections)


def remove_section(data, index):
    roll = data["roll"]
    if len(roll["sections"]) == 1:
        raise AbcError("A score needs at least one section.")
    s = roll["sections"][index]
    rearrange(data, keep(0, s["start"]) + keep(s["start"] + s["bars"], len(roll["bar_meters"])),
              [x for i, x in enumerate(roll["sections"]) if i != index])


def move_section(data, index, delta):
    roll = data["roll"]
    other = index + delta
    if not 0 <= other < len(roll["sections"]):
        raise AbcError("No section there to swap with.")
    order = list(range(len(roll["sections"])))
    order[index], order[other] = order[other], order[index]
    sections = [roll["sections"][i] for i in order]
    rearrange(data, [b for s in sections for b in keep(s["start"], s["start"] + s["bars"])], sections)


def split_section(data, bar, name):
    """Start a new section called `name` at `bar` (which must not already start one)."""
    roll = data["roll"]
    index = section_of_bar(roll, bar)
    s = roll["sections"][index]
    if bar == s["start"]:
        raise AbcError("A section already starts at this bar.")
    head = dict(s, bars=bar - s["start"])
    tail = {"name": name, "comments": [], "bars": s["start"] + s["bars"] - bar}
    sections = roll["sections"][:index] + [head, tail] + roll["sections"][index + 1:]
    rearrange(data, keep(0, len(roll["bar_meters"])), sections)


def merge_section(data, index):
    """Fold section `index` into the section before it."""
    roll = data["roll"]
    if index == 0:
        raise AbcError("The first section has no section before it.")
    sections = list(roll["sections"])
    sections[index - 1] = dict(sections[index - 1], bars=sections[index - 1]["bars"] + sections[index]["bars"])
    del sections[index]
    rearrange(data, keep(0, len(roll["bar_meters"])), sections)


def rename_section(data, index, name):
    name = " ".join(str(name).split())
    if not name or len(name) > 100:
        raise AbcError("Section names must be 1–100 characters.")
    data["roll"]["sections"][index] = dict(data["roll"]["sections"][index], name=name)


# ---- text-level edits ----------------------------------------------------------------------------------------------

def shift_voice_octaves(text, voice, octaves):
    """`voice` moved by `octaves` octaves in the text itself: each note's letter case and , / ' marks change and nothing
    else (accidentals, lengths, ties, chords, inline keys and the other voice stay byte for byte), the way mint.py
    moves SheetSage2-Refined's sung line to YuE2's sheet octave. -> the new text (validated)."""
    text = text.replace("\r\n", "\n").strip() + "\n"
    score = parse(text)
    lines = text.splitlines()

    def move(m):
        if m["note"] is None or m["note"] == "z":
            return m[0]
        octave = (4 if m["note"].isupper() else 5) + m["oct"].count("'") - m["oct"].count(",") + octaves
        letter = m["note"].upper() + "," * (4 - octave) if octave < 5 else m["note"].lower() + "'" * (octave - 5)
        return (m["acc"] or "") + letter + m["duration"] + m["tie"]

    for index, name in score.music_lines.items():
        if name == voice:
            lines[index] = TOKEN.sub(move, lines[index])
    result = "\n".join(lines) + "\n"
    inspect_score(result)
    return result


# ---- MIDI ----------------------------------------------------------------------------------------------------------

def _vlq(value):
    out = [value & 0x7F]
    while value := value >> 7:
        out.append(0x80 | value & 0x7F)
    return bytes(reversed(out))


def _midi_meta(kind, payload):
    return b"\xFF" + bytes([kind]) + _vlq(len(payload)) + payload


def _midi_track(events):
    track, cursor = bytearray(), 0
    for tick, _, payload in sorted(events, key=lambda event: event[:2]):
        track += _vlq(tick - cursor) + payload
        cursor = tick
    track += _vlq(0) + _midi_meta(0x2F, b"")
    return b"MTrk" + struct.pack(">I", len(track)) + bytes(track)


def export_midi(data, voices=("Vocal",), shift=None):
    """The score's tempo, time signatures and the chosen voices as a MIDI file: type 0 for one voice (what
    Synthesizer V imports), type 1 with one track per voice otherwise. `shift` = {voice: semitones} moves a voice on
    export (a YuE2-octave Vocal line one octave down to where it is sung). Chord symbols are not exported."""
    shift = shift or {}
    bpm = _integer(data.get("bpm"), "Tempo", 1, 1000)
    roll = data.get("roll") or {}
    voices = [v for v in voices if roll.get("tracks", {}).get(v)]
    if not voices:
        raise AbcError("The chosen voices have no notes to export.")
    conductor = [(0, 0, _midi_meta(0x51, (60_000_000 // bpm).to_bytes(3, "big")))]
    previous = None
    for start, meter in zip(roll.get("bar_starts", [0]), roll.get("bar_meters", [])):
        if meter != previous:
            n, d = meter_value(f"{meter[0]}/{meter[1]}")
            conductor.append((start, 0, _midi_meta(0x58, bytes([n, d.bit_length() - 1, 24, 8]))))
            previous = meter
    tracks = []
    for channel, voice in enumerate(voices):
        events = [(0, 0, _midi_meta(0x03, voice.encode()))]
        for note in roll["tracks"][voice]:
            start = _integer(note.get("start"), "Note position", 0, 1 << 28)
            duration = _integer(note.get("duration"), "Note length", 1, 1 << 28)
            pitch = _integer(note.get("pitch") + shift.get(voice, 0), "MIDI pitch", 0, 127)
            events.append((start, 2, bytes([0x90 | channel, pitch, 100])))
            events.append((start + duration, 1, bytes([0x80 | channel, pitch, 0])))  # note-off sorts before a note-on at the same tick
        tracks.append(events)
    if len(tracks) == 1:
        body = [_midi_track(conductor + tracks[0])]
    else:
        body = [_midi_track(conductor)] + [_midi_track(events) for events in tracks]
    return b"MThd" + struct.pack(">IHHH", 6, 0 if len(body) == 1 else 1, len(body), PPQ) + b"".join(body)


def export_vocal_midi(data):
    """FL-YuE2's export: only the Vocal melody, as written."""
    return export_midi(data, ("Vocal",))


# ---- document ----------------------------------------------------------------------------------------------------

def atomic_write(path, data):
    """Write text or bytes through a temporary file and os.replace, so a crash never leaves half a file."""
    tmp = f"{path}.partial"
    with open(tmp, "wb") as f:
        f.write(data.encode("utf-8") if isinstance(data, str) else data)
    os.replace(tmp, path)


class ScoreDocument:
    """One open sheet: the current score, its file, and undo/redo as whole ABC texts (each edit is re-validated)."""

    LIMIT = 300

    def __init__(self):
        self.info, self.path, self.saved_abc = None, None, None
        self.undo_stack, self.redo_stack = [], []

    def load(self, text, path=None):
        self.info = inspect_score(text)
        self.path, self.saved_abc = path, self.info["abc"]
        self.undo_stack, self.redo_stack = [], []
        return self.info

    @property
    def dirty(self):
        return self.info is not None and self.info["abc"] != self.saved_abc

    def _push(self, label):
        self.undo_stack.append((self.info["abc"], label))
        del self.undo_stack[:-self.LIMIT]
        self.redo_stack.clear()

    def commit(self, change, label):
        """Run `change(draft)` on a copy, write it as ABC and make it current. Raises AbcError and keeps the score
        unchanged when the edit cannot be written. -> change's return value."""
        draft = copy.deepcopy(self.info)
        value = change(draft)
        result = build_score(draft)
        if result["abc"] != self.info["abc"]:
            self._push(label)
            self.info = result
        return value

    def replace_text(self, text, label):
        result = inspect_score(text)
        if result["abc"] != self.info["abc"]:
            self._push(label)
            self.info = result

    def _step(self, source, target):
        if not source:
            return None
        text, label = source.pop()
        target.append((self.info["abc"], label))
        self.info = inspect_score(text)
        return label

    def undo(self):
        return self._step(self.undo_stack, self.redo_stack)

    def redo(self):
        return self._step(self.redo_stack, self.undo_stack)

    def save(self, path=None):
        path = path or self.path
        atomic_write(path, self.info["abc"])
        self.path, self.saved_abc = path, self.info["abc"]
        return path
