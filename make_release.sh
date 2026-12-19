#!/usr/bin/env bash
# Stage a clean copy of SynthABC for distribution and pack it.
#
# The copy is this folder minus what .gitignore lists (this machine's synthabc.ini, state/, sheets/, build leftovers,
# caches), plus the two things git does not carry: the model weights (sheetsage2_refined/) and the launcher binary,
# rebuilt --portable first so no path of this machine is baked into it. A default synthabc.ini (the one the app writes
# on first run) goes in, file modes are made world-readable, and the copy is then searched for this machine's names:
# home folder, user name, host name, the folder this checkout lives in, where conda is. Any hit refuses to pack.
#     ./make_release.sh                                   # -> dist/SynthABC-<version>/ + .tar.gz (dist/ is in .gitignore,
#                                                         #    so the copy never includes an older copy)
#     ./make_release.sh --no-archive                      # the folder only
#     ./make_release.sh --no-binary                       # skip the launcher build (no PyInstaller here)
#     OUT=/elsewhere PYTHON=/path/to/envs/gpt/bin/python ./make_release.sh
#     RELEASE_FORBID='other;strings' ./make_release.sh    # more strings that must not appear (; separated)
set -euo pipefail
cd "$(dirname "$0")"
SRC="$(pwd)"
VERSION="$(python3 -c 'import synthabc; print(synthabc.__version__)')"
OUT="${OUT:-$SRC/dist}"
DST="$OUT/SynthABC-$VERSION"
ARCHIVE=1; BINARY=1
for arg in "$@"; do
  case "$arg" in
    --no-archive) ARCHIVE=0 ;;
    --no-binary)  BINARY=0 ;;
    *) echo "unknown option $arg (--no-archive, --no-binary)"; exit 1 ;;
  esac
done

# --- the launcher binary, with nothing baked in ------------------------------------------------------------------
if [[ "$BINARY" == 1 ]]; then
  PYTHON="${PYTHON:-python}" launcher/build_launcher.sh --portable
fi

# --- the copy: .gitignore's exclusions, plus the weights and the binary ---------------------------------------------
mkdir -p "$OUT"
rsync -a --delete \
  --include='/sheetsage2_refined/***' --include='/SynthABC' \
  --exclude-from=.gitignore \
  "$SRC/" "$DST/"
chmod -R u+rwX,go+rX "$DST"                       # the weights were copied here with owner-only modes
python3 - "$DST/synthabc.ini" <<'EOF'
import sys
from synthabc.config import INI_HELP             # the defaults the app writes on first run, every key explained
open(sys.argv[1], "w", encoding="utf-8").write(INI_HELP)
EOF

# --- nothing of this machine may remain ------------------------------------------------------------------------------
CONDA_BIN="$(python3 -B -c 'import sys; sys.path.insert(0, "launcher"); import launcher; print(launcher._find_conda())' 2>/dev/null || true)"
FORBID=("$HOME" "$(dirname "$SRC")")
[[ -n "${USER:-}" ]] && FORBID+=("$USER")
[[ -n "$(hostname 2>/dev/null)" ]] && FORBID+=("$(hostname)")
[[ -n "$CONDA_BIN" ]] && FORBID+=("$(dirname "$(dirname "$CONDA_BIN")")")
IFS=';' read -r -a extra <<< "${RELEASE_FORBID:-}"
for s in "${extra[@]}"; do [[ -n "$s" ]] && FORBID+=("$s"); done
args=(); for s in "${FORBID[@]}"; do args+=(-e "$s"); done
echo "checking $DST for: ${FORBID[*]}"
bad=0
if hits="$(grep -rIlF "${args[@]}" "$DST")"; then
  echo "these files still name this machine:"; echo "$hits"; bad=1
fi
if links="$(find "$DST" -type l)" && [[ -n "$links" ]]; then
  echo "symlinks (they would point back into this machine):"; echo "$links"; bad=1
fi
if [[ "$bad" == 1 ]]; then
  echo "not packed; the copy is left in $DST for inspection"; exit 1
fi
echo "clean: $DST ($(du -sh "$DST" | cut -f1))"

# --- pack -----------------------------------------------------------------------------------------------------------
if [[ "$ARCHIVE" == 1 ]]; then
  tar -C "$OUT" -cf "$DST.tar.gz" --use-compress-program='gzip -1' "SynthABC-$VERSION"   # the weights do not compress
  echo "packed: $DST.tar.gz ($(du -sh "$DST.tar.gz" | cut -f1))"
fi
