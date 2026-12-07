#!/bin/bash
# Double-click to start ProtoShare (needs Python 3.9+; macOS asks to install it if missing).
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
  exec python3 run_protoshare.py "$@"
fi
echo "Python 3 was not found. Install it from https://www.python.org/downloads/"
echo "or download the ready-made ProtoShare-macOS.zip from the Releases page on GitHub."
read -r -p "Press Return to close."
