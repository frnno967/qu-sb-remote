"""A small simulated Qu-SB for --demo and testing. It speaks the same MIDI-over-TCP protocol as the
mixer, plus the part of Qu-Pad's protocol (TCP 51326) that qu_link.py uses for desk stereo links."""
import asyncio
import random
import struct
import time

import math

from qu_protocol import CHANNELS, BUSES, SYSEX_PREFIX, MidiParser, METER_LAYOUT, pack_7in8, PROC_SECTIONS, PROC, GEQ_ID, GEQ_BANDS
from qu_link import msg as link_msg, REC, INPUTS, DUCK_PARAMS, FX_PRESETS, FX_AT, FX_REC, FX_PARAMS, FX_CONTROLS, fx_word, FX_DELAY, time_word, REC_CMD, PLAY_CMD, SELECT_CMD, SEEK_CMD, LOAD_CMD, \
    DRIVE_FIELDS, TRACKS_AT, TRACKS, DIRECT_AT

N = 0  # MIDI channel 1
DEMO_NAMES = ['Kick', 'Snare', 'HiHat', 'Tom 1', 'Tom 2', 'OH L', 'OH R', 'Bass',
              'Gtr 1', 'Gtr 2', 'Keys L', 'Keys R', 'Vox 1', 'Vox 2', 'Vox 3', 'Pastor']
DEMO_LINKS = {10}       # desk-linked pairs at start, by zero-based left input: Keys L + Keys R (11+12)
# Parameters a desk link copies to the partner input. Pan and solo stay separate per channel.
LINKED_PARAMS = {0x17, 0x20, 0x19, 0x69, 0x52, 0x55, 0x50, 0x18} | {d['id'] for d in PROC}  # fader, sends, gain, 48V, trim, assign/pre-post/LR, processing
PROC_IDS = {d['id'] for d in PROC if d['id'] != GEQ_ID}     # processing settings travel with VX 00 (GEQ: VX = band)
# Processing defaults as a real Qu-SB reports them (fw 1.97), by parameter ID
PROC_DEFAULTS = {0x01: 0x40, 0x02: 0x15, 0x03: 0x38, 0x04: 0x00, 0x05: 0x40, 0x06: 0x2A, 0x07: 0x35,
                 0x09: 0x40, 0x0A: 0x59, 0x0B: 0x35, 0x0D: 0x40, 0x0E: 0x72, 0x0F: 0x38, 0x10: 0x00, 0x11: 0x01,
                 0x61: 0x01, 0x62: 0x32, 0x63: 0x11, 0x64: 0x00, 0x65: 0x57, 0x66: 0x5B, 0x67: 0x00, 0x68: 0x00,
                 0x41: 0x0B, 0x42: 0x36, 0x43: 0x3C, 0x44: 0x33, 0x45: 0x2A, 0x46: 0x00,
                 0x6B: 0x00, 0x6C: 0x00, 0x6D: 0x00, 0x13: 0x2C, 0x14: 0x00, 0x6A: 0x00, 0x71: 0x00}
# A few settings so the demo's processing screens have something to show (input index -> {id: value})
DEMO_PROC = {0: {0x46: 1, 0x44: 0x40, 0x01: 0x58, 0x02: 0x0C, 0x05: 0x28, 0x06: 0x38, 0x68: 1},   # Kick
             1: {0x46: 1, 0x14: 1, 0x13: 0x30, 0x09: 0x50},                                       # Snare
             12: {0x14: 1, 0x13: 0x3A, 0x68: 1, 0x66: 0x48, 0x0D: 0x4C, 0x10: 7},               # Vox 1
             15: {0x14: 1, 0x13: 0x38, 0x68: 1, 0x6D: 1, 0x6C: 0x10}}                # Pastor
HEARTBEAT_TIMEOUT = 6   # like the real mixer: no UDP heartbeat for this long closes the Qu-Pad connection


def _initial_state():
    st = {}
    for c in CHANNELS:
        i = c['ch'] - 0x20
        is_live = c['kind'] == 'input' and i < 16
        st[c['ch']] = {
            'fader': 0x50 + (i * 7) % 0x14 if is_live else (0x62 if c['kind'] == 'main' else 0),
            'mute': c['kind'] == 'input' and i >= 16,
            'name': DEMO_NAMES[i] if is_live else '',
            'send': {b['vx']: (0x30 + (i * 11 + b['vx'] * 17) % 0x30 if is_live and b['vx'] < 7 else 0)
                     for b in BUSES if b['vx'] is not None},
            'pan': {0x07: 0x25},
            'p': {},
            # assign: mostly on; drop a couple of channels from Mix 1 to show OFF. pre/post: a few pre.
            'asn': {b['vx']: (0 if (is_live and b['vx'] == 0 and i in (6, 7)) else 1)
                    for b in BUSES if b['vx'] is not None} if c['kind'] in ('input', 'stereo', 'fxret') else {},
            'pp': {b['vx']: (1 if (is_live and i in (11, 12) and b['vx'] < 4) else 0)
                   for b in BUSES if b['vx'] is not None} if c['kind'] in ('input', 'stereo', 'fxret') else {},
            # DCA / mute-group membership, 4 groups each (index 0-3)
            'dca': {g: 0 for g in range(4)} if c['kind'] in ('input', 'stereo', 'fxret') else {},
            'mg': {g: 0 for g in range(4)} if c['kind'] in ('input', 'stereo', 'fxret') else {},
        }
        if c['kind'] == 'input':
            dsnake = i >= 16                       # pretend 17-32 come from a dSNAKE stage box
            st[c['ch']]['p'] = {0x57: 1 if dsnake else 0, 0x12: 0, 0x69: 1 if i in (0, 1) else 0,
                                0x19: 0x50 if i < 16 else 0x30, 0x51: 0, 0x52: 0x40,
                                0x18: 0 if i == 7 else 1}   # Bass (i=7) not assigned to Main LR, as a demo
            if dsnake: st[c['ch']]['p'][0x5D] = i - 16
        elif c['kind'] == 'stereo':
            st[c['ch']]['p'] = {0x54: 0x40, 0x51: 0, 0x18: 1}
        elif c['kind'] != 'mutegroup':
            st[c['ch']]['p'] = {0x51: 0}
            if 0x64 <= c['ch'] <= 0x6D: st[c['ch']]['p'][0x56] = 0x25     # output balance: centre
            if c['kind'] in ('fxret', 'group'): st[c['ch']]['p'][0x18] = 1
        st[c['ch']]['geq'] = {}
        for sec in PROC_SECTIONS:
            if c['kind'] not in sec['kinds']: continue
            for d in PROC:
                if d['sec'] == sec['id'] and d['id'] != GEQ_ID: st[c['ch']]['p'][d['id']] = PROC_DEFAULTS.get(d['id'], 0)
            if sec['id'] == 'geq': st[c['ch']]['geq'] = {b: 0x40 for b in range(len(GEQ_BANDS))}
        if c['kind'] == 'input': st[c['ch']]['p'].update(DEMO_PROC.get(i, {}))
        # demo DCA groups: DCA 1 = drums (Kick/Snare/HiHat/Toms), DCA 2 = vocals (Vox 1-3, Pastor)
        if c['kind'] == 'input' and i in (0, 1, 2, 3, 4): st[c['ch']]['dca'][0] = 1
        if c['kind'] == 'input' and i in (12, 13, 14, 15): st[c['ch']]['dca'][1] = 1
    st[0x67]['geq'].update({2: 0x48, 3: 0x46, 12: 0x38, 13: 0x36, 22: 0x44})   # a little GEQ on Main LR
    st[0x67]['p'][0x71] = 1
    return st


def _ds_initial():
    return {0x58: {k: 0x40 for k in range(16)}, 0x59: {k: 0 for k in range(16)}, 0x5A: {k: 0 for k in range(16)}}


def _meter_block(st, ds, t):
    """Build a meter payload in the Qu-32/Pac/SB layout from a made-up signal."""
    def lvl(v):        # fader/send value -> approximate dB change
        return -90 if v == 0 else (v - 0x62) * 0.35
    vals = []
    def signal(ch):
        x = st[ch]; i = ch - 0x20
        if x['p'].get(0x57) == 1: g = -5 + ds[0x58].get(x['p'].get(0x5D, 0), 0) * 65 / 127 - 10
        else: g = -5 + x['p'].get(0x19, 0) * 65 / 127
        src = -50 + 8 * math.sin(t * (1.3 + i * 0.37)) + 6 * math.sin(t * 7.1 + i)   # wobbling "audio"
        return min(18, src + g) if (0 <= i < 16 or x['p'].get(0x57) == 1) else -90
    for kind, chans, size in METER_LAYOUT:
        for ch in chans:
            if kind == 'skip': vals += [-90] * size; continue
            if kind in ('in', 'st_in'):
                pre = signal(ch) if kind == 'in' else -30 + 5 * math.sin(t)
                post = -90 if st[ch]['mute'] else pre
                block = [pre, pre, post, post, -90, -90, post, 0, 0, 0]
            else:
                lv = -12 + 4 * math.sin(t * 2 + ch) + lvl(st[ch]['fader'])
                block = [-90, lv, lv, lv, lv, -90 if st[ch]['mute'] else lv, lv, -90, 0, 0]
            vals += block if size == 10 else block + block     # stereo: L block then R block
    # Stereo Monitor block (16 values, 640-655) then RTA L (656-686) and RTA R (687-717),
    # so --demo exercises the EQ-screen RTA overlay. The recorder panel reads Main L/R from the monitor block.
    main = -12 + lvl(st[0x67]['fader'])
    vals += [main + 4 * math.sin(t * 2.1 + k % 2) for k in range(16)]
    for side in range(2):
        for k in range(31):
            db = -82 + 26 * math.exp(-((k - 8) ** 2) / 40) + 10 * max(0, 1 - abs(k - 19) / 19) \
                 + 6 * math.sin(t * 2.5 + k * 0.6 + side)
            vals.append(max(-90, min(0, db)))
    raw = bytearray()
    for v in vals: raw += (max(-128, min(127, round(v * 256) / 256)) * 256 + 0x8000).__int__().to_bytes(2, 'little')
    return pack_7in8(raw)


async def start_mock_mixer(port=51325, wiggle=True, link_port=0):
    """Start the simulated mixer. Returns the MIDI server; its .link_port is the Qu-Pad-protocol port."""
    st = _initial_state()
    ds = _ds_initial()
    links = set(DEMO_LINKS)
    midi_outs = set()       # out() of every connected MIDI client: the desk reports changes to all of them

    def out_all(data):
        for o in list(midi_outs): o(data)

    def nrpn_all(ch, pid, va, vx):
        out_all([0xB0 | N, 0x63, ch, 0x62, pid, 0x06, va, 0x26, vx])

    def mute_all(ch):
        out_all([0x90 | N, ch, 0x7F if st[ch]['mute'] else 0x3F, 0x80 | N, ch, 0])

    def partner(ch):
        i = ch - 0x20
        return 0x20 + (i ^ 1) if 0 <= i < INPUTS and (i & ~1) in links else None

    def copy_param(ch, pid, vx, to):
        x, y = st[ch], st[to]
        if pid == 0x17: y['fader'] = va = x['fader']
        elif pid == 0x20: y['send'][vx] = va = x['send'].get(vx, 0)
        elif pid == 0x55: y['asn'][vx] = va = x['asn'].get(vx, 1)
        elif pid == 0x50: y['pp'][vx] = va = x['pp'].get(vx, 0)
        elif pid in x['p']: y['p'][pid] = va = x['p'][pid]
        else: return
        nrpn_all(to, pid, va, vx)

    def follow(ch, pid, vx):
        """A linked input changed: move its partner the same way and report it, like the desk does."""
        p = partner(ch)
        if p is not None and pid in LINKED_PARAMS: copy_param(ch, pid, vx, p)

    def follow_mute(ch):
        p = partner(ch)
        if p is not None: st[p]['mute'] = st[ch]['mute']; mute_all(p)

    async def client(reader, writer):
        last = [time.monotonic()]
        acc = {}
        meters_on = [False]

        def out(data):
            if not writer.is_closing(): writer.write(bytes(data))

        def nrpn(ch, pid, va, vx):
            out([0xB0 | N, 0x63, ch, 0x62, pid, 0x06, va, 0x26, vx])  # running status

        def on_msg(s, d):
            hi = s & 0xF0
            if hi == 0x90 and d[1] and d[0] in st: st[d[0]]['mute'] = d[1] >= 0x40; follow_mute(d[0])
            if hi == 0xB0:
                cc, v = d
                if cc == 0x63: acc['ch'] = v
                elif cc == 0x62: acc['id'] = v
                elif cc == 0x06: acc['va'] = v
                elif cc == 0x26 and acc.get('ch') in st:
                    x = st[acc['ch']]
                    if acc['id'] == 0x17: x['fader'] = acc['va']
                    elif acc['id'] == 0x20: x['send'][v] = acc['va']
                    elif acc['id'] == 0x55: x['asn'][v] = acc['va']
                    elif acc['id'] == 0x50: x['pp'][v] = acc['va']
                    elif acc['id'] == 0x40: x['dca'][acc['va'] & 0x0F] = 1 if acc['va'] & 0x40 else 0
                    elif acc['id'] == 0x5C: x['mg'][acc['va'] & 0x0F] = 1 if acc['va'] & 0x40 else 0
                    elif acc['id'] == 0x16: x['pan'][v] = acc['va']
                    elif acc['id'] == GEQ_ID: x['geq'][v] = acc['va']
                    elif acc['id'] in ds: ds[acc['id']][v] = acc['va']
                    elif acc['id'] == 0x51:
                        x['p'][0x51] = acc['va']
                        nrpn(acc['ch'], 0x51, acc['va'], 0x07)          # the desk echoes it
                        if acc['va']:   # solo is exclusive by default on the Qu: cancel the others
                            for ch2, y in st.items():
                                if ch2 != acc['ch'] and y['p'].get(0x51):
                                    y['p'][0x51] = 0; nrpn(ch2, 0x51, 0, 0x07)
                    else: x['p'][acc['id']] = acc['va']
                    follow(acc['ch'], acc['id'], v)

        def on_sysex(s):
            cmd = s[9] if len(s) > 9 else None
            if cmd == 0x10:
                out(SYSEX_PREFIX + [N, 0x11, 0x05, 1, 95, 0xF7])
                for c in CHANNELS:
                    x = st[c['ch']]
                    if c['kind'] != 'mutegroup': nrpn(c['ch'], 0x17, x['fader'], 0x07)
                    out([0x90 | N, c['ch'], 0x7F if x['mute'] else 0x3F, 0x80 | N, c['ch'], 0])
                    for pid, va in x['p'].items():
                        if pid == 0x51 and not va: continue      # the desk only mentions the solos that are on
                        nrpn(c['ch'], pid, va, 0x00 if pid in PROC_IDS or pid in (0x57, 0x12, 0x5D) else 0x07)
                    for band, va in x['geq'].items(): nrpn(c['ch'], GEQ_ID, va, band)
                    if c['kind'] in ('input', 'stereo', 'fxret'):
                        for vx, v in x['send'].items(): nrpn(c['ch'], 0x20, v, vx)
                        for vx, v in x.get('asn', {}).items(): nrpn(c['ch'], 0x55, v, vx)
                        for vx, v in x.get('pp', {}).items(): nrpn(c['ch'], 0x50, v, vx)
                        for g, on in x.get('dca', {}).items(): nrpn(c['ch'], 0x40, (0x40 if on else 0) | g, 0x07)
                        for g, on in x.get('mg', {}).items(): nrpn(c['ch'], 0x5C, (0x40 if on else 0) | g, 0x07)
                        nrpn(c['ch'], 0x16, x['pan'][0x07], 0x07)
                for pid, socks in ds.items():
                    for sock, va in socks.items(): nrpn(0x20, pid, va, sock)
                out(SYSEX_PREFIX + [N, 0x14, 0xF7])
            elif cmd == 0x01 and s[10] in st:
                out(SYSEX_PREFIX + [N, 0x02, s[10]] + list(st[s[10]]['name'].encode()) + [0xF7])
            elif cmd == 0x12:
                meters_on[0] = bool(s[10])
            elif cmd == 0x03 and s[10] in st:
                st[s[10]]['name'] = bytes(s[11:-1]).decode('ascii', 'replace')

        parser = MidiParser(on_msg, on_sysex)

        async def sense():
            while not writer.is_closing():
                out([0xFE])
                if time.monotonic() - last[0] > 12: writer.close(); return  # real Qu behaviour
                await asyncio.sleep(0.3)

        async def wiggler():
            while not writer.is_closing():
                await asyncio.sleep(4)
                ch = 0x20 + random.randrange(16)
                if random.random() < 0.7:
                    st[ch]['fader'] = max(0, min(0x7F, st[ch]['fader'] + round((random.random() - 0.5) * 20)))
                    nrpn_all(ch, 0x17, st[ch]['fader'], 0x07); follow(ch, 0x17, 0x07)
                else:
                    st[ch]['mute'] = not st[ch]['mute']
                    mute_all(ch); follow_mute(ch)

        async def meters():
            while not writer.is_closing():
                await asyncio.sleep(0.05)
                if meters_on[0]: out(SYSEX_PREFIX + [N, 0x13] + _meter_block(st, ds, time.monotonic()) + [0xF7])

        midi_outs.add(out)
        tasks = [asyncio.ensure_future(sense()), asyncio.ensure_future(meters())]
        if wiggle: tasks.append(asyncio.ensure_future(wiggler()))
        try:
            while True:
                data = await reader.read(4096)
                if not data: break
                last[0] = time.monotonic()
                parser.feed(data)
        except ConnectionError:
            pass
        finally:
            midi_outs.discard(out)
            for t in tasks: t.cancel()
            writer.close()

    # ---- Qu-Pad protocol, desk links, ducker, FX presets and Qu-Drive only (see qu_link.py for the message formats) ----
    link_writers = set()
    last_heartbeat = [time.monotonic()]

    class Heartbeat(asyncio.DatagramProtocol):
        def datagram_received(self, data, addr):
            if data[:2] == b'\x7f\x25': last_heartbeat[0] = time.monotonic()

    loop = asyncio.get_running_loop()
    udp, _ = await loop.create_datagram_endpoint(Heartbeat, local_addr=('127.0.0.1', 0))
    udp_port = udp.get_extra_info('sockname')[1]

    duck_defaults = {24: 0x7E98, 26: 0x8963, 28: 0x7B60, 30: 0x5C00, 32: 0x9400}   # record offset -> value
    duck = [{**duck_defaults, 34: 0, 35: 0, 36: 0, 38: 0} for _ in range(INPUTS)]
    fx = [23, 32, 20, 2]                       # preset in each FX unit: EMT 250, Hall 480, Delay Vocal, ADT Classic
    delay_defaults = {5: time_word(234), 6: 0x8000, 7: time_word(351)}      # only used by delays
    def fx_defaults(preset):                   # the real presets' settings aren't in the app: use the middle
        mid = {p['slot']: fx_word(p, p['top'] // 2) for p in FX_CONTROLS if p['type'] == FX_PRESETS[preset][1]}
        return {**mid, **(delay_defaults if FX_PRESETS[preset][1] == FX_DELAY else {})}
    fx_params = [fx_defaults(p) for p in fx]
    tracks, direct = [*range(1, 17), 59, 60], [0]      # inputs 1-16, Main L/R; Insert Sends
    duck_offsets = {p['cmd']: p['off'] for p in DUCK_PARAMS}

    # Qu-Drive: recorders, players, and the sample counters sent to identified clients. As on the desk, a
    # multitrack start without arming plays the selected track, and selecting a missing track is ignored.
    rec = {k: {'armed': False, 'since': None, 'count': 0} for k in ('st', 'mt')}
    player = {k: {'files': [s * 48000 for s in secs], 'num': 0, 'on': k == 'mt', 'pos': 0, 'since': None}
              for k, secs in (('st', (12, 8)), ('mt', (21, 15)))}

    scenes = {0: b'Soundcheck', 1: b'Main set', 98: b'Test 1'}

    def scene_rec(n):
        return struct.pack('<HB5x32s', n, n in scenes, scenes.get(n, b''))

    def rec_count(r):
        return int((time.monotonic() - r['since']) * 48000) if r['since'] else r['count']

    def play_len(p):
        return p['files'][p['num']] if p['on'] and p['num'] < len(p['files']) else 0

    def play_pos(p):
        pos = p['pos'] + (int((time.monotonic() - p['since']) * 48000) if p['since'] else 0)
        if pos >= play_len(p): p.update(pos=0, since=None); pos = 0       # end of the track
        return pos

    def set_play(kind, v):
        p = player[kind]
        pos = play_pos(p)
        if v == 2: p.update(pos=0, since=None)
        elif v == 3 and play_len(p): p.update(pos=pos, since=None if p['since'] else time.monotonic())

    def set_rec(kind, v):
        r, p = rec[kind], player[kind]
        if v == 4 and not r['since'] and not r['armed']:
            r.update(armed=True, count=0)
            p.update(pos=0, since=None)
            if kind == 'mt': r['was'], p['num'] = p['num'], len(p['files'])
        elif v == 3 and r['armed']:
            r.update(armed=False, since=time.monotonic())
        elif v == 3 and kind == 'mt' and not r['since']:
            set_play('mt', 3)
        elif v == 2:
            if r['since']: p['files'].append(rec_count(r))
            elif r['armed'] and kind == 'mt': p['num'] = r['was']
            elif kind == 'mt': set_play('mt', 2)
            r.update(armed=False, count=rec_count(r), since=None)

    def set_drive(cmd, v):
        for k in ('st', 'mt'):
            p = player[k]
            if cmd == REC_CMD[k]: set_rec(k, v)
            elif cmd == PLAY_CMD[k]: set_play(k, v)
            elif cmd == SELECT_CMD[k] and v < len(p['files']): p.update(num=v, pos=0, since=None)
            elif cmd == SEEK_CMD[k] and v < play_len(p): p.update(pos=v, since=p['since'] and time.monotonic())
        if cmd == LOAD_CMD: player['st']['on'] = bool(v)

    def drive_counters():
        d = bytearray(89)
        v = {'mt_max': 0x110F0000 if rec['mt']['since'] else 0, 'st_max': 0x2AAA8000, 'st_rate': 48000, 'st_on': player['st']['on']}
        for k, p in player.items():
            v.update({k + '_rec': rec_count(rec[k]), k + '_pos': play_pos(p), k + '_len': play_len(p), k + '_num': p['num']})
        for k, n in v.items(): struct.pack_into('<' + DRIVE_FIELDS[k][1], d, DRIVE_FIELDS[k][0], n)
        return link_msg(0x27, bytes(d))

    async def send_counters(addr):
        while True:
            udp.sendto(drive_counters(), addr)
            await asyncio.sleep(0.05)

    def set_f7(m):
        if m[1] == 0x46:
            set_drive(m[3], int.from_bytes(m[5:9], 'little'))
            return
        if m[1] == 0x15:                       # multitrack track sources
            if m[3] == 0x23 and m[5] < TRACKS: tracks[m[5]] = m[6]
            if m[3] == 0x27: direct[0] = m[5]
            return
        if m[1] == 0x11:                       # FX preset recall
            n, preset = m[5], int.from_bytes(m[7:9], 'little')
            if n < 4 and preset < len(FX_PRESETS): fx[n] = preset; fx_params[n] = fx_defaults(preset)
            return
        if m[1] == 0x1A:                       # one FX parameter
            if m[5] < 4 and m[6] < 24: fx_params[m[5]][m[6]] = int.from_bytes(m[7:9], 'little')
            return
        off, inp = duck_offsets.get((m[1], m[3])), m[5]
        if off is None or inp >= INPUTS: return
        duck[inp][off] = int.from_bytes(m[7:9], 'little')
        if off == 36 and duck[inp][36]: duck[inp].update(duck_defaults)     # Gang resets these, as the desk does

    def state_dump():
        d = bytearray(25888)                        # header, one record per input, ..., FX units, ...
        for n, preset in enumerate(fx):
            name, kind = FX_PRESETS[preset]
            at = FX_AT + n * FX_REC
            d[at - 1] = kind
            d[at:at + len(name)] = name.encode()
            for i, v in fx_params[n].items(): d[at + FX_PARAMS + 2 * i:at + FX_PARAMS + 2 * i + 2] = v.to_bytes(2, 'little')
        for i in range(INPUTS):
            for off, v in duck[i].items():
                d[REC * (i + 1) + off:REC * (i + 1) + off + (2 if off in duck_defaults else 1)] = v.to_bytes(2 if off in duck_defaults else 1, 'little')
            if (i & ~1) in links: d[REC + i * REC] = 1
        d[TRACKS_AT:TRACKS_AT + TRACKS] = bytes(tracks)
        d[DIRECT_AT] = direct[0]
        return bytes(d)

    def set_link(first, on):
        if first % 2 or not 0 <= first < INPUTS: return
        if on:
            # linking copies the left input's settings to the right one, as the desk does
            left, right = 0x20 + first, 0x20 + first + 1
            for pid in (0x17, 0x19, 0x69, 0x52): copy_param(left, pid, 0x07, right)
            for vx in st[left]['send']: copy_param(left, 0x20, vx, right)
            st[right]['mute'] = st[left]['mute']; mute_all(right)
            links.add(first)
        else:
            links.discard(first)
        # the mixer echoes the change to every Qu-Pad client, then sends a 9-byte F7 notice
        note = link_msg(0x09, bytes([0, first + 1, 1 if on else 0, 0, 0, 0]) + b'\xff' * 4)
        note += bytes([0xF7, 0x22, 0x15, 0x26, 0x02, first + 1, 0xFF, 1 if on else 0, 0x00])
        for w in list(link_writers):
            if not w.is_closing(): w.write(note)

    async def link_client(reader, writer):
        async def watchdog():
            while not writer.is_closing():
                await asyncio.sleep(1)
                if time.monotonic() - last_heartbeat[0] > HEARTBEAT_TIMEOUT: writer.close()
        link_writers.add(writer)
        dog = counters = None
        client_udp = 0
        try:
            while True:
                head = await reader.readexactly(4)
                if head[0] == 0xF7:
                    m = head + await reader.readexactly(5)
                    if m[1] == 0x0F:                               # scenes (the desk doesn't answer us)
                        n = int.from_bytes(m[7:9], 'little')
                        if m[3] == 0x06: scenes.setdefault(n, b'')
                        if m[3] == 0x08: scenes.pop(n, None)
                    else: set_f7(m)
                    continue
                if head[0] != 0x7F: break
                ty, payload = head[1], await reader.readexactly(int.from_bytes(head[2:4], 'little'))
                if ty == 0x00:                                     # hello: reply with our UDP port
                    client_udp = int.from_bytes(payload[:2], 'little')
                    writer.write(link_msg(0x00, udp_port.to_bytes(2, 'little')))
                    last_heartbeat[0] = time.monotonic()
                    dog = dog or asyncio.ensure_future(watchdog())
                elif ty == 0x04 and payload == b'\x00\x01':          # identify
                    writer.write(link_msg(0x01, bytes([5, 1, 0x5F, 1]) + bytes(8)))
                    counters = counters or asyncio.ensure_future(send_counters(('127.0.0.1', client_udp)))
                elif ty == 0x04 and payload[:1] in (b'\x19', b'\x1b') and len(payload) == 4:      # track names
                    kind, reply = ('mt', 0x20) if payload[0] == 0x19 else ('st', 0x22)
                    first = int.from_bytes(payload[2:], 'little')
                    names = [(i, b'QU-MT%03d' % (i + 1) if kind == 'mt' else b'QU-ST%03d.WAV' % (i + 1)) for i in range(len(player[kind]['files']))]
                    writer.write(link_msg(reply, b'\x01\x00' + b''.join(struct.pack('<H14s', i, n) for i, n in names[first:first + payload[1]])))
                elif ty == 0x04 and payload[:1] == b'\x0f':         # scene list
                    writer.write(link_msg(0x16, b'\1\0' + b''.join(map(scene_rec, range(100)))))
                elif ty == 0x17 and len(payload) == 40:            # scene name: an empty scene becomes a stored one
                    n = int.from_bytes(payload[:2], 'little')
                    scenes[n] = payload[8:].rstrip(b'\0')
                elif ty == 0x04 and payload[:1] == b'\x02':
                    writer.write(link_msg(0x06, state_dump()))
                elif ty == 0x09 and len(payload) >= 3:
                    set_link(payload[0], bool(payload[2]))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            link_writers.discard(writer)
            if dog: dog.cancel()
            if counters: counters.cancel()
            writer.close()

    link_srv = await asyncio.start_server(link_client, '127.0.0.1', link_port)
    srv = await asyncio.start_server(client, '127.0.0.1', port)
    srv.link_server = link_srv
    srv.link_port = link_srv.sockets[0].getsockname()[1]
    return srv


if __name__ == '__main__':
    async def _main():
        srv = await start_mock_mixer(51325, link_port=51326)
        print('Mock Qu-SB listening on 127.0.0.1:51325 (MIDI) and 51326 (desk links)')
        async with srv: await srv.serve_forever()
    asyncio.run(_main())
