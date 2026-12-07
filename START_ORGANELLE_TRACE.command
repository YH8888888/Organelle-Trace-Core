#!/usr/bin/env bash
# Double-click entry point for macOS Finder. Delegates to the real launcher so
# the same code path serves the terminal and the GUI.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
status=0
"$DIR/start_organelle_trace.sh" "$@" || status=$?

# When Finder launches a .command file, stdin is not a terminal and the window
# would close before an error could be read. Keep it open only in that case.
if [ "$status" -ne 0 ] && [ ! -t 0 ]; then
    printf '\n'
    read -r -n 1 -s -p "Press any key to close this window..."
    printf '\n'
fi

exit "$status"
