#!/usr/bin/env python
"""
Thin PyInstaller launcher — the frozen binary's entry point (SynthABC/SynthABC).

Deliberately tiny: it locates the conda env that has the app's dependencies,
verifies them, then hands off to that env to run the app. It does NOT bundle
the heavy deps (PySide6, torch, ...) — those always run inside the conda env, so
the binary stays small and there are no ABI mismatches.

CUSTOMIZE THESE (the only app-specific bits):
    APP_NAME    : used in log/error messages.
    ENTRY       : the app's entry script, relative to this launcher folder.
    BIN_TO_HERE : this launcher folder, relative to where the built binary sits.
    DEPS        : the modules the env must be able to import (probe list).
    ENV_VAR_APP : optional env var that overrides the launcher folder.
    ENV_VAR_ENV : optional env var that overrides the env choice.

Resolution order (first match wins):
    app dir : $<ENV_VAR_APP>  >  <the binary's folder>/BIN_TO_HERE  >  launcher_config.APP_DIR (baked)  >  this file's dir
    conda   : $CONDA_EXE  >  launcher_config.CONDA (baked)  >  PATH  >  ~/.conda/environments.txt  >  common spots
    env     : $<ENV_VAR_ENV>  >  config.ini [env] env  >  auto-detect  >  current python

The build puts the binary in the SynthABC folder, with this launcher folder beside
it, so the binary's own folder comes first: the app keeps working after the whole
folder is moved (or is unpacked on another machine), where a baked APP_DIR would
point at the old place. A `--portable` build bakes nothing at all.

`env` may be a conda env NAME (e.g. `gpt` -> launched via `conda run -n gpt`)
or a python PATH (launched directly). The env is read live from config.ini on
every run — at most the app + conda locations are baked into the frozen binary.

`<binary> --launcher-check` resolves and probes everything, prints the result
and exits 0/1 without starting the app. build_launcher.sh runs it from a minimal
environment (the file-manager case) and fails the build if it fails.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

# --- CUSTOMIZE -------------------------------------------------------------
APP_NAME = "SynthABC"
ENTRY = "../run.py"                    # app entry script, relative to this launcher folder
BIN_TO_HERE = "launcher"               # this folder, relative to the built binary (SynthABC/SynthABC -> SynthABC/launcher)
DEPS = ["PySide6", "numpy", "scipy", "soundfile", "av"]   # what the env must import (torch is optional: spectrogram, transcriber)
ENV_VAR_APP = "SYNTHABC_APP"
ENV_VAR_ENV = "SYNTHABC_ENV"
# ---------------------------------------------------------------------------


def _deps_code() -> str:
    return "import " + ", ".join(DEPS)


def _norm_python(value: str) -> str:
    """Accept either a conda env dir or a direct path to a python binary."""
    value = (value or "").strip()
    if not value:
        return ""
    p = Path(value).expanduser()
    if p.is_dir():
        for name in ("bin/python", "bin/python3", "python.exe", "python"):
            cand = p / name
            if cand.exists():
                return str(cand)
        return str(p / "bin" / "python")
    return str(p)


def _has_deps(python: str) -> bool:
    """True if this python can import every module in DEPS."""
    if not python or not Path(python).exists():
        return False
    try:
        r = subprocess.run(
            [python, "-c", _deps_code()],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=120,
        )
        return r.returncode == 0
    except Exception:
        return False


def _conda_from_env_list() -> str:
    """conda records every env it creates in ~/.conda/environments.txt, wherever
    it is installed (other drives included). An env lives at <base>/envs/<name>
    and conda itself at <base>/bin/conda, so each line leads back to conda."""
    listing = Path.home() / ".conda" / "environments.txt"
    try:
        lines = listing.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        if not line.strip():
            continue
        env = Path(line.strip())
        for base in (env, env.parent.parent):
            for c in (base / "bin" / "conda", base / "condabin" / "conda", base / "Scripts" / "conda.exe"):
                if c.exists():
                    return str(c)
    return ""


def _find_conda() -> str:
    """Locate conda: $CONDA_EXE > baked at build > PATH > ~/.conda/environments.txt > common spots.

    The baked path (from build time) is what lets the binary work when
    double-clicked from a file manager, where conda may not be on PATH.
    """
    ce = os.environ.get("CONDA_EXE", "")
    if ce and Path(ce).exists():
        return ce
    try:
        import launcher_config  # type: ignore  (bundled at build time)
        baked = (getattr(launcher_config, "CONDA", "") or "").strip()
        if baked and Path(baked).exists():
            return baked
    except Exception:
        pass
    exe = shutil.which("conda")
    if exe:
        return exe
    exe = _conda_from_env_list()
    if exe:
        return exe
    for c in (Path.home() / "miniconda3" / "bin" / "conda",
              Path.home() / "miniforge3" / "bin" / "conda",
              Path.home() / "anaconda3" / "bin" / "conda",
              Path("/opt/conda/bin/conda")):
        if c.exists():
            return str(c)
    return ""


def _clean_env() -> dict:
    """
    Copy of os.environ with the frozen bundle's lib dir removed from
    LD_LIBRARY_PATH. PyInstaller onefile puts its /tmp/_MEI... extract dir on
    LD_LIBRARY_PATH; if that leaks into spawned processes (conda/python/torch,
    or the error dialog), their OpenSSL/libssl linkage breaks — e.g.
    "libcrypto.so.3: version OPENSSL_3.x not found". Strip it for every child.
    """
    env = dict(os.environ)
    meipass = getattr(sys, "_MEIPASS", None)
    ldlp = env.get("LD_LIBRARY_PATH", "")
    parts = [p for p in ldlp.split(os.pathsep)
             if p and p != meipass and "/_MEI" not in p]
    if parts:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(parts)
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def _is_path_spec(spec: str) -> bool:
    """True if the env spec looks like a filesystem path (python or env dir)."""
    spec = (spec or "").strip()
    if not spec:
        return False
    if "/" in spec or "\\" in spec:
        return True
    return Path(spec).expanduser().exists()


def _resolve_app_dir() -> Path | None:
    # 1) explicit override
    if os.environ.get(ENV_VAR_APP):
        p = Path(os.environ[ENV_VAR_APP]).expanduser()
        if (p / ENTRY).exists():
            return p
    # 2) the frozen binary's own folder: the build puts it in the SynthABC folder with this launcher folder
    #    beside it, so this still works after the whole folder is moved
    if getattr(sys, "frozen", False):
        p = Path(sys.executable).resolve().parent / BIN_TO_HERE
        if (p / ENTRY).exists():
            return p
    # 3) baked in at build time (frozen binary copied somewhere else)
    try:
        import launcher_config  # type: ignore
        p = Path(launcher_config.APP_DIR)
        if (p / ENTRY).exists():
            return p
    except Exception:
        pass
    # 4) running from source: the entry script sits next to this file
    p = Path(__file__).resolve().parent
    if (p / ENTRY).exists():
        return p
    return None


def _detect_conda_env() -> str:
    """Scan `conda env list` for an env whose python has all of DEPS."""
    conda = _find_conda()
    if not conda:
        return ""
    try:
        out = subprocess.run(
            [conda, "env", "list"],
            capture_output=True, text=True, timeout=60,
        ).stdout
    except Exception:
        return ""
    for line in out.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        if len(parts) < 2:
            continue
        py = _norm_python(parts[-1])
        if _has_deps(py):
            return py
    return ""


def _resolve_env_spec(app_dir: Path) -> str:
    """Pick the env spec (a conda env NAME or a python PATH)."""
    # 1) explicit override
    if os.environ.get(ENV_VAR_ENV):
        return os.environ[ENV_VAR_ENV].strip()
    # 2) config.ini [env] env — read fresh on every run
    try:
        import app_config
        cp = app_config.load_config(app_dir / "config.ini", create=False)
        spec = (app_config.get(cp, "env", "env", "") or "").strip()
        if spec:
            return spec
    except Exception:
        pass
    # 3) auto-detect a suitable conda env (returns a python path)
    py = _detect_conda_env()
    if py:
        return py
    # 4) current interpreter
    return sys.executable


def _run_argv(spec: str, entry: Path):
    """
    Build the argv that launches the app inside the given env.

    spec: a conda env NAME (e.g. 'gpt') or a python/env PATH.
    Returns (argv, description) on success, or (None, reason) on failure.
    """
    spec = (spec or "").strip()
    if not spec:
        return None, "no env configured"

    if _is_path_spec(spec):
        py = _norm_python(spec)
        if _has_deps(py):
            return [py, str(entry)], py
        return None, f"python at '{py}' is missing or lacks {', '.join(DEPS)}"

    # conda env NAME -> `conda run -n <name>` (activates it in a subprocess)
    conda = _find_conda()
    if not conda:
        return None, (f"conda not found, so the env name '{spec}' can't be resolved.\n"
                      "Looked at $CONDA_EXE, the path baked at build, PATH, "
                      "~/.conda/environments.txt and ~/miniconda3-style folders")
    probe = subprocess.run(
        [conda, "run", "--no-capture-output", "-n", spec, "python",
         "-c", _deps_code()],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
        env=_clean_env())
    if probe.returncode == 0:
        return ([conda, "run", "--no-capture-output", "-n", spec, "python",
                 str(entry)], f"conda env '{spec}'")
    err = (probe.stderr or b"").decode("utf-8", "replace").strip()[-400:]
    return None, (f"conda env '{spec}' failed the {'/'.join(DEPS)} check"
                  + (f":\n{err}" if err else " (not found?)"))


def _show_error(title: str, msg: str) -> None:
    sys.stderr.write(f"\n[{title}] {msg}\n\n")
    sys.stderr.flush()
    try:
        if sys.platform.startswith("win"):
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, msg, title, 0x10)
        elif sys.platform == "darwin":
            subprocess.run(
                ["osascript", "-e", f'display alert "{title}" message "{msg}"'],
                check=False, env=_clean_env(),
            )
        else:
            for base in (["zenity", "--error", "--title", title],
                         ["kdialog", "--error"]):
                if shutil.which(base[0]):
                    subprocess.run(base + [msg], check=False, env=_clean_env())
                    break
    except Exception:
        pass


def main() -> int:
    check_only = "--launcher-check" in sys.argv[1:]
    if check_only:
        sys.argv.remove("--launcher-check")
    app_dir = _resolve_app_dir()
    if check_only:
        # Print what a real launch would use; never open a dialog or start the app.
        argv, info = _run_argv(_resolve_env_spec(app_dir), app_dir / ENTRY) if app_dir else (None, "app dir not found")
        print(f"app dir : {app_dir}\nconda   : {_find_conda() or '<not found>'}\nenv     : {info}")
        print("OK" if argv else "FAILED")
        return 0 if argv else 1
    if not app_dir:
        _show_error(APP_NAME,
                    f"Could not locate the app ({ENTRY} not found).\n"
                    f"Set {ENV_VAR_APP} to the app's launcher folder.")
        return 1

    entry = app_dir / ENTRY
    spec = _resolve_env_spec(app_dir)
    argv, info = _run_argv(spec, entry)
    if not argv:
        _show_error(APP_NAME,
                    f"Could not start the app: {info}\n\n"
                    "Set a valid env in launcher/config.ini under [env]:\n"
                    "  env = myenv                     (conda env name)\n"
                    "  env = /path/to/env/bin/python   (or a python path)")
        return 1

    sys.stderr.write(f"[{APP_NAME}] launching via: {' '.join(argv[:3])} ...  ({info})\n")
    sys.stderr.flush()
    # Replace this process with the env's interpreter running the app.
    try:
        os.execve(argv[0], argv + sys.argv[1:], _clean_env())
    except Exception as e:
        _show_error(APP_NAME, f"Failed to start the app:\n{e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
