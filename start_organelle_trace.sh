#!/usr/bin/env bash
# Create (once) and reuse a project-local virtual environment, then start the GUI.
#
# This is the macOS/Linux counterpart of START_ORGANELLE_TRACE.bat: no conda, no
# shell activation, no manual pip commands. Everything stays inside this folder.
set -euo pipefail

cd "$(dirname "$0")"

VENV=".venv"
PYTHON_BIN=""
SETUP_ONLY=false
RESET=false

usage() {
    cat <<'EOF'
Usage: ./start_organelle_trace.sh [options]

  --python PATH    Interpreter to build the environment with (default: python3.13
                   down to python3 from PATH)
  --setup-only     Create/refresh the environment and exit without starting the GUI
  --reset          Delete .venv first, then reinstall (use after changing pyproject.toml)
  -h, --help       Show this help

The environment is created in ./.venv and reused on later launches.
EOF
}

TK_HINT="$(cat <<'EOF'
This Python has no tkinter, so the window cannot open.
  Linux (Debian/Ubuntu): sudo apt install python3-tk
    With uv: uv python install 3.12 && ./start_organelle_trace.sh --python "$(uv python find 3.12)"
  macOS: install the python.org build, or run: brew install python-tk@3.12
EOF
)"

while [ "$#" -gt 0 ]; do
    case "$1" in
        --python)
            [ "$#" -ge 2 ] || { echo "error: --python needs a path" >&2; exit 2; }
            PYTHON_BIN="$2"
            shift 2
            ;;
        --setup-only) SETUP_ONLY=true; shift ;;
        --reset) RESET=true; shift ;;
        -h | --help) usage; exit 0 ;;
        *) echo "error: unknown option $1" >&2; usage >&2; exit 2 ;;
    esac
done

fail() {
    printf '\nerror: %s\n' "$1" >&2
    exit 1
}

find_python() {
    if [ -n "$PYTHON_BIN" ]; then
        echo "$PYTHON_BIN"
        return 0
    fi
    for candidate in python3.13 python3.12 python3.11 python3.10 python3; do
        if command -v "$candidate" >/dev/null 2>&1; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

if [ "$RESET" = true ] && [ -d "$VENV" ]; then
    echo "Removing the previous environment..."
    rm -rf "$VENV"
fi

if [ ! -x "$VENV/bin/python" ]; then
    PYTHON_CMD="$(find_python)" || fail "Python 3.10+ was not found. Install it from https://www.python.org/downloads/macos/ and run this again."

    "$PYTHON_CMD" - <<'PY' || fail "Python 3.10 or newer is required."
import sys

if sys.version_info < (3, 10):
    print(f"Found Python {sys.version.split()[0]}; 3.10 or newer is required.")
    raise SystemExit(1)
print(f"Using Python {sys.version.split()[0]} from {sys.executable}")
PY

    # The GUI is Tk-based. Some Linux and macOS Pythons ship without tkinter,
    # which would otherwise fail only when the window opens.
    "$PYTHON_CMD" -c "import tkinter" >/dev/null 2>&1 || fail "$TK_HINT"

    echo
    echo "Organelle Trace first-time setup"
    echo "This happens only once and may take several minutes."
    echo
    echo "Creating the local environment..."
    "$PYTHON_CMD" -m venv "$VENV" || fail "Could not create .venv in $(pwd)"

    echo "Installing the analysis engine..."
    "$VENV/bin/python" -m pip install --upgrade pip || fail "pip bootstrap failed"
    "$VENV/bin/python" -m pip install -e . || fail "Dependency installation failed"

    echo
    echo "Environment ready: $VENV"
fi

if [ "$SETUP_ONLY" = true ]; then
    echo "Skipping the GUI (--setup-only). Start it later with: ./start_organelle_trace.sh"
    exit 0
fi

"$VENV/bin/python" -c "import tkinter" >/dev/null 2>&1 || fail "$TK_HINT"

# Optional: warn early instead of failing after the user clicks Start analysis.
if ! "$VENV/bin/python" -c "import cellpose" >/dev/null 2>&1; then
    cat <<'EOF'
Note: Cellpose is not installed yet. Use the "Install Cellpose" button in the
window (it also downloads the selected model with a progress bar), or run:
  .venv/bin/python -m pip install "cellpose>=4.0"
EOF
fi

exec "$VENV/bin/python" -m organelle_trace.gui
