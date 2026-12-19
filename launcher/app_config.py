# coding=utf-8
"""config.ini read/write for the SynthABC launcher (stdlib only, shared by the frozen launcher)."""
from __future__ import annotations

import configparser
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
CONFIG_FILE = ROOT_DIR / "config.ini"
DEFAULTS = {"env": {"env": "gpt"}}


def load_config(path: Path = CONFIG_FILE, create: bool = True) -> configparser.ConfigParser:
    path = Path(path)
    cp = configparser.ConfigParser(interpolation=None)
    if path.exists():
        cp.read(path, encoding="utf-8")
    for sec, kv in DEFAULTS.items():
        if not cp.has_section(sec):
            cp[sec] = {}
        for k, v in kv.items():
            if not cp.has_option(sec, k):
                cp.set(sec, k, v)
    if create and not path.exists():
        save_config(cp, path)
    return cp


def save_config(cp: configparser.ConfigParser, path: Path = CONFIG_FILE) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        cp.write(f)


def get(cp: configparser.ConfigParser, section: str, key: str, fallback=None):
    try:
        return cp.get(section, key)
    except (configparser.Error, KeyError):
        return fallback


def set(cp: configparser.ConfigParser, section: str, key: str, value) -> None:
    if not cp.has_section(section):
        cp.add_section(section)
    cp.set(section, key, str(value))
