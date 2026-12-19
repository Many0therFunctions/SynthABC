"""Fixes to a SheetSage2-Refined event stream before SheetSage2's exporter reads it (from Yue2SemanticTokenizer's
yue2sem/model/tokenizer.py; ai-toolkit's YuE2 extension applies the same two)."""

from fractions import Fraction


def sheetsage2_chord(label: str, chords) -> str:
    """A SheetSage2-Refined chord label (mir_eval syntax over its 62 qualities and any bass, e.g. ``F:maj7(9)``) -> the
    nearest label in SheetSage2's own chord vocabulary (``chords``: sheetsage2_refined.vocab.FULL_CHORDS), the only ones
    the exporter can spell and the dialect YuE2's sheets were written in. Tensions in parentheses are dropped (maj7(9)
    -> maj7; a sus4 keeps its b7, which SheetSage2 has as sus4(b7)), a power chord reads as maj, and a bass SheetSage2
    has no inversion for reads as root position."""
    if label in chords or label in ("N", "X"):
        return label
    root, _, rest = label.partition(":")
    body, _, bass = rest.partition("/")
    shorthand, _, tensions = body.partition("(")
    quality = {"5": "maj"}.get(shorthand, shorthand)
    if quality == "sus4" and "b7" in tensions.rstrip(")").split(","):
        quality = "sus4(b7)"
    for candidate in ((f"{root}:{quality}/{bass}",) if bass else ()) + (f"{root}:{quality}",):
        if candidate in chords:
            return candidate
    raise ValueError(f"SheetSage2-Refined chord {label!r} has no counterpart in SheetSage2's chord vocabulary")


def fit_bar_meters(events: list) -> list:
    """Refined counts each bar's beats from its own downbeats (eighth position 0) but can leave the declared meter too
    short for them: a (3, 8) meter over bars of six eighths, or a 4/4 bar with a fifth beat. The exporter rejects every
    such row. A bar whose positions do not fit its meter gets a meter that holds them (same denominator, numerator =
    its last beat + 1), and the declared meter is restored on the next downbeat; bars that fit are left as they are.
    Rows off the denominator's grid, and bars whose meter changes inside them, are left for the repair. Edits
    ``events`` in place and returns it."""
    bars, meter = [], None                      # per bar: (meter in effect, rhythm) for each beat row, as the exporter reads them
    for event in events:
        rhythm = event["values"].get("rhythm") or {}
        meter = tuple(rhythm["meter"]) if "meter" in rhythm else meter
        if rhythm.get("eighth_position") is None or meter is None:
            continue
        if rhythm["eighth_position"] == 0 or not bars:
            bars.append([])
        bars[-1].append((meter, rhythm))
    widened = False
    for bar in bars:
        (num, den), first = bar[0]
        if widened and "meter" not in first:
            first["meter"] = (num, den)         # the meter in effect again after a widened bar
        widened = False
        if len({m for m, _ in bar}) > 1:
            continue
        beats = [Fraction(int(rhythm["eighth_position"]) * den, 8) for _, rhythm in bar]
        if any(b.denominator != 1 for b in beats) or all(0 <= b < num for b in beats):
            continue
        first["meter"], widened = (int(max(beats)) + 1, den), True
    return events
