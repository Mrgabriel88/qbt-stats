#!/bin/bash
# Double-click to remove the qbt-stats service. Your statistics are kept unless you choose to delete them.
cd "$(dirname "$0")" || exit 1
[ -f install.py ] || cd ..
PY=$(command -v python3 || echo /usr/bin/python3)
echo "Remove qbt-stats"
echo
read -r -p "Also delete all recorded statistics? This can't be undone. [y/N] " A
if [ "$A" = "y" ] || [ "$A" = "Y" ]; then "$PY" install.py --uninstall --purge; else "$PY" install.py --uninstall; fi
read -r -p "Press Return to close."
