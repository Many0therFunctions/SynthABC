"""Audio -> the two-voice ABC sheet, with SheetSage2-Refined, inside SynthABC.

    from synthabc.transcribe import Transcriber
    t = Transcriber(model_dir, device="cuda")          # loads once (~1.5 GB of weights)
    abc = t.transcribe("song.opus", cot="full")        # "full": melody + chords; "melody": the melody lines only
    t.warnings                                         # repair notes, if the strict export rejected the sheet

What is bundled here (code only; the weights are a folder you point synthabc.ini at):
  sheetsage2_refined/   anime-song/SheetSage2-Refined, MIT: beats, melody, chords, keys and sections of a whole song,
                        emitted as SheetSage2's event stream
  sheetsage2/           the event tokenizer and ABC exporter of m-a-p/SheetSage2 (YuE2 project code): the writer of the
                        dialect YuE2 was trained on
  events.py, repair.py  the fixes between the two (bar meters, chord names, a lenient rebuild when the strict export
                        rejects a sheet), from Yue2SemanticTokenizer / ai-toolkit's YuE2 extension
The Vocal line is moved up an octave to YuE2's sheet convention unless sung_octave is set (Refined writes the octave
sung; SheetSage2 and YuE2's own sheets write one above it)."""

from __future__ import annotations

import math
import os
import time

# Importing this package stays cheap (the app imports sheet_name at startup): torch, the exporter and the model code
# are imported inside Transcriber, when a transcription actually runs.
COTS = ("full", "melody")


class TranscribeError(RuntimeError):
    """No usable sheet came out of a recording."""


def sheet_name(audio_path: str, cot: str = "full", sung_octave: bool = False) -> str:
    """<song>.<cot>.ss2r[-sung].abc: the names Yue2SemanticTokenizer's transcribe.py uses, so sheets sort together."""
    song = os.path.splitext(os.path.basename(audio_path))[0]
    return f"{song}.{cot}.ss2r{'-sung' if sung_octave else ''}.abc"


class Transcriber:
    def __init__(self, model_dir: str, device: str | None = None, log=None):
        """``model_dir``: SheetSage2-Refined's model folder (config.json, decoder.safetensors, bar_features.safetensors,
        heads/, sheetsage2/model.safetensors); ``device``: cuda | cuda:N | cpu (None: cuda when there is one)."""
        from .sheetsage2_refined.pipeline import SheetSage2Refined
        from .sheetsage2_refined.vocab import FULL_CHORDS

        self.log = log or (lambda text: None)
        if not os.path.isfile(os.path.join(model_dir, "config.json")):
            raise FileNotFoundError(f"{model_dir}: not a SheetSage2-Refined model folder (no config.json); see synthabc.ini [models]")
        t0 = time.time()
        self.refined = SheetSage2Refined.load(model_dir, device)
        self.chords = frozenset(FULL_CHORDS)
        self.sample_rate = self.refined.model.sample_rate
        self.warnings: list[str] = []
        self.log(f"SheetSage2-Refined loaded from {model_dir} on {next(self.refined.model.parameters()).device} in {time.time() - t0:.1f} s")

    def events(self, audio_path: str) -> tuple[list, float]:
        """The transcriber's event stream for a recording (fit to the exporter's grid), and the recording's length."""
        import numpy as np
        import torch

        from .. import audio as A
        from .. import config as C
        from .events import fit_bar_meters, sheetsage2_chord

        samples = A.decode(audio_path)                        # float32 [n, 2] at the app's rate
        mono = samples.mean(axis=1).astype(np.float32)
        if C.SAMPLE_RATE != self.sample_rate:
            from scipy.signal import resample_poly

            g = math.gcd(C.SAMPLE_RATE, self.sample_rate)
            mono = resample_poly(mono, self.sample_rate // g, C.SAMPLE_RATE // g).astype(np.float32)
        duration = len(mono) / self.sample_rate
        self.log(f"{os.path.basename(audio_path)}: {duration:.1f} s, transcribing…")
        t0 = time.time()
        events = fit_bar_meters(self.refined.transcribe([torch.from_numpy(mono)])[0])
        for event in events:
            if "chord" in event["values"]:
                event["values"]["chord"] = sheetsage2_chord(event["values"]["chord"], self.chords)
        self.log(f"  {len(events)} events in {time.time() - t0:.1f} s")
        return events, duration

    def abc_from_events(self, events: list, duration: float, cot: str = "full", sung_octave: bool = False) -> str:
        from ..score import shift_voice_octaves
        from . import sheetsage2
        from .repair import AbcRepairError, repair_abc

        if cot not in COTS:
            raise ValueError(f"cot must be one of {COTS}, not {cot!r}")
        result = sheetsage2.export(events, duration, melody_only=cot == "melody")
        abc = (result.get("abc") or "").strip()
        if not abc:
            error = result.get("abc_error") or "unknown reason"
            try:
                abc, summary = repair_abc(result, melody_only=cot == "melody")
            except AbcRepairError as exc:
                raise TranscribeError(f"no usable sheet: {error}; repair failed: {exc}") from exc
            self.warnings.append(f"sheet repaired ({error}): {summary}")
            self.log(f"  {self.warnings[-1]}")
        abc = abc.rstrip("\n") + "\n"
        return abc if sung_octave else shift_voice_octaves(abc, "Vocal", 1)

    def transcribe(self, audio_path: str, cot: str = "full", sung_octave: bool = False) -> str:
        events, duration = self.events(audio_path)
        return self.abc_from_events(events, duration, cot, sung_octave)
