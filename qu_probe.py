#!/usr/bin/env python3
"""Qu mixer connection test. READ-ONLY: it never changes anything on the mixer.

    python3 qu_probe.py 192.168.1.70

It connects, asks for the mixer's model and full state, reads channel names, checks that the
keep-alive holds the connection open, captures a few seconds of meter data, then asks you to
move a fader and press a mute on the desk (or in Qu-Pad) so it can record exactly what the
mixer sends. Everything is written to qu_probe_log.txt; send that file back to the developer.
Standard library only, Python 3.8+.
"""
import argparse
import select
import socket
import sys
import time
from collections import Counter

PREFIX = [0xF0, 0x00, 0x00, 0x1A, 0x50, 0x11, 0x01, 0x00]
MODELS = {1: 'Qu-16', 2: 'Qu-24', 3: 'Qu-32', 4: 'Qu-Pac', 5: 'Qu-SB'}
PREAMP_IDS = {0x19, 0x69, 0x57, 0x12, 0x5D, 0x52, 0x54, 0x58, 0x59, 0x5A, 0x51}
PARAMS = {0x57: 'preamp source', 0x12: 'USB source', 0x5D: 'dSNAKE patch', 0x54: 'stereo trim', 0x58: 'dSNAKE gain',
          0x59: 'dSNAKE pad', 0x5A: 'dSNAKE 48V',
          0x17: 'fader', 0x16: 'pan', 0x20: 'send level', 0x50: 'send pre/post', 0x18: 'LR assign',
          0x55: 'mix assign', 0x40: 'DCA assign', 0x5C: 'mute grp assign', 0x19: 'gain', 0x52: 'trim',
          0x69: '48V', 0x6A: 'polarity', 0x13: 'HPF freq', 0x14: 'HPF in', 0x51: 'PAFL'}

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('host', help='mixer IP address')
ap.add_argument('--port', type=int, default=51325)
ap.add_argument('--flag', type=int, default=1, choices=[0, 1], help='Get System State flag (default 1)')
ap.add_argument('--interactive-seconds', type=int, default=20, help='how long to record desk moves (0 = skip)')
ap.add_argument('--log', default='qu_probe_log.txt')
args = ap.parse_args()

log_lines = []
def log(msg=''):
    print(msg, flush=True); log_lines.append(msg)
def hx(bs): return ' '.join(f'{b:02X}' for b in bs)

raw = []          # (t, direction, bytes)
t0 = time.monotonic()
def stamp(): return time.monotonic() - t0


class Parser:
    def __init__(self): self.status, self.data, self.sysex, self.msgs = 0, [], None, []
    def feed(self, buf):
        for b in buf:
            if b >= 0xF8: self.msgs.append(('rt', [b])); continue
            if b == 0xF0: self.sysex = [b]; continue
            if self.sysex is not None:
                self.sysex.append(b)
                if b == 0xF7: self.msgs.append(('sysex', self.sysex)); self.sysex = None
                continue
            if b & 0x80: self.status, self.data = b, []; continue
            if not self.status: continue
            self.data.append(b)
            if len(self.data) == (1 if (self.status & 0xF0) in (0xC0, 0xD0) else 2):
                self.msgs.append(('msg', [self.status] + self.data)); self.data = []
    def take(self):
        m, self.msgs = self.msgs, []; return m


def main():
    log(f'Qu probe – {time.strftime("%Y-%m-%d %H:%M:%S")} – target {args.host}:{args.port}')
    log(f'Python {sys.version.split()[0]} on {sys.platform}')
    log('')

    # 0. network discovery (what the app's "Find mixer" does)
    try:
        import asyncio
        sys.path.insert(0, __import__('os').path.dirname(__import__('os').path.abspath(__file__)))
        from discovery import discover, local_networks
        log(f'[0] This computer\'s networks: {", ".join(str(n) for n in local_networks()) or "none found"}')
        t = time.monotonic()
        found = asyncio.run(discover())
        log(f'    Discovery took {time.monotonic() - t:.1f} s and found {len(found)}:')
        for r in found:
            log(f"      {r['host']:15}  model={r.get('model')}  fw={r.get('firmware')}  via={r.get('via')}  "
                f"udp_reply={r.get('udp_raw') or '-'}  ({r.get('name') or ''})")
        if args.host not in [r['host'] for r in found]:
            log(f'    NOTE: {args.host} was not found by discovery.')
        time.sleep(1)   # let the mixer release the discovery connection
    except Exception as e:
        log(f'[0] Discovery error: {e}')
    log('')

    # 1. connect
    try:
        t = time.monotonic()
        sock = socket.create_connection((args.host, args.port), timeout=5)
        log(f'[1] TCP connected in {(time.monotonic() - t) * 1000:.0f} ms')
    except socket.timeout:
        log('[1] FAILED: timed out. Check the IP address and that this computer is on the same network as the mixer.'); return
    except ConnectionRefusedError:
        log('[1] FAILED: connection refused. The IP may be right but port 51325 is closed. '
            'Is another MIDI-over-TCP client (A&H MIDI Control, Companion, QLab) already connected? The Qu allows only one.'); return
    except OSError as e:
        log(f'[1] FAILED: {e}'); return
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.setblocking(False)
    p = Parser()
    closed = [False]
    last_ka = [0.0]

    def send(bs, note=''):
        raw.append((stamp(), 'TX', bytes(bs)))
        try: sock.sendall(bytes(bs))
        except OSError: closed[0] = True

    def pump(seconds, keepalive=True):
        end = time.monotonic() + seconds
        out = []
        while time.monotonic() < end and not closed[0]:
            if keepalive and time.monotonic() - last_ka[0] >= 1:
                send([0xFE]); last_ka[0] = time.monotonic()
            r, _, _ = select.select([sock], [], [], 0.05)
            if r:
                try: data = sock.recv(65536)
                except BlockingIOError: continue
                except OSError: closed[0] = True; break
                if not data: closed[0] = True; break
                raw.append((stamp(), 'RX', data))
                p.feed(data)
                out += p.take()
        return out

    # 2. system state + full sync
    send([0xFE])
    send(PREFIX + [0x7F, 0x10, args.flag, 0xF7])
    msgs = []
    sync_end = None
    t_req = time.monotonic()
    while time.monotonic() - t_req < 8 and not closed[0]:
        new = pump(0.25)
        msgs += new
        if any(k == 'sysex' and len(m) > 9 and m[9] == 0x14 for k, m in new):
            sync_end = time.monotonic() - t_req; break
    n = 0
    model = None
    for k, m in msgs:
        if k == 'sysex' and len(m) > 12 and m[9] == 0x11:
            n = m[8] if m[8] <= 0x0F else 0
            model = MODELS.get(m[10], f'unknown id {m[10]}')
            log(f'[2] Mixer: {model}, firmware {m[11]}.{m[12]}, MIDI channel {n + 1}   (raw: {hx(m)})')
    if not model: log('[2] WARNING: no System State reply (SysEx 0x11) received.')
    log(f'    Sync: {"finished in %.2f s" % sync_end if sync_end else "no end-of-sync (0x14) seen within 8 s"}')
    rt = Counter(m[0] for k, m in msgs if k == 'rt')
    log(f'    Realtime bytes received: {dict((f"{b:02X}", c) for b, c in rt.items()) or "none"}')

    # summarise NRPN and notes from the sync
    nrpn, cur, notes, other, sysex_cmds = Counter(), {}, 0, Counter(), Counter()
    preamp = []
    faders = {}
    for k, m in msgs:
        if k == 'msg':
            st = m[0] & 0xF0
            if st == 0xB0:
                cc, v = m[1], m[2]
                if cc == 0x63: cur['ch'] = v
                elif cc == 0x62: cur['id'] = v
                elif cc == 0x06: cur['va'] = v
                elif cc == 0x26:
                    nrpn[cur.get('id')] += 1
                    if cur.get('id') in PREAMP_IDS: preamp.append((cur.get('ch'), cur.get('id'), cur.get('va'), v))
                    if cur.get('id') == 0x17: faders[cur.get('ch')] = cur.get('va')
                else: other[f'CC {cc:02X}'] += 1
            elif st == 0x90: notes += 1
            else: other[f'status {m[0]:02X}'] += 1
        elif k == 'sysex' and len(m) > 9: sysex_cmds[f'{m[9]:02X}'] += 1
    log(f'    NRPN parameters in sync: ' + ', '.join(f'{PARAMS.get(i, "id %02X" % i if i is not None else "?")}×{c}' for i, c in nrpn.most_common()))
    log(f'    Note-on (mute) messages: {notes}; SysEx commands: {dict(sysex_cmds)}; other: {dict(other) or "none"}')
    log(f'    Preamp/phantom/solo settings reported ({len(preamp)}), as CH ID VA VX:')
    for i in range(0, min(len(preamp), 240), 12):
        log('      ' + '   '.join(f'{c:02X} {pid:02X} {va:02X} {vx:02X}' for c, pid, va, vx in preamp[i:i + 12]))
    fmt = lambda v: '?' if v is None else f'{v:02X}'
    log(f'    Raw fader values: Ip 1 = {fmt(faders.get(0x20))}, Main LR = {fmt(faders.get(0x67))}')

    # 3. channel names (inputs 1-32, ST1-3, LR)
    names = {}
    for ch in list(range(0x20, 0x40)) + [0x40, 0x41, 0x42, 0x67]:
        send(PREFIX + [n, 0x01, ch, 0xF7])
        for k, m in pump(0.03):
            if k == 'sysex' and len(m) > 10 and m[9] == 0x02:
                names[m[10]] = bytes(m[11:-1]).decode('ascii', 'replace')
    for k, m in pump(0.5):
        if k == 'sysex' and len(m) > 10 and m[9] == 0x02:
            names[m[10]] = bytes(m[11:-1]).decode('ascii', 'replace')
    log(f'[3] Names received: {len(names)}  ' + ', '.join(f'{ch:02X}="{nm}"' for ch, nm in sorted(names.items())))

    # 4. meters: find which meter positions follow a signal on input 1
    log('[4] METER TEST: for the next 8 seconds, make sound on INPUT 1 ONLY')
    log('    (talk or tap on the mic in input 1; keep other inputs quiet). Starting in 3 s…')
    pump(3)
    log('    Recording meters now…')
    send(PREFIX + [n, 0x12, 0x01, 0xF7])
    mm = pump(8)
    send(PREFIX + [n, 0x12, 0x00, 0xF7])
    mm += pump(0.5)
    blocks = [m for k, m in mm if k == 'sysex' and len(m) > 9 and m[9] == 0x13]
    sizes = Counter(len(b) for b in blocks)
    log(f'    Meter blocks: {len(blocks)} in 8 s; sizes (bytes): {dict(sizes)}')
    if blocks:
        from qu_protocol import meter_values, map_meters
        series = [meter_values(b[10:-1]) for b in blocks]
        nvals = len(series[0])
        peak = [max(sv[i] for sv in series if i < len(sv)) for i in range(nvals)]
        low = [min(sv[i] for sv in series if i < len(sv)) for i in range(nvals)]
        log(f'    Values per block: {nvals}')
        moving = [i for i in range(nvals) if peak[i] - low[i] > 6 and peak[i] > -60]
        log(f'    Positions that moved by more than 6 dB: {len(moving)}')
        for i in moving[:60]:
            log(f'      #{i:4d}  low {low[i]:7.1f} dB   peak {peak[i]:7.1f} dB')
        mp = [map_meters(sv) for sv in series]
        ip1 = max((m.get(0x20, (-90, -90, -90)) for m in mp), key=lambda x: x[2])
        log(f'    App reading for Input 1 (channel, channel, preamp) at loudest: {tuple(round(x, 1) for x in ip1)}')
        others = max(max(m.get(ch, (-90, -90, -90))[2] for ch in range(0x21, 0x40)) for m in mp)
        log(f'    Loudest preamp reading on inputs 2-32 (should be low if only input 1 had sound): {others:.1f} dB')
        log(f'    First meter block (raw): {hx(blocks[0])}')

    # 5. keep-alive: stay connected past the mixer's 12 s idle limit
    log('[5] Holding the connection for 15 s with keep-alive…')
    pump(15)
    log(f'    {"FAILED: mixer closed the connection" if closed[0] else "OK: connection still open"}')

    # 6. interactive capture
    if args.interactive_seconds and not closed[0]:
        log('')
        log(f'[6] For the next {args.interactive_seconds} s, on the DESK or in Qu-Pad please:')
        log('      • move the Input 1 fader up and down')
        log('      • press MUTE on Input 2 twice')
        log('      • change to Mix 1 sends and move Input 3’s send')
        log('      • recall a scene, if that is safe right now (optional)')
        got = pump(args.interactive_seconds)
        ev = [m for k, m in got if k != 'rt']
        log(f'    Captured {len(ev)} messages:')
        for k, m in ev[:150]: log(f'      {k:5} {hx(m)}')
        if len(ev) > 150: log(f'      … {len(ev) - 150} more in the raw dump')

    try: sock.close()
    except OSError: pass
    log('')
    log('Done. Nothing on the mixer was changed.')

    # raw dump
    with open(args.log, 'w', encoding='utf-8') as f:
        f.write('\n'.join(log_lines) + '\n\n===== RAW TRAFFIC (FE keep-alives omitted) =====\n')
        size = 0
        for t, d, bs in raw:
            if bs == b'\xFE' or set(bs) == {0xFE}: continue
            line = f'{t:8.3f} {d} {hx(bs)}\n'
            size += len(line)
            if size > 3_000_000: f.write('… truncated\n'); break
            f.write(line)
    print(f'\nLog written to {args.log}')


if __name__ == '__main__':
    main()
