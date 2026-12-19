"""A minted track's ``abc_tokens.npy`` <-> ABC text: the sheet exactly as YuE2's AR saw it.

A track folder (``datasets/<corpus>/tracks/<id>/``, written by mint.py / write_track) holds ``audio.flac``, ``semantic.npy``,
``latent.npy``, ``request.json`` / ``item.json`` / ``result.json``, and the sheet twice: ``score.abc`` (text) and ``abc_tokens.npy``
(the ids of that text in YuE2's text tokenizer, the Qwen BPE, int32). Both are optional; a track minted without a sheet
(``cot`` off) has an EMPTY ``abc_tokens.npy`` and nothing to read. Decoding the ids gives the text back byte for byte (byte-level
BPE round-trips; 212 of 212 tracks on 2026-12-03), so a track whose ``score.abc`` is missing opens from its ids.

The tokenizer comes from ``synthabc.ini`` ``[models] yue2_tokenizer``: a ``tokenizer.json``, or the YuE2 checkpoint
(``.safetensors``), from which only its ``text_encoders.yue2_tokenizer_json`` tensor is read.

  python -m synthabc.tokens <track folder | abc_tokens.npy> [more ...] [--overwrite]    # -> score.abc beside the ids
"""

import json
import os
import sys

import numpy as np

from . import config as C

TOKENS_FILE = "abc_tokens.npy"
SCORE_FILE = "score.abc"
TRACK_MARKERS = (TOKENS_FILE, "request.json", "result.json")      # a folder with any of these is a track folder


class TokensError(ValueError):
    """abc_tokens.npy that is not a 1-D array of ids in YuE2's text vocabulary, or no tokenizer to read it with."""


def track_folder(path):
    """The track folder ``path`` names (the folder itself, or one of its files: abc_tokens.npy, audio.flac, result.json...), or
    None when it is not inside one."""
    folder = path if os.path.isdir(path) else os.path.dirname(os.path.abspath(path))
    return folder if any(os.path.exists(os.path.join(folder, m)) for m in TRACK_MARKERS) else None


_tokenizer = None


def tokenizer():
    """YuE2's text tokenizer, loaded once from the ini (a tokenizer.json, or the YuE2 checkpoint it is embedded in)."""
    global _tokenizer
    if _tokenizer is None:
        from tokenizers import Tokenizer

        path = C.yue2_tokenizer_path()
        if not os.path.isfile(path):
            raise TokensError(f"No YuE2 text tokenizer at {path}: put tokenizer.json there, or point [models] yue2_tokenizer "
                              f"in {C.INI_FILE} at it or at the YuE2 checkpoint (.safetensors).")
        if path.lower().endswith(".safetensors"):
            from safetensors import safe_open

            with safe_open(path, framework="np") as f:
                if C.TOKENIZER_TENSOR not in f.keys():
                    raise TokensError(f"{path} has no {C.TOKENIZER_TENSOR}: not a YuE2 checkpoint")
                text = f.get_tensor(C.TOKENIZER_TENSOR).tobytes().decode("utf-8")
        else:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        _tokenizer = Tokenizer.from_str(text)
    return _tokenizer


def extract_tokenizer(checkpoint, dst):
    """Copy the tokenizer out of a YuE2 checkpoint into ``dst`` (tokenizer.json), so the checkpoint need not stay reachable."""
    from safetensors import safe_open

    from .score import atomic_write

    with safe_open(checkpoint, framework="np") as f:
        if C.TOKENIZER_TENSOR not in f.keys():
            raise TokensError(f"{checkpoint} has no {C.TOKENIZER_TENSOR}: not a YuE2 checkpoint")
        raw = f.get_tensor(C.TOKENIZER_TENSOR).tobytes()
    json.loads(raw)                                   # a JSON document, before it is kept
    atomic_write(dst, raw)


def read_ids(path):
    """abc_tokens.npy -> list of ids. Empty for a track minted without a sheet."""
    try:
        ids = np.load(path, allow_pickle=False)
    except (OSError, ValueError) as error:
        raise TokensError(f"Cannot read {path}: {error}") from error
    if ids.ndim != 1 or ids.dtype.kind not in "iu":
        raise TokensError(f"{path}: expected a 1-D integer array, got {ids.dtype} {ids.shape}")
    if len(ids) and (int(ids.min()) < 0 or int(ids.max()) >= tokenizer().get_vocab_size()):
        raise TokensError(f"{path}: ids {int(ids.min())}..{int(ids.max())} are outside YuE2's text vocabulary")
    return [int(v) for v in ids]


def decode(ids):
    return tokenizer().decode(list(ids), skip_special_tokens=True)


def encode(text):
    """ABC text -> the ids the AR would see (NFC-normalised first, as the mint does)."""
    import unicodedata

    return tokenizer().encode(unicodedata.normalize("NFC", text)).ids


def sheet_from_tokens(path):
    """The ABC text behind a track's abc_tokens.npy ('' when the track was minted without a sheet)."""
    return decode(read_ids(path))


def main(argv=None):
    import argparse

    from .score import atomic_write

    ap = argparse.ArgumentParser(prog="python -m synthabc.tokens", description="abc_tokens.npy -> score.abc (the sheet as YuE2's AR saw it)")
    ap.add_argument("track", nargs="+", help="track folders or abc_tokens.npy files")
    ap.add_argument("--overwrite", action="store_true", help="replace a score.abc that is already there")
    ap.add_argument("--extract", metavar="CHECKPOINT", help="first copy the tokenizer out of this YuE2 checkpoint into the ini's tokenizer.json path")
    args = ap.parse_args(argv)
    if args.extract:
        extract_tokenizer(args.extract, C.yue2_tokenizer_path())
        print(f"tokenizer written: {C.yue2_tokenizer_path()}", flush=True)
    failed = 0
    for given in args.track:
        folder = track_folder(given)
        if folder is None:
            print(f"{given}: not a track folder (no {' / '.join(TRACK_MARKERS)})", flush=True)
            failed += 1
            continue
        dst, src = os.path.join(folder, SCORE_FILE), os.path.join(folder, TOKENS_FILE)
        if os.path.exists(dst) and not args.overwrite:
            print(f"{os.path.basename(folder)}: {SCORE_FILE} exists, kept (--overwrite to write it again)", flush=True)
            continue
        try:
            abc = sheet_from_tokens(src)
        except TokensError as error:
            print(f"{os.path.basename(folder)}: FAILED: {error}", flush=True)
            failed += 1
            continue
        if not abc:
            print(f"{os.path.basename(folder)}: minted without a sheet (empty {TOKENS_FILE}); transcribe its audio instead", flush=True)
            continue
        atomic_write(dst, abc)
        print(f"{os.path.basename(folder)}: {len(abc.splitlines())} lines, {abc.count('|')} bar lines -> {dst}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
