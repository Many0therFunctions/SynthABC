# SynthABC

A Synthesizer V-style piano roll for the two-voice ABC sheets that YuE2 (and Ace Music Flash apparently) writes and SheetSage2 /
SheetSage2-Refined export: a big window to fix a transcription against the recording it came from. SynthABC is the python launcher binary only built for linux. Cuz we can't trust windows anymore. Strange times, huh?

![UI example](SynthABC-UI.png)

```bash
SynthABC/SynthABC                                      # the double-clickable binary (also in the app menu as SynthABC)
SynthABC/SynthABC path/to/song.abc                     # the recording is found by the sheet's name
SynthABC/SynthABC datasets/minted_ours/tracks/<id>     # a minted track: its score.abc (or abc_tokens.npy) + audio.flac
SynthABC/synthabc.sh song.abc --audio song.opus vocals.wav    # same thing from a terminal
```

Runs in a conda env with PySide6, numpy, scipy, soundfile and PyAV (torch + torchaudio + safetensors for the bundled
transcriber and the optional pitch spectrogram, on the GPU named in `synthabc.ini`): `pip install -r requirements.txt`;
the env's name is in `launcher/config.ini` (`gpt` by default). Nothing is downloaded: the SheetSage2-Refined weights
are in the folder (`sheetsage2_refined/`).

**Launcher.** `SynthABC/SynthABC` is a 21 MB PyInstaller bootstrap (the thin-launcher pattern), built by
`launcher/build_launcher.sh` into the SynthABC folder itself: it finds the app from its own folder, finds conda
(`$CONDA_EXE`, PATH, `~/.conda/environments.txt`, the usual install folders), checks the env named in
`launcher/config.ini` `[env]` can import the app's modules, and runs `run.py` in it. It runs the source, so code
changes need no rebuild, and the whole folder can be moved. `synthabc.sh` does the same from a terminal with the
system python3. Build it yourself with a python that has PyInstaller (`PYTHON=/path/to/envs/gpt/bin/python
launcher/build_launcher.sh`; `--install` adds `~/.local/share/applications/SynthABC.desktop`, the app-menu entry and
*Open With* for `.abc` files, delete that file to remove it; `--portable` bakes no path of the build machine into the
binary, which is how the shipped one is built). The build ends with the binary's own `--launcher-check` from a minimal
environment, the way a file manager starts it.

## Layout

- **Arrangement** (top): the Vocal and Ins voices and every recording, each with volume / pan knobs and
  M / S. The white box on the edited voice's lane is what the piano roll shows: click a lane outside it and the
  piano roll moves there (on a voice lane also to the pitch you clicked), drag to carry the view along. A click on
  the ruler moves the playhead and both views follow. A recording is aligned automatically the first time it is
  attached (bar 1 and the exact tempo, from the notes' pitches and the recording's onsets: notes then land within a few
  ms of the recording); drag its
  clip sideways to adjust (Shift = fine; a plain click on it navigates like anywhere else).
- **Piano Roll** (middle): the voice you edit, the other one faintly behind it (G), and the recording drawn on
  each note the way Synthesizer V draws its voice. Ruler, section strip and chord lane on top. Every key is
  labelled (Cs in bold) while the rows are at least 10 px tall; shorter rows label only the Cs.
- **ABC Source** (bottom, F8): the sheet's text, following every edit; type and Apply (Ctrl+Enter) for
  anything the roll does not do. A sheet that does not parse opens here with the reason.
- **Side panel** (right, F1–F4): note properties, sheet (tempo, key, sections), recordings (alignment, what
  is drawn under the notes, transcription), save & export.

## Mouse and keys

| | |
|---|---|
| Wheel / Shift+wheel | scroll up-down / left-right |
| Ctrl+wheel / Ctrl+Shift+wheel | zoom time / row height |
| Middle-drag | pan |
| Click / drag the ruler | move the playhead / scrub |
| Click / drag an arrangement lane | bring the piano roll there / move its view |
| V / B / W | select tool / pencil tool / warp tool |
| Alt+drag on the recording (clip or piano roll) | warp marker: drop the audio under the pointer on the beat it belongs under; Alt+click pins / unpins |
| Click, Shift+click, Ctrl+click, drag empty space | select, add, toggle, box-select |
| Drag a note / its edges | move (snapped) / resize; double-click empty space adds a note |
| Arrows, Shift+Up/Down, Ctrl+Left/Right | move by the snap or a semitone, an octave, shorten / lengthen |
| Delete, Ctrl+C/X/V, Ctrl+D, Q, Ctrl+L, Ctrl+M | delete, copy/cut/paste at the playhead, duplicate, quantize, legato, move to the other voice |
| Tab | switch Vocal / Ins |
| Space, Enter, Home/End, L, K | play/pause, stop, start/end, loop, metronome |
| Ctrl+Z / Ctrl+Shift+Z, Ctrl+S | undo / redo, save |

Right-click the ruler for bars (insert, delete, time signature, key from here, new section), the section strip
for sections (rename, duplicate, move, merge, remove), the chord lane for chords (double-click adds / edits).

A voice holds one note at a time (that is the sheet format): a note you place trims whatever it overlaps.

## What it keeps exact

- Saving rewrites only the bars you changed; every other bar keeps its text byte for byte (403 of the 422
  sheets it was tested on round-trip unedited byte-identically; the other 19 were malformed training sidecars).
  Every edit is re-read and must reproduce the notes exactly before it is accepted.
- The first save of a file in a session copies the original to `SynthABC/state/backups/`.
- Recordings, their alignment (bar 1, playback tempo, tempo map) and the track mix are remembered per sheet in
  `SynthABC/state/settings.json`; nothing is written next to your sheets.

## SheetSage2-Refined and the octave

By default **the Vocal line is shown and played one octave below what the sheet says, the Ins line as written**
(`-sung` sheets: Vocal as written too). Either voice can be switched per sheet: Project menu, the Note Properties
page, or double-click a track header; turn Ins on for a song whose instruments sound an octave below their line
(Moskau). Only the view and playback move: with a voice switched on, a note placed on the row C4 is saved as C5.
Each sheet remembers only what you switched, so a sheet you never touched follows the default.

What was measured (2026-11-27, MuScriptor-large as an independent judge, calibrated 49/49 on a known-pitch render):
- **Vocal: always written +12.** Against the isolated vocal stems the singer is exactly an octave below the sheet on
  92 % (Cupid) and 99 % (Trouble Is a Friend) of notes, never two octaves; the same in the mixes (WitchsNight 91 %).
- **Ins: depends on the song.** Moskau's instrumental riff sounds an octave below the sheet (21 of 21 notes);
  WitchsNight's mostly sounds as written (91 % of notes have the piano / synth lead at the written pitch, 37 % also
  an octave below); Cupid 69 % as written / 46 % below; Trouble Is a Friend 47 % / 59 % (the piano plays both).
  On synthetic renders of known pitch both transcribers write Ins exactly as it sounds (312 of 312).
- **YuE2's own renders (11 mints):** it sings the Vocal line an octave below what the sheet says on every mint that
  aligned (64-100 % of notes, the `voice` notes all at -12). Its Ins line: given a SheetSage2 sheet (5 mints) mostly
  as written (avg 70 % at the written pitch, 49 % also an octave below: a lower doubling); on sheets it wrote itself
  (6 mints) half the songs an octave below (cotb_dark 100 %, dingdong 100 %, xmas_eve 61 %), half as written
  (heardbells, cotb_title, accidentalDisco).

*Modify ▸ Rewrite <voice> line ±12* moves a line in the text itself (e.g. a `-sung` sheet to YuE2's octave and
back), changing nothing else.

*Auto-Process ▸ Transcribe…* runs SynthABC's **bundled SheetSage2-Refined** (`python -m synthabc.transcribe`, in the
app's own env, as a subprocess with a log window) on the recording and opens the sheet it writes with the recording
attached. Its dialog asks each time: **full** (the default: both melody lines + chord symbols, `<song>.full.ss2r.abc`)
or **melody** (the same two melody lines, no chord symbols, `<song>.melody.ss2r.abc`), whether to leave the Vocal line
in the sung octave (`-sung`), and where it goes: `synthabc.ini` `[transcribe] out_dir` (default `SynthABC/sheets/`) or,
with *Write it as <song>.abc beside the recording*, the sidecar that ai-toolkit and mint use for that song. The same
transcriber from a terminal (several files at once, `--sidecar`, `--out DIR`, `--overwrite`):

```bash
cd SynthABC && python -m synthabc.transcribe song.opus --cot full
```

## Aligning the recording

The sheet is never moved: alignment decides where the recording sits under it and how fast the sheet's clock runs
against it. Three things, all estimated from the recording's own pitch spectrogram against the sheet's notes (nothing
external, no transcriber involved): **bar 1's time** in the recording, the **playback tempo** (within 4 % of Q:; the
saved Q: is untouched), and, where the recording clearly leaves that tempo, a **tempo map**.

*Auto-align bar 1 + tempo* lays the sheet's piano roll over the pitch spectrogram at every bar-1 time and tempo: the
right pair puts every note on a bright row; the recording's onsets then move bar 1 within 60 ms. Until 2026-12-04 only
onsets were matched, which on an instrumental (notes on every eighth of every bar) fit one beat or one bar to either side
just as well: sakpolka landed 0.77 s late, Wellerman a beat early, Trick-and-Treat-Inst a bar early, while songs with a
sung line were fine. Measured against SheetSage2-Refined's own downbeats on 18 training recordings: all 18 within
0.1 s and 0.2 % of tempo now (14 before).

**One tempo is not always enough.** SovMarchPaxBritannia's band slows by 0.8 s over four bars mid-song; YuE2 wrote
`Q:1/4=138` for its cotb_title mint and then played it at 142.0 BPM (the AR counts codec frames, it has no clock; held
to Q:138 the notes would be 1.2 s late by the end of its 86 s) and squeezed its free intro by 1.3 s before settling.
So after the single tempo, each pair of bars is allowed its own shift (within 0.6 bar), scored the same way, and kept
only where its evidence beats the single tempo clearly for two bars or more (a melody sung a tenth behind the beat does
not qualify; a real tempo change does): the result is a tempo map, anchors at those bars, the sheet's clock linear between
them. On the 18 training recordings 17 get no map and Pax goes from 0.78 to 0.05 s. What it cannot follow is a change
one block alone asks for: cotb_title's intro stays 1.3 s off for its first 10 s, right (within 0.03 s, checked against
MuScriptor's note onsets) from bar 11 on. The Recordings panel shows the map ("tempo map: 53 anchors, +0.00 .. +0.81 s")
with a *One tempo* button; *= Q:* or typing a tempo also drops it; a bar edit drops it (the ticks no longer mean the same
bars). It is saved per sheet with the rest of the alignment. The ruler marks a mapped sheet's tempo with `~`.

A minted track's sheet can be longer than its audio (cotb_title plans 313 s, the mint was cut at its 86 s budget): the
unplayed tail is ignored when scoring, so it does not pull the tempo.

**Warp markers by hand.** Where the aligner cannot prove a change (a free intro, one phrase rushed), place markers
yourself, the way a DAW's warp markers work: **Alt+drag** on the recording, on its clip in the arrangement (snaps to
beats) or in the piano roll (snaps to the grid; Shift: no snap), or press **W** for the warp tool and drag plainly. The
audio under the pointer follows the pointer and is pinned to the beat where you drop it; the sheet's clock bends between
that marker and its neighbours. On a side with no marker the whole recording moves along, so **first Alt+click a beat
that is already right** to pin it there (or right-click the clip ▸ *Pin the recording at bar N*). Alt+click on a marker
removes it; the status bar says what each gesture did and how far it reached. cotb_title's intro: pin bar 11, then drag
the first bell onto bar 2 beat 3 — the intro stretches between them and nothing after bar 11 moves. Auto-align's anchors
are markers too (orange flags on the clip, lines in the piano roll), and they can be dragged. Markers are saved with the
sheet's alignment; *One tempo* in the Recordings panel removes them all.

**Setting it up.** Code and weights are both in the folder: `synthabc/transcribe/` holds SheetSage2-Refined's code
and SheetSage2's exporter, `sheetsage2_refined/` the weights (`config.json`, `decoder.safetensors`,
`bar_features.safetensors`, `heads/`, and SheetSage2's own `sheetsage2/model.safetensors`, 1.6 GB together; the same
files as https://huggingface.co/anime-song/SheetSage2-Refined). Another copy of the weights: point `synthabc.ini`
`[models] refined` at it. `synthabc.ini` is written next to the app with every key explained on first run: the model
folder, `[compute] device` / `cuda_visible_devices` (the GPU for the transcriber and the spectrogram), `[audio]
search_dirs` (where recordings are looked for by a sheet's name, `;` separated), `[transcribe] out_dir`. Everything
machine-specific lives in that file and in `launcher/config.ini` (the env); no path in the code refers to any machine.
Licenses: `THIRD_PARTY.md` (Refined's code MIT, SheetSage2's exporter Apache-2.0, both models' weights CC BY-NC 4.0).

Text size: every widget uses `UI_FONT_POINTS` (`synthabc/config.py`, 9.5 pt). The desktop's own per-widget fonts
are ignored on purpose (this desktop's theme sets 16 pt for labels, buttons, menus and drop-down items, which cut
the snap list's items off), so raise that one number for bigger text everywhere.

## Minted tracks

A track folder from mint (`datasets/<corpus>/tracks/<id>/`) opens as a whole: *File ▸ Open* on the folder, its
`abc_tokens.npy`, `result.json` or `score.abc` (or drop one on the window, or give the folder on the command line) opens
`score.abc` with `audio.flac` attached. When the folder has no `score.abc`, the sheet is decoded from `abc_tokens.npy`,
the ids of the sheet exactly as YuE2's AR saw it (byte-for-byte the same text: 212 of 212 tracks here), and sits
unsaved as `score.abc` until Ctrl+S. A track minted **without** a sheet (`cot` off) has an empty `abc_tokens.npy` and
nothing to decode; the app offers to transcribe its `audio.flac` instead (the dialog then defaults to writing `audio.abc`
beside it, since every mint's recording is called `audio.flac`). From a terminal, for many tracks at once:

```bash
cd SynthABC && python -m synthabc.tokens ../datasets/minted_ours/tracks/* 
```

The decoder is YuE2's text tokenizer (the Qwen BPE), `synthabc.ini` `[models] yue2_tokenizer`: a `tokenizer.json`
(here `models/yue2_tokenizer.json`, copied out of the checkpoint with `python -m synthabc.tokens --extract <yue2
checkpoint.safetensors> <track>`), or the checkpoint itself, from which only that one tensor is read.

Sheets that declare only a Vocal voice (vocals-only mints) open too; the Ins voice is written once it has notes.
Every SheetSage2 sheet has a Vocal staff, because the chord symbols live on it: on an instrumental it is rests only
(`"Gm"z24|`), shown here as an empty Vocal track with the chords in the chord lane. When a note sits in the wrong
voice, *Move selection to the other voice* (Ctrl+M) or *Modify ▸ Swap Vocal and Ins* fixes it.

## Under the notes

*Waveform on notes* (default) is Synthesizer V's look. *Pitch spectrogram* (O cycles) shows what actually sounds,
one row per piano key with percussion suppressed: a bright streak under a note means the note is right; useful
for checking a transcription, busy when zoomed out.

## Files

`synthabc/abc_score.py` parser and `synthabc/score.py` score model (from ComfyUI-FL-YuE2, Apache-2.0,
extended), `audio.py` decoding / waveform / spectrogram / alignment, `engine.py` playback (one mixed stream in
its own thread), `session.py` every action, `ui/` the window, `transcribe/` the bundled transcriber
(`sheetsage2_refined/` the model code, `sheetsage2/` SheetSage2's event tokenizer and ABC exporter, `events.py` /
`repair.py` the bar-meter, chord-name and lenient-ABC fixes, `shims/` stand-ins for mir_eval and pretty_midi),
`tokens.py` a minted track's `abc_tokens.npy` <-> ABC text; `launcher/` the binary's source and build script.
Settings: `synthabc.ini` (paths, GPU) and `launcher/config.ini` (the env); constants: `synthabc/config.py`.
Tests: `python -m pytest SynthABC/tests` (pure Python, any env with pytest).

**Distributing it.** `make_release.sh` stages a clean copy (this folder minus `.gitignore`'s entries: the local
`synthabc.ini`, `state/`, `sheets/`, build leftovers, caches; plus the weights and a `--portable` binary, with a default
`synthabc.ini`), greps it for the build machine's home, user, host, folder and conda paths, refuses to pack if any is
left, and writes `dist/SynthABC-<version>/` and its `.tar.gz` (1.3 GB: 1.6 GB of weights, which barely compress; the
code and binary are 20 MB). `.gitignore` alone is right for a git checkout (the weights stay out of git; put the
`sheetsage2_refined/` folder from the archive or Hugging Face beside the code). Dependencies: `requirements.txt`.

Look and feel after Synthesizer V Studio; no code from it.
