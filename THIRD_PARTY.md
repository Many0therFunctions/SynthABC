# Third-party code and models in SynthABC

Code bundled under `synthabc/transcribe/`:

| Folder | What | Where from | License |
|---|---|---|---|
| `sheetsage2_refined/` | SheetSage2-Refined: beats, melody, chords, keys, sections of a whole song (the transcriber) | https://github.com/anime-song/SheetSage2-Refined (v0.5.2) | MIT (`sheetsage2_refined/LICENSE`) |
| `sheetsage2/` | SheetSage2's event tokenizer and ABC exporter (the files the exporter needs; not the model) | https://huggingface.co/m-a-p/SheetSage2 (YuE2 project, code at https://github.com/multimodal-art-projection/YuE) | Apache-2.0 for the project's code; the HF repo as a whole is tagged CC BY-NC 4.0 |
| `events.py`, `repair.py`, `shims/` | bar-meter and chord-name fixes, lenient ABC rebuild, mir_eval / pretty_midi stand-ins | Yue2SemanticTokenizer (this project), also in ai-toolkit's YuE2 extension | as this project |

The score model (`synthabc/abc_score.py`, `synthabc/score.py`) is adapted from ComfyUI-FL-YuE2 (Apache-2.0).

Model weights bundled under `sheetsage2_refined/` (`synthabc.ini` `[models] refined`):

| File | What | Where from | License |
|---|---|---|---|
| `config.json`, `decoder.safetensors`, `bar_features.safetensors`, `heads/*.safetensors` | SheetSage2-Refined 0.5: the fine-tuned decoder and its rescoring heads | https://huggingface.co/anime-song/SheetSage2-Refined | CC BY-NC 4.0 (non-commercial, with attribution) |
| `sheetsage2/model.safetensors` | SheetSage2's encoder, layer mix and projection, which Refined runs on | https://huggingface.co/m-a-p/SheetSage2 | CC BY-NC 4.0 |

`models/yue2_tokenizer.json` (`[models] yue2_tokenizer`) is YuE2's text tokenizer as embedded in the YuE2 checkpoint:
the Qwen2 BPE vocabulary (Qwen's tokenizer files are Apache-2.0; YuE2's own terms are the checkpoint's). It only
decodes a minted track's `abc_tokens.npy`; no model runs.

Look and feel after Synthesizer V Studio; no code from it.
