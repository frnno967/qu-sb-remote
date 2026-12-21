#!/usr/bin/env python3
"""READ-ONLY live parameter capture for mapping Qu settings.

Connects to the mixer's MIDI port, takes a full sync, then logs every NRPN, mute and SysEx change the
mixer reports (meters and keep-alives left out), with a timestamp, until the stop file appears or
the time limit passes. Sends only FE keep-alives and one Get System State request.

    python3 param_capture.py 192.168.0.163 OUT.log [STOP_FILE] [MAX_SECONDS]
"""
import os, select, socket, sys, time

HOST, OUT = sys.argv[1], sys.argv[2]
STOP = sys.argv[3] if len(sys.argv) > 3 else OUT + '.stop'
MAX = float(sys.argv[4]) if len(sys.argv) > 4 else 1800
PREFIX = [0xF0, 0x00, 0x00, 0x1A, 0x50, 0x11, 0x01, 0x00]
hx = lambda bs: ' '.join(f'{b:02X}' for b in bs)

f = open(OUT, 'w', buffering=1)
t0 = time.monotonic()
def log(s): f.write(f'{time.monotonic() - t0:8.2f}  {s}\n')

sock = socket.create_connection((HOST, 51325), timeout=5)
sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1); sock.setblocking(False)
sock.sendall(bytes([0xFE] + PREFIX + [0x7F, 0x10, 0x01, 0xF7]))

status, data, sysex, cur, synced = 0, [], None, {}, False
last_ka = time.monotonic()
log('connected; waiting for sync')
while time.monotonic() - t0 < MAX and not os.path.exists(STOP):
    if time.monotonic() - last_ka >= 1: sock.sendall(b'\xfe'); last_ka = time.monotonic()
    r, _, _ = select.select([sock], [], [], 0.1)
    if not r: continue
    buf = sock.recv(65536)
    if not buf: log('mixer closed the connection'); break
    for b in buf:
        if b >= 0xF8: continue
        if b == 0xF0: sysex = [b]; continue
        if sysex is not None:
            sysex.append(b)
            if b == 0xF7:
                if len(sysex) > 9 and sysex[9] == 0x14 and not synced: synced = True; log('SYNCED - listening')
                elif synced and not (len(sysex) > 9 and sysex[9] == 0x13): log(f'SYSEX {hx(sysex)}')
                sysex = None
            continue
        if b & 0x80: status, data = b, []; continue
        if not status: continue
        data.append(b)
        if len(data) < 2: continue
        d, data = data, []
        if not synced: continue
        if status & 0xF0 == 0xB0:
            cc, v = d
            if cc == 0x63: cur['ch'] = v
            elif cc == 0x62: cur['id'] = v
            elif cc == 0x06: cur['va'] = v
            elif cc == 0x26: log(f"NRPN ch {cur.get('ch', 0):02X} id {cur.get('id', 0):02X} va {cur.get('va', 0):02X} vx {v:02X}")
        elif status & 0xF0 == 0x90 and d[1]:
            log(f'MUTE ch {d[0]:02X} vel {d[1]:02X}')
        else:
            log(f'MSG {status:02X} {hx(d)}')
log('stopped')
sock.close()
