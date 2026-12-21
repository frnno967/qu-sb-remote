#!/usr/bin/env python3
"""Screenshot a window each time a param_capture log goes quiet, to pair raw values with what Qu-Pad shows.

Mirror the iPad with QuickTime (File > New Movie Recording, camera = iPad). Find the window number with
`swift -e` and CGWindowListCopyWindowInfo, or any window lister. Stops when LOG.stop appears.

    python3 mirror_watch.py LOG WINDOW_NUMBER OUT_DIR    (shots named by the log time of the last change)
"""
# Tails a param_capture log; 0.4 s after a burst of changes settles, screenshots the QuickTime window.
import os, subprocess, sys, time
LOG, WIN, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(OUT, exist_ok=True)
while not os.path.exists(LOG): time.sleep(0.2)
f = open(LOG); pending, last_change, last_ts = False, 0, ''
while not os.path.exists(LOG + '.stop'):
    line = f.readline()
    if line:
        if 'NRPN' in line or 'MUTE' in line or 'SYSEX' in line:
            pending, last_change, last_ts = True, time.time(), line.split()[0]
        continue
    if pending and time.time() - last_change > 0.4:
        subprocess.run(['screencapture', '-x', '-o', '-l', WIN, f'{OUT}/shot_{float(last_ts):08.2f}.png'])
        pending = False
    time.sleep(0.1)
