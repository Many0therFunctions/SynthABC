#!/usr/bin/env bash
# SynthABC from a terminal: the same resolution as the SynthABC binary (launcher/launcher.py: the env named in
# launcher/config.ini [env], or $SYNTHABC_ENV = an env name or a python path), run with whatever python3 is at hand.
# Arguments go to run.py: [sheet.abc | track folder] [--audio file ...]
exec python3 "$(dirname "$(readlink -f "$0")")/launcher/launcher.py" "$@"
