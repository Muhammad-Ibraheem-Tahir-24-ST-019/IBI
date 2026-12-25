#!/usr/bin/env bash
# Install IBI — Intelligent Personal Assistant on Linux (and other POSIX systems).
#
#   ./scripts/install_linux.sh                 # core + speech, browser and PDF extras
#   ./scripts/install_linux.sh --minimal       # core only (no pip downloads except the package itself)
#   ./scripts/install_linux.sh --venv DIR      # put the virtual environment somewhere else
#   ./scripts/install_linux.sh --dry-run       # print the commands without running them
#
# The script never touches system Python packages: everything goes into a
# virtual environment (".venv" in the repository by default).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${IBI_VENV:-$REPO_ROOT/.venv}"
MINIMAL=0
DRY_RUN=0

usage() {
  sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --minimal) MINIMAL=1 ;;
    --venv)
      shift
      [ $# -gt 0 ] || { echo "error: --venv needs a directory" >&2; exit 2; }
      VENV_DIR="$1"
      ;;
    --dry-run) DRY_RUN=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
  shift
done

run() {
  if [ "$DRY_RUN" = "1" ]; then
    printf '    %s\n' "$*"
  else
    "$@"
  fi
}

PYTHON="${IBI_PYTHON:-}"
if [ -z "$PYTHON" ]; then
  for candidate in python3.12 python3.11 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1 \
      && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
      PYTHON="$candidate"
      break
    fi
  done
fi
if [ -z "$PYTHON" ]; then
  echo "error: Python 3.10 or newer was not found." >&2
  echo "       Debian/Ubuntu: sudo apt install python3 python3-venv" >&2
  echo "       Fedora:        sudo dnf install python3" >&2
  echo "       Arch:          sudo pacman -S python" >&2
  echo "       Linux Mint:    python3 and the python3-venv package (usually pre-installed)" >&2
  exit 1
fi
echo "==> Using $("$PYTHON" --version 2>&1) ($PYTHON)"

if [ "$MINIMAL" = "1" ]; then
  EXTRAS=""
else
  EXTRAS="[speech,browser,docs]"
fi
VENV_PYTHON="$VENV_DIR/bin/python"
PIP_TARGET="$REPO_ROOT$EXTRAS"

echo "==> Virtual environment: $VENV_DIR"
if [ -f "$VENV_PYTHON" ]; then
  echo "    (already exists, reusing it)"
else
  run "$PYTHON" -m venv "$VENV_DIR"
fi

echo "==> Installing IBI from $PIP_TARGET"
run "$VENV_PYTHON" -m pip install --upgrade pip
run "$VENV_PYTHON" -m pip install -e "$PIP_TARGET"

if [ "$MINIMAL" = "0" ]; then
  echo "==> Installing the Playwright Chromium engine (about 150 MB; use --minimal to skip)"
  if [ "$DRY_RUN" = "1" ]; then
    echo "    $VENV_PYTHON -m playwright install chromium"
  elif ! "$VENV_PYTHON" -m playwright install chromium; then
    echo "warning: the Playwright browser download failed." >&2
    echo "         Browser automation stays disabled until you run: $VENV_PYTHON -m playwright install chromium" >&2
  fi
fi

echo
echo "==> Optional: offline speech needs system audio libraries."
echo "    Debian/Ubuntu/Mint: sudo apt install espeak-ng libportaudio2"
echo "    Fedora:             sudo dnf install espeak-ng portaudio"
echo "    (Windows SAPI is not available here; piper or espeak-ng are used for text-to-speech.)"

if command -v ollama >/dev/null 2>&1; then
  echo "==> Ollama found. Default model (about 1 GB): ollama pull qwen2.5:1.5b"
else
  echo "==> Ollama was not found. IBI works without it for deterministic commands, document"
  echo "    search and the UI; local LLM answers need Ollama: https://ollama.com/download/linux"
  echo "    Then: ollama pull qwen2.5:1.5b"
fi

echo
echo "Next steps:"
if [ "$DRY_RUN" = "1" ]; then
  echo "  source \"$VENV_DIR/bin/activate\""
  echo "  ibi doctor"
  echo "  ibi serve"
else
  echo "  source \"$VENV_DIR/bin/activate\"    # or call \"$VENV_DIR/bin/ibi\" directly"
  echo "  ibi doctor                          # checks Python, Ollama, speech, browser and workspace"
  echo "  ibi serve                           # opens the web UI on http://127.0.0.1:8765/"
fi
