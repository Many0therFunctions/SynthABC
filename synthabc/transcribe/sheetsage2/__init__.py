"""SheetSage2's event tokenizer and ABC exporter (m-a-p/SheetSage2 inference code, the files the exporter needs; the
model itself is not here). Refined emits SheetSage2's event stream, and this exporter writes the two-voice ABC dialect
YuE2 was trained on. The tokenizer is built from config.json alone: the exporter only reads its field order."""

import json
import os
from functools import lru_cache

from ..shims import install_shims

install_shims()  # before tokenization_sheetsage2 imports mir_eval.chord

from . import exports_sheetsage2 as exports  # noqa: E402
from .tokenization_sheetsage2 import SheetSage2Tokenizer  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


@lru_cache(maxsize=1)
def tokenizer() -> SheetSage2Tokenizer:
    with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    return SheetSage2Tokenizer(cfg["input_audio_length"], cfg["time_hz"], cfg["tokenizer_schema_version"],
                               expected_fingerprint=cfg["tokenizer_fingerprint"])


def export(events: list, duration: float, melody_only: bool = False) -> dict:
    """An event stream -> the exporter's result: ``abc`` (None when the strict export rejected the sheet, then
    ``abc_error`` says why), plus ``events`` and ``duration_seconds`` for the repair."""
    exported = exports.export_result({"events": events}, tokenizer(), duration=duration, melody_only=melody_only)
    payload = exported.pop("payload")
    return {**exported, **payload, "events": events, "duration_seconds": duration}
