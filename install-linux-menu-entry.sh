#!/bin/bash
# Removes any existing "Qu-SB Remote" launchers, then creates a fresh one in the app menu.
# For the current user only; no sudo needed.  Run with:  bash install-linux-menu-entry.sh
# To remove the launcher completely:  python3 linux_launcher.py --remove
cd "$(dirname "$(readlink -f "$0")")" || exit 1
exec python3 linux_launcher.py
