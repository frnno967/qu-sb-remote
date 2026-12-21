#!/bin/bash
# Start Qu-SB Remote. Pass options through, e.g. ./start.sh --mixer 192.168.1.70
cd "$(dirname "$(readlink -f "$0")")"
exec python3 server.py "$@"
