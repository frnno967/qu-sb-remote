#!/usr/bin/env python3
"""Verify routing WRITES on a real Qu-SB (this CHANGES the mixer, then puts it back).
Make sure the Qu-SB Remote app is closed first (the mixer allows one MIDI client). snapshot Input 3's assign / pre-post / LR-assign,
flip each, confirm the mixer stored the flip, then RESTORE and confirm. Stdlib only."""
import socket, sys, time

HOST = sys.argv[1] if len(sys.argv) > 1 else '192.168.0.163'
PREFIX = [0xF0, 0x00, 0x00, 0x1A, 0x50, 0x11, 0x01, 0x00]
CH = 0x22  # Input 3
MIX1 = 0x00  # send VX for Mix 1

def feed(buf, st, cur, out):
    """Record out[(ch,id,vx)] = va on the VX byte (0x26), the last of the Qu's CH/ID/VA/VX order."""
    for b in buf:
        if b >= 0xF8: continue
        if b == 0xF0: st['sx'] = True; continue
        if st.get('sx'):
            if b == 0xF7: st['sx'] = False
            continue
        if b & 0x80: st['status'] = b; st['d'] = []; continue
        if (st.get('status', 0) & 0xF0) != 0xB0: continue
        st['d'].append(b)
        if len(st['d']) == 2:
            cc, v = st['d']; st['d'] = []
            if cc == 0x63: cur['ch'] = v
            elif cc == 0x62: cur['id'] = v
            elif cc == 0x06: cur['va'] = v
            elif cc == 0x26: out[(cur.get('ch'), cur.get('id'), v)] = cur.get('va')

def sync(s, sec=3.0):
    s.sendall(bytes(PREFIX + [0x7F, 0x10, 0x01, 0xF7])); st, cur, out = {}, {}, {}
    s.settimeout(0.4); t = l = time.monotonic()
    while time.monotonic() - t < sec:
        try: feed(s.recv(8192), st, cur, out)
        except socket.timeout: pass
        if time.monotonic() - l > 0.8: s.sendall(bytes([0xFE])); l = time.monotonic()
    return out

def learn_n(s):
    s.sendall(bytes(PREFIX + [0x7F, 0x10, 0x01, 0xF7])); s.settimeout(0.6); buf = b''; t = time.monotonic()
    while time.monotonic() - t < 1.0:
        try: buf += s.recv(4096)
        except socket.timeout: break
    i = buf.find(bytes([0xF0, 0x00, 0x00, 0x1A, 0x50, 0x11]))
    return buf[i + 8] & 0x0F if i >= 0 and len(buf) > i + 8 else 0

N = 0
def w(s, ch, pid, va, vx):
    b = 0xB0 | N
    s.sendall(bytes([b, 0x63, ch, b, 0x62, pid, b, 0x06, va & 0x7F, b, 0x26, vx & 0x7F])); time.sleep(0.2)

s = socket.create_connection((HOST, 51325), timeout=5)
s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1); s.sendall(bytes([0xFE]))
N = learn_n(s)
print(f'connected N={N} (status 0x{0xB0|N:02X})')

TESTS = [  # (id, vx, label)
    (0x55, MIX1, 'Assign to Mix 1'),
    (0x50, MIX1, 'Pre/Post Mix 1'),
    (0x18, 0x07, 'LR assign'),
]
st = sync(s)
orig = {(pid, vx): st.get((CH, pid, vx)) for pid, vx, _ in TESTS}
print('\nOriginal (Input 3):')
for pid, vx, lab in TESTS:
    print(f'  {lab:16} id=0x{pid:02X} vx=0x{vx:02X}  = {orig[(pid,vx)]}')

print('\nFlipping each and re-reading:')
ok_flip = True
for pid, vx, lab in TESTS:
    o = orig[(pid, vx)] or 0
    new = 0 if o == 1 else 1
    w(s, CH, pid, new, vx)
    got = sync(s).get((CH, pid, vx))
    good = got == new
    ok_flip &= good
    print(f'  {lab:16} {o} -> wrote {new} -> re-read {got}  {"OK" if good else "FAIL"}')

print('\nRestoring originals:')
ok_rest = True
for pid, vx, lab in TESTS:
    if orig[(pid, vx)] is not None:
        w(s, CH, pid, orig[(pid, vx)], vx)
chk = sync(s)
for pid, vx, lab in TESTS:
    got = chk.get((CH, pid, vx)); good = got == orig[(pid, vx)]
    ok_rest &= good
    print(f'  {lab:16} = {got}  {"OK" if good else "!! expected "+str(orig[(pid,vx)])}')
s.close()
print(f'\nRESULT: flips {"all OK" if ok_flip else "FAILED"}; restore {"all OK" if ok_rest else "FAILED"}')
