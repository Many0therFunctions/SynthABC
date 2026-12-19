"""Every path and knob SynthABC uses, in one place.

Constants here are the app's own (sizes, rates, file names). Anything that depends on the machine (where the model
weights are, which GPU, where your recordings live, where sheets are written) comes from ``synthabc.ini`` next to this
package, created with defaults on first run; relative paths in it are taken from the SynthABC folder. No path outside
the SynthABC folder is written into the code."""
import configparser
import os
import re

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # SynthABC/
INI_FILE = os.path.join(APP_DIR, "synthabc.ini")
STATE_DIR = os.path.join(APP_DIR, "state")                                  # settings.json, backups/
SETTINGS_FILE = os.path.join(STATE_DIR, "settings.json")
BACKUP_DIR = os.path.join(STATE_DIR, "backups")                             # each sheet as it was before its first save

UI_FONT_POINTS = 9.5             # every widget's text size (the painted timelines scale their labels from it)
SAMPLE_RATE = 48000              # the mixer's rate; audio is resampled to it once, at load
AUDIO_BUFFER_SECONDS = 0.10      # the sink's buffer: larger survives a busier machine, smaller answers faster
AUDIO_LATENCY_SECONDS = 0.12     # how far the sound trails the samples handed to the sink: the playhead waits this long
SPECTRO_LOW, SPECTRO_HIGH = 24, 108       # MIDI range of the pitch spectrogram (C1 .. C8)
SPECTRO_BINS_PER_SEMITONE = 3
SPECTRO_HOP_SECONDS = 0.01

AUDIO_EXTS = (".flac", ".wav", ".ogg", ".opus", ".mp3", ".m4a", ".aac", ".mp4", ".webm", ".mka", ".aif", ".aiff", ".wma")
SHEET_EXTS = (".abc", ".txt")
# Suffixes the transcribers append to a song's name: <song>.<cot>.<transcriber>[-sung].abc
SHEET_SUFFIXES = (".melody", ".full", ".ss2r-sung", ".ss2r", ".ss2", ".corrected", ".abc")

# ---- synthabc.ini -------------------------------------------------------------------------------------------------
TOKENIZER_TENSOR = "text_encoders.yue2_tokenizer_json"      # where a YuE2 checkpoint keeps its text tokenizer (tokenizer.json as bytes)

INI_DEFAULTS = {
    "models": {"refined": "sheetsage2_refined", "yue2_tokenizer": "models/yue2_tokenizer.json"},
    "compute": {"device": "cuda", "cuda_visible_devices": ""},
    "audio": {"search_dirs": ""},
    "transcribe": {"out_dir": "sheets"},
}
INI_HELP = """; SynthABC settings. Relative paths are taken from the SynthABC folder. Delete a line to get its default back.

[models]
; SheetSage2-Refined's model folder, vendored with SynthABC: config.json, decoder.safetensors, bar_features.safetensors,
; heads/, sheetsage2/model.safetensors. Point this elsewhere to use another copy of the weights.
refined = sheetsage2_refined
; YuE2's text tokenizer, to read a minted track's abc_tokens.npy: its tokenizer.json, or the YuE2 checkpoint (.safetensors)
; that embeds it (python -m synthabc.tokens --extract <checkpoint> copies it out to the path given here)
yue2_tokenizer = models/yue2_tokenizer.json

[compute]
; the device transcription and the pitch spectrogram run on: cuda | cuda:N | cpu
device = cuda
; GPUs the app may see (the CUDA_VISIBLE_DEVICES it sets for itself and its transcriber), e.g. 1; empty = all
cuda_visible_devices =

[audio]
; extra folders (and their direct subfolders) searched for a sheet's recording by file name, separated by ;
; (the sheet's own folder and its parent are always searched)
search_dirs =

[transcribe]
; where Auto-Process writes <song>.<cot>.ss2r[-sung].abc
out_dir = sheets
"""


def _load_ini() -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)
    cp.read_dict(INI_DEFAULTS)
    if os.path.exists(INI_FILE):
        cp.read(INI_FILE, encoding="utf-8")
    else:
        try:
            with open(INI_FILE, "w", encoding="utf-8") as f:
                f.write(INI_HELP)
        except OSError:
            pass
    return cp


def ini(section: str, key: str) -> str:
    return _load_ini().get(section, key, fallback=INI_DEFAULTS[section][key]).strip()


def app_path(value: str) -> str:
    """A path from the ini, relative ones from the SynthABC folder."""
    value = os.path.expanduser(value)
    return value if os.path.isabs(value) else os.path.join(APP_DIR, value)


def refined_dir() -> str:
    return app_path(ini("models", "refined"))


def yue2_tokenizer_path() -> str:
    return app_path(ini("models", "yue2_tokenizer"))


def sheets_dir() -> str:
    return app_path(ini("transcribe", "out_dir"))


def device() -> str:
    """[compute] device, exactly cuda, cuda:N or cpu; anything else is the default (cuda)."""
    value = ini("compute", "device")
    return value if re.fullmatch(r"cuda(:[0-9]+)?|cpu", value) else INI_DEFAULTS["compute"]["device"]


def cuda_visible_devices() -> str:
    """[compute] cuda_visible_devices, a comma list of GPU indices; '' (= unset, see every GPU) for anything else."""
    value = ini("compute", "cuda_visible_devices")
    return value if re.fullmatch(r"[0-9]+(,[0-9]+)*", value) else ""


def apply_cuda_visible_devices() -> None:
    """Set CUDA_VISIBLE_DEVICES from the ini before anything imports torch, unless the environment already has one."""
    value = cuda_visible_devices()
    if value:
        os.environ.setdefault("CUDA_VISIBLE_DEVICES", value)


def audio_search_dirs() -> tuple:
    """[audio] search_dirs that exist, as absolute paths."""
    dirs = [app_path(d.strip()) for d in ini("audio", "search_dirs").split(";") if d.strip()]
    return tuple(d for d in dirs if os.path.isdir(d))


def sung_octave_sheet(path: str) -> bool:
    """True when a sheet writes its Vocal line where it is sung (--sung-octave: <song>...-sung.abc).
    Every other sheet (SheetSage2's, Refined's default, YuE2's own) writes it one octave above the singer."""
    return "-sung." in os.path.basename(path).lower()
