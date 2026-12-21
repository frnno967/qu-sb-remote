#!/usr/bin/env python3
"""READ-ONLY capture of the Qu's MIDI port: takes a full-state snapshot, then for LISTEN seconds logs
everything the mixer sends (meters and keep-alives left out) and takes a fresh snapshot about every
8 s, printing what changed between consecutive snapshots. Sends only FE keep-alives and Get System
State requests, so it never changes the mixer. The mixer allows one MIDI client: close the app first.

    python3 snapshot_capture.py MIXER_IP [LISTEN_SECONDS] [OUT.log]     (also writes OUT.log.json)
"""
import select, socket, sys, time, json

HOST, PORT = sys.argv[1], 51325
LISTEN = int(sys.argv[2]) if len(sys.argv) > 2 else 45
OUT = sys.argv[3] if len(sys.argv) > 3 else 'snapshot_capture.log'
PREFIX = [0xF0, 0x00, 0x00, 0x1A, 0x50, 0x11, 0x01, 0x00]
hx = lambda bs: ' '.join(f'{b:02X}' for b in bs)
t0 = time.monotonic()
lines = []
def log(s):
    s = f'{time.monotonic() - t0:7.2f}  {s}'; print(s, flush=True); lines.append(s)

sock = socket.create_connection((HOST, PORT), timeout=5)
sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1); sock.setblocking(False)
last_ka = [0.0]

class P:
    status, data, sysex = 0, [], None
def parse(buf, p, out):
    for b in buf:
        if b >= 0xF8: continue
        if b == 0xF0: p.sysex = [b]; continue
        if p.sysex is not None:
            p.sysex.append(b)
            if b == 0xF7: out.append(('sysex', p.sysex)); p.sysex = None
            continue
        if b & 0x80: p.status, p.data = b, []; continue
        if not p.status: continue
        p.data.append(b)
        if len(p.data) == (1 if (p.status & 0xF0) in (0xC0, 0xD0) else 2):
            out.append(('msg', [p.status] + p.data)); p.data = []
p = P()

def pump(sec, stop_on_sync=False):
    end, out = time.monotonic() + sec, []
    while time.monotonic() < end:
        if time.monotonic() - last_ka[0] >= 1: sock.sendall(b'\xFE'); last_ka[0] = time.monotonic()
        r, _, _ = select.select([sock], [], [], 0.05)
        if r:
            d = sock.recv(65536)
            if not d: raise SystemExit('mixer closed connection')
            new = []; parse(d, p, new); out += new
            if stop_on_sync and any(k == 'sysex' and len(m) > 9 and m[9] == 0x14 for k, m in new): break
    return out

def snapshot():
    sock.sendall(bytes(PREFIX + [0x7F, 0x10, 0x01, 0xF7]))
    msgs = pump(10, stop_on_sync=True)
    nrpn, cur, notes, sysex, other = {}, {}, {}, [], []
    for k, m in msgs:
        if k == 'sysex':
            if m[9] != 0x13: sysex.append(hx(m))
        elif m[0] & 0xF0 == 0xB0:
            cc, v = m[1], m[2]
            if cc == 0x63: cur['ch'] = v
            elif cc == 0x62: cur['id'] = v
            elif cc == 0x06: cur['va'] = v
            elif cc == 0x26: nrpn[f"{cur.get('ch',0):02X} {cur.get('id',0):02X} {v:02X}"] = cur.get('va')
            else: other.append(hx(m))
        elif m[0] & 0xF0 == 0x90: notes[f'{m[1]:02X}'] = m[2]
        else: other.append(hx(m))
    return {'nrpn': nrpn, 'notes': notes, 'sysex': sysex, 'other': other, 'count': len(msgs)}

def diff(A, B, tag):
    n = 0
    for sec in ('nrpn', 'notes'):
        for key in sorted(set(A[sec]) | set(B[sec])):
            if A[sec].get(key) != B[sec].get(key): log(f'DIFF {tag} {sec} [{key}]  {A[sec].get(key)} -> {B[sec].get(key)}'); n += 1
    for s_ in sorted(set(A['sysex']) ^ set(B['sysex'])): log(f"DIFF {tag} sysex {'old' if s_ in A['sysex'] else 'new'} only: {s_}"); n += 1
    for s_ in sorted(set(A['other']) ^ set(B['other'])): log(f"DIFF {tag} other {'old' if s_ in A['other'] else 'new'} only: {s_}"); n += 1
    return n

snaps = [snapshot()]; log(f"snapshot 0: {snaps[0]['count']} msgs, {len(snaps[0]['nrpn'])} NRPN keys, sysex {len(snaps[0]['sysex'])}, other {snaps[0]['other'][:20]}")
log(f'LISTENING {LISTEN} s — toggle the Ip 1+2 link now')
end = time.monotonic() + LISTEN
while time.monotonic() < end:
    for k, m in pump(8):
        if k == 'sysex':
            if m[9] != 0x13: log(f'SYSEX {hx(m)}')
        else: log(f'MSG   {hx(m)}')
    snaps.append(snapshot())
    n = diff(snaps[-2], snaps[-1], f'snap{len(snaps)-2}->{len(snaps)-1}')
    log(f'snapshot {len(snaps)-1}: {n} differences')
sock.close()
open(OUT, 'w').write('\n'.join(lines) + '\n')
json.dump(snaps, open(OUT + '.json', 'w'), indent=1)
log(f'written {OUT}')
