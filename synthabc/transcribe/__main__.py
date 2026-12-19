"""Transcribe recordings into ABC sheets with the bundled SheetSage2-Refined; what SynthABC's Auto-Process runs.

  python -m synthabc.transcribe song.opus [more ...]            # -> <out>/<song>.full.ss2r.abc (out: synthabc.ini [transcribe])
  python -m synthabc.transcribe song.opus --cot melody          # notes only, no chord symbols
  python -m synthabc.transcribe song.opus --sung-octave         # Vocal line left where it is sung (-sung sheet)
  python -m synthabc.transcribe song.opus --sidecar             # -> song.abc beside the recording (what ai-toolkit and
                                                                #    mint use instead of transcribing; kept unless --overwrite)
  python -m synthabc.transcribe song.opus --out DIR --device cuda:0
Run from the SynthABC folder (or with it on PYTHONPATH). Prints one line per step; the last line names each sheet."""

import argparse
import os
import sys

from .. import config as C
from . import COTS, TranscribeError, Transcriber, sheet_name


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m synthabc.transcribe", description="Audio -> ABC lead sheet (SheetSage2-Refined)")
    ap.add_argument("audio", nargs="+", help="recordings")
    ap.add_argument("--cot", default="full", choices=COTS, help="full = melody + chord symbols (default); melody = notes only")
    ap.add_argument("--sung-octave", action="store_true", help="leave the Vocal line in the octave sung (not YuE2's sheet octave)")
    ap.add_argument("--sidecar", action="store_true", help="write <song>.abc beside the recording instead of into --out")
    ap.add_argument("--out", default=None, help=f"folder for <song>.<cot>.ss2r[-sung].abc (default: synthabc.ini [transcribe] out_dir = {C.sheets_dir()})")
    ap.add_argument("--overwrite", action="store_true", help="replace a sheet that is already there (a sidecar may be hand-edited: kept without this)")
    ap.add_argument("--model", default=None, help=f"SheetSage2-Refined model folder (default: synthabc.ini [models] refined = {C.refined_dir()})")
    ap.add_argument("--device", default=None, help=f"cuda | cuda:N | cpu (default: synthabc.ini [compute] device = {C.device()})")
    args = ap.parse_args(argv)

    missing = [p for p in args.audio if not os.path.isfile(p)]
    if missing:
        sys.exit("not found: " + ", ".join(missing))
    out = args.out or C.sheets_dir()
    if not args.sidecar:
        os.makedirs(out, exist_ok=True)
    C.apply_cuda_visible_devices()
    transcriber = Transcriber(args.model or C.refined_dir(), args.device or C.device(), log=lambda t: print(t, flush=True))
    failed = 0
    for path in args.audio:
        dst = os.path.splitext(path)[0] + ".abc" if args.sidecar else os.path.join(out, sheet_name(path, args.cot, args.sung_octave))
        if os.path.exists(dst) and not args.overwrite:
            print(f"{os.path.basename(path)}: {dst} exists, kept (--overwrite to write it again)", flush=True)
            continue
        try:
            abc = transcriber.transcribe(path, args.cot, args.sung_octave)
        except (TranscribeError, ValueError, OSError) as error:
            print(f"{os.path.basename(path)}: FAILED: {error}", flush=True)
            failed += 1
            continue
        tmp = dst + ".partial"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(abc)
        os.replace(tmp, dst)
        head = {line[0]: line[2:].strip() for line in abc.splitlines() if len(line) > 1 and line[1] == ":" and line[0] in "MLQK"}
        print(f"{os.path.basename(path)}: wrote {abc.count('|')} bar lines (M:{head.get('M', '?')} Q:{head.get('Q', '?')} "
              f"K:{head.get('K', '?')}), Vocal line {'as sung' if args.sung_octave else 'in YuE2 sheet octave'} -> {dst}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
