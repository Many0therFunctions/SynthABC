"""A minted track's abc_tokens.npy <-> ABC text (synthabc/tokens.py). The round trip needs the YuE2 tokenizer named in
synthabc.ini (skipped without it) and the tokenizers package."""
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from synthabc import config as C  # noqa: E402
from synthabc import tokens as T  # noqa: E402
from synthabc.score import DEFAULT_SCORE  # noqa: E402


def track(tmp_path, ids):
    folder = tmp_path / "corpus" / "tracks" / "song__full_s1"
    folder.mkdir(parents=True)
    np.save(folder / T.TOKENS_FILE, np.asarray(ids, dtype=np.int32))
    (folder / "audio.flac").write_bytes(b"")
    return folder


def test_track_folder_from_folder_or_any_file(tmp_path):
    folder = track(tmp_path, [])
    for given in (folder, folder / T.TOKENS_FILE, folder / "audio.flac", folder / "score.abc"):
        assert T.track_folder(str(given)) == str(folder)
    assert T.track_folder(str(tmp_path)) is None
    assert T.track_folder(str(tmp_path / "song.abc")) is None


def test_read_ids_rejects_other_arrays(tmp_path):
    bad = tmp_path / T.TOKENS_FILE
    np.save(bad, np.zeros((2, 3), dtype=np.int32))
    with pytest.raises(T.TokensError):
        T.read_ids(str(bad))
    np.save(bad, np.zeros(4, dtype=np.float32))
    with pytest.raises(T.TokensError):
        T.read_ids(str(bad))
    np.save(bad, np.zeros(0, dtype=np.int32))
    assert T.read_ids(str(bad)) == []          # a cot-off track: nothing to decode, not an error


@pytest.fixture
def yue2_tokenizer():
    pytest.importorskip("tokenizers")
    if not os.path.isfile(C.yue2_tokenizer_path()):
        pytest.skip(f"no YuE2 tokenizer at {C.yue2_tokenizer_path()} (synthabc.ini [models] yue2_tokenizer)")
    return T.tokenizer()


def test_round_trip(yue2_tokenizer, tmp_path):
    ids = T.encode(DEFAULT_SCORE)
    assert ids and all(isinstance(i, int) for i in ids)
    folder = track(tmp_path, ids)
    assert T.sheet_from_tokens(str(folder / T.TOKENS_FILE)) == DEFAULT_SCORE


def test_cli_writes_score_and_keeps_existing(yue2_tokenizer, tmp_path, capsys):
    folder = track(tmp_path, T.encode(DEFAULT_SCORE))
    assert T.main([str(folder)]) == 0
    assert (folder / T.SCORE_FILE).read_text(encoding="utf-8") == DEFAULT_SCORE
    (folder / T.SCORE_FILE).write_text("edited", encoding="utf-8")
    assert T.main([str(folder / T.TOKENS_FILE)]) == 0
    assert (folder / T.SCORE_FILE).read_text(encoding="utf-8") == "edited"
    assert T.main([str(folder), "--overwrite"]) == 0
    assert (folder / T.SCORE_FILE).read_text(encoding="utf-8") == DEFAULT_SCORE
    empty = track(tmp_path / "off", [])
    assert T.main([str(empty), str(tmp_path)]) == 1                    # not a track folder -> failure; empty ids -> a note
    assert not (empty / T.SCORE_FILE).exists()
    assert "minted without a sheet" in capsys.readouterr().out
