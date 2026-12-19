"""Score model tests: FL-YuE2's score editor tests (ported) plus SynthABC's extensions.

  <gpt env python> -m pytest SynthABC/tests -q
"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from synthabc import score as S  # noqa: E402
from synthabc.abc_score import AbcError  # noqa: E402
from synthabc.score import DEFAULT_SCORE, build_score, inspect_score  # noqa: E402


SHEETSAGE_STYLE = '''X:1
T:
M:1/8
L:1/32
Q:1/4=166
V: Vocal clef=treble name="Vocal Melody" snm="Vocal"
V: Ins clef=treble name="Ins Melody" snm="Inst."
K:Cm
% intro
V: Vocal
"Cm"z4|
V: Ins
^^f2f2|
V: Vocal
M:4/4
"Cm"c8e8g16|Z|"G"g32|
V: Ins
M:4/4
C32|E,32|G,32|
% chorus
% chorus two
V: Vocal
K:C
"C"c8e8g8e8|"Am"z24[K:Am]a8|
V: Ins
K:C
C32|z24[K:Am]A,8|
V: Vocal
M:1/4
z8|
V: Ins
M:1/4
z8|
'''

VOCALS_ONLY = '''X:1
T:
M:4/4
L:1/16
Q:1/4=135
V: Vocal clef=treble name="Vocal Melody" snm="Vocal"
K:G#m
% intro
V: Vocal
"G#m"z8"C#m"z8|"D#"z8"C#m"z4"D#"z4|
% verse
V: Vocal
"G#m"z2G2G2G4G2G2G2-|"G#m"G2G2G2G4G2G2A2|
'''


def _melody(info):
    return {name: sorted((n["start"], n["duration"], n["pitch"]) for n in notes) for name, notes in info["roll"]["tracks"].items()}


def _changed_lines(a, b):
    return [pair for pair in zip(a.splitlines(), b.splitlines()) if pair[0] != pair[1]]


def _edit(text, change):
    data = copy.deepcopy(inspect_score(text))
    change(data)
    return build_score(data)


# ---- ported from ComfyUI-FL-YuE2 tests/test_score_editor.py -------------------------------------------------------

def test_default_instrumental():
    info = inspect_score(DEFAULT_SCORE)
    assert info["bars"] == 8
    assert info["seconds"] == pytest.approx(32 * 60 / 88)
    assert info["instrumental"]
    assert [s["name"] for s in info["sections"]] == ["verse", "outro"]


@pytest.mark.parametrize("before,after,message", [
    ("E2A2c4B2A2G4", "E2A2c4B2A2G2", "duration"),
    ('"Am7"z16', '"Cmaj9"z16', "unsupported chord"),
    ("A8z8", "A8-A8-", "unresolved tie"),
    ("A8z8", "A8-B8", "tie changes pitch"),
    ("A8z8", "[ACE]16", "unsupported token"),
    ("A8z8", '"Am7"A8z8', "Native chord symbols belong in Vocal"),
])
def test_invalid_scores_fail(before, after, message):
    with pytest.raises(AbcError, match=message):
        inspect_score(DEFAULT_SCORE.replace(before, after))


def test_unedited_save_reproduces_native_text_byte_for_byte():
    info = inspect_score(SHEETSAGE_STYLE)
    assert [key for _, key in info["roll"]["key_changes"]] == ["Cm", "C", "Am"]
    assert [s["name"] for s in info["roll"]["sections"]] == ["intro", "chorus two"]
    assert build_score(info)["abc"] == SHEETSAGE_STYLE


def test_edit_rewrites_only_the_edited_bar():
    info = inspect_score(SHEETSAGE_STYLE)
    data = copy.deepcopy(info)
    note = next(n for n in data["roll"]["tracks"]["Vocal"] if n["start"] >= data["roll"]["key_changes"][1][0])
    note["pitch"] += 1
    result = build_score(data)
    assert _changed_lines(SHEETSAGE_STYLE, result["abc"]) == [('"C"c8e8g8e8|"Am"z24[K:Am]a8|', '"C"^c8e8g8e8|"Am"z24[K:Am]a8|')]
    assert _melody(result) == _melody(data)


def test_rewritten_bar_follows_the_bar_accidental_carry():
    data = inspect_score(DEFAULT_SCORE)
    data["roll"]["tracks"]["Vocal"] = [{"start": 0, "duration": 256, "pitch": 73}, {"start": 256, "duration": 256, "pitch": 72},
                                       {"start": 512, "duration": 256, "pitch": 84}]
    result = build_score(data)
    assert '"Am7"^c4=c4c\'4z4|' in result["abc"]


def test_compressed_rests_expand_for_grid():
    score = DEFAULT_SCORE.replace('"Am7"z16|"Dm7"z16|"G7"z16|"Cmaj7"z16|', "Z4|")
    assert inspect_score(score)["sections"][0]["vocal"] == ["Z"] * 4


def test_windows_newlines_and_trailing_space():
    assert inspect_score(DEFAULT_SCORE.replace("\n", "\r\n") + "\r\n")["abc"] == DEFAULT_SCORE


def test_ties_across_bars_and_chord_changes():
    data = inspect_score(DEFAULT_SCORE)
    data["roll"]["tracks"]["Vocal"] = [{"start": 64, "duration": 2304, "pitch": 66}]
    data["roll"]["chords"].append({"start": 320, "symbol": "D7"})
    result = build_score(data)
    assert result["roll"]["tracks"] == data["roll"]["tracks"]


@pytest.mark.parametrize("note,message", [
    ({"start": 1, "duration": 256, "pitch": 60}, "overlap"),
    ({"start": 8190, "duration": 256, "pitch": 60}, "past the end"),
    ({"start": 8000, "duration": 64, "pitch": 128}, "MIDI pitch"),
])
def test_rejects_invalid_notes(note, message):
    data = inspect_score(DEFAULT_SCORE)
    data["roll"]["tracks"]["Ins"].append(note)
    with pytest.raises(AbcError, match=message):
        build_score(data)


def test_structure_edit_keeps_meter_and_key_changes():
    info = inspect_score(SHEETSAGE_STYLE)
    result = _edit(SHEETSAGE_STYLE, lambda data: S.duplicate_section(data, 1))
    assert result["abc"].startswith(SHEETSAGE_STYLE)
    assert [key for _, key in result["roll"]["key_changes"]] == ["Cm", "C", "Am", "C", "Am"]
    assert result["roll"]["bar_meters"] == info["roll"]["bar_meters"] + info["roll"]["bar_meters"][4:]


def test_midi_export_is_a_valid_note_stream():
    info = inspect_score(SHEETSAGE_STYLE)
    midi = S.export_vocal_midi({"bpm": info["bpm"], "roll": info["roll"]})
    assert midi[:4] == b"MThd" and midi[14:18] == b"MTrk"
    track = midi[22:]
    assert track.count(b"\xFF\x58\x04") == 3
    ons = [i for i in range(len(track) - 2) if track[i] == 0x90 and track[i + 2] == 100]
    assert len(ons) == len(info["roll"]["tracks"]["Vocal"])
    two = S.export_midi(info, ("Vocal", "Ins"), {"Vocal": -12})
    assert two[8:14] == b"\x00\x01\x00\x03\x01\x00"     # type 1, conductor + 2 tracks, PPQ 256


# ---- SynthABC extensions ------------------------------------------------------------------------------------------

def test_vocals_only_sheet_round_trips_and_grows_an_ins_voice():
    info = inspect_score(VOCALS_ONLY)
    assert info["voices"] == ["Vocal"]
    assert info["roll"]["tracks"]["Ins"] == []
    assert build_score(info)["abc"] == VOCALS_ONLY
    result = _edit(VOCALS_ONLY, lambda d: d["roll"]["tracks"]["Ins"].append({"start": 0, "duration": 512, "pitch": 60}))
    assert result["voices"] == ["Vocal", "Ins"]
    assert _changed_lines(VOCALS_ONLY, result["abc"])[0] == ("K:G#m", 'V: Ins clef=treble name="Ins Melody" snm="Inst."')
    assert result["roll"]["tracks"]["Vocal"] == info["roll"]["tracks"]["Vocal"]


def test_titled_sheet_keeps_its_title():
    text = DEFAULT_SCORE.replace("T:\n", "T:My song\n")
    assert build_score(inspect_score(text))["abc"] == text


def test_octave_shift_is_textual_and_reversible():
    up = S.shift_voice_octaves(SHEETSAGE_STYLE, "Vocal", 1)
    info, moved = inspect_score(SHEETSAGE_STYLE), inspect_score(up)
    assert [n["pitch"] + 12 for n in info["roll"]["tracks"]["Vocal"]] == [n["pitch"] for n in moved["roll"]["tracks"]["Vocal"]]
    assert moved["roll"]["tracks"]["Ins"] == info["roll"]["tracks"]["Ins"]
    assert '"C"c\'8e\'8g\'8e\'8|"Am"z24[K:Am]a\'8|' in up
    assert S.shift_voice_octaves(up, "Vocal", -1) == SHEETSAGE_STYLE


def test_carve_trims_overlapped_notes():
    notes = [{"start": 0, "duration": 100, "pitch": 60}, {"start": 100, "duration": 100, "pitch": 62},
             {"start": 200, "duration": 300, "pitch": 64}]
    out, touched = S.carve(notes, [{"start": 50, "duration": 100, "pitch": 70}, {"start": 300, "duration": 50, "pitch": 71}])
    assert [(n["start"], n["duration"], n["pitch"]) for n in out] == [
        (0, 50, 60), (50, 100, 70), (150, 50, 62), (200, 100, 64), (300, 50, 71), (350, 150, 64)]
    assert touched == 3


def test_place_and_move_between_voices():
    def change(data):
        S.place_notes(data, "Ins", {0}, [{"start": 0, "duration": 64, "pitch": 76}])
        S.move_to_voice(data, "Ins", {0}, "Vocal")
    result = _edit(DEFAULT_SCORE, change)
    assert result["roll"]["tracks"]["Vocal"] == [{"start": 0, "duration": 64, "pitch": 76}]
    assert result["roll"]["tracks"]["Ins"][0]["start"] == 128


def test_transpose_moves_notes_chords_and_keys():
    info = inspect_score(SHEETSAGE_STYLE)
    result = _edit(SHEETSAGE_STYLE, lambda d: S.transpose_score(d, "Dm"))
    assert [k for _, k in result["roll"]["key_changes"]] == ["Dm", "D", "Bm"]
    assert [n["pitch"] - 2 for n in result["roll"]["tracks"]["Vocal"]] == [n["pitch"] for n in info["roll"]["tracks"]["Vocal"]]
    assert [c["symbol"] for c in result["roll"]["chords"]][:2] == ["Dm", "Dm"]


def test_bar_and_section_edits():
    base = inspect_score(DEFAULT_SCORE)
    added = _edit(DEFAULT_SCORE, lambda d: S.add_bar(d, 0))
    assert added["bars"] == 9 and added["roll"]["sections"][0]["bars"] == 5
    inserted = _edit(DEFAULT_SCORE, lambda d: S.insert_bar(d, 0))
    assert inserted["roll"]["tracks"]["Ins"][0]["start"] == 1024
    deleted = _edit(DEFAULT_SCORE, lambda d: S.delete_bar(d, 0))
    assert deleted["bars"] == 7 and deleted["roll"]["tracks"]["Ins"][0]["pitch"] == 65
    moved = _edit(DEFAULT_SCORE, lambda d: S.move_section(d, 1, -1))
    assert [s["name"] for s in moved["sections"]] == ["outro", "verse"]
    split = _edit(DEFAULT_SCORE, lambda d: S.split_section(d, 2, "pre-chorus"))
    assert [(s["name"], s["bars"]) for s in split["roll"]["sections"]] == [("verse", 2), ("pre-chorus", 2), ("outro", 4)]
    merged = _edit(split["abc"], lambda d: S.merge_section(d, 1))
    assert [(s["name"], s["bars"]) for s in merged["roll"]["sections"]] == [("verse", 4), ("outro", 4)]
    renamed = _edit(DEFAULT_SCORE, lambda d: S.rename_section(d, 1, "coda"))
    assert renamed["abc"] == DEFAULT_SCORE.replace("% outro", "% coda")
    removed = _edit(DEFAULT_SCORE, lambda d: S.remove_section(d, 0))
    outro = [n for n in _melody(base)["Ins"] if n[0] >= 4 * 1024]
    assert removed["bars"] == 4 and _melody(removed)["Ins"] == [(t - 4 * 1024, d, p) for t, d, p in outro]


def test_meter_change_keeps_fitting_music_and_rejects_overflow():
    text = DEFAULT_SCORE.replace('A8z8|', 'A8z8|')
    widened = _edit(text, lambda d: S.set_bar_meter(d, 7, [6, 4]))
    assert widened["roll"]["bar_meters"][7] == [6, 4] and widened["roll"]["total_ticks"] == 7 * 1024 + 1536
    with pytest.raises(AbcError, match="past its new time signature"):
        _edit(text, lambda d: S.set_bar_meter(d, 0, [2, 4]))


def test_key_change_respells_without_moving_notes():
    info = inspect_score(DEFAULT_SCORE)
    result = _edit(DEFAULT_SCORE, lambda d: S.set_key_change(d, 4096, "E"))
    assert [k for _, k in result["roll"]["key_changes"]] == ["Am", "E"]
    assert result["roll"]["tracks"] == info["roll"]["tracks"]
    back = _edit(result["abc"], lambda d: S.set_key_change(d, 4096, None))
    assert back["roll"]["key_changes"] == [[0, "Am"]]


def test_document_undo_redo():
    doc = S.ScoreDocument()
    doc.load(DEFAULT_SCORE)
    assert not doc.dirty
    doc.commit(lambda d: S.set_chord(d, 0, "C"), "chord")
    assert doc.dirty and doc.info["roll"]["chords"][0]["symbol"] == "C"
    with pytest.raises(AbcError):
        doc.commit(lambda d: S.set_chord(d, 0, "Cmaj13"), "bad chord")
    assert doc.undo() == "chord" and doc.info["abc"] == DEFAULT_SCORE
    assert doc.redo() == "chord" and doc.info["roll"]["chords"][0]["symbol"] == "C"
