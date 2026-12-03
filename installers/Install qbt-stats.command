#!/bin/bash
# Double-click to install or update qbt-stats (macOS; on Linux run it from a terminal).
cd "$(dirname "$0")" || exit 1
[ -f install.py ] || cd ..          # inside the repository the installers live one folder down
clear
echo "qbt-stats installer"
echo "==================="
echo

PY=""
for p in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    PY="$p"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.9 or newer is needed and wasn't found."
  echo "Install it from https://www.python.org/downloads/ (opening it now), then double-click this file again."
  open "https://www.python.org/downloads/" 2>/dev/null || xdg-open "https://www.python.org/downloads/" 2>/dev/null
  read -r -p "Press Return to close."
  exit 1
fi

"$PY" install.py --guided "$@" || { echo; echo "Installation didn't finish; see the message above."; }
read -r -p "Press Return to close."
