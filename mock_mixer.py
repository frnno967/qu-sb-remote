"""A small simulated Qu-SB speaking the same MIDI-over-TCP protocol (for --demo and testing)."""
import asyncio
import random
import time

import math

from qu_protocol import CHANNELS, BUSES, SYSEX_PREFIX, MidiParser, METER_LAYOUT, pack_7in8

N = 0  # MIDI channel 1
DEMO_NAMES = ['Kick', 'Snare', 'HiHat', 'Tom 1', 'Tom 2', 'OH L', 'OH R', 'Bass',
              'Gtr 1', 'Gtr 2', 'Keys L', 'Keys R', 'Vox 1', 'Vox 2', 'Vox 3', 'Pastor']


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
        }
        if c['kind'] == 'input':
            dsnake = i >= 16                       # pretend 17-32 come from a dSNAKE stage box
            st[c['ch']]['p'] = {0x57: 1 if dsnake else 0, 0x12: 0, 0x69: 1 if i in (0, 1) else 0,
                                0x19: 0x50 if i < 16 else 0x30, 0x51: 0, 0x52: 0x40}
            if dsnake: st[c['ch']]['p'][0x5D] = i - 16
        elif c['kind'] == 'stereo':
            st[c['ch']]['p'] = {0x54: 0x40, 0x51: 0}
        elif c['kind'] != 'mutegroup':
            st[c['ch']]['p'] = {0x51: 0}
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
    raw = bytearray()
    for v in vals: raw += (max(-128, min(127, round(v * 256) / 256)) * 256 + 0x8000).__int__().to_bytes(2, 'little')
    return pack_7in8(raw)


async def start_mock_mixer(port=51325, wiggle=True):
    st = _initial_state()
    ds = _ds_initial()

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
            if hi == 0x90 and d[1] and d[0] in st: st[d[0]]['mute'] = d[1] >= 0x40
            if hi == 0xB0:
                cc, v = d
                if cc == 0x63: acc['ch'] = v
                elif cc == 0x62: acc['id'] = v
                elif cc == 0x06: acc['va'] = v
                elif cc == 0x26 and acc.get('ch') in st:
                    x = st[acc['ch']]
                    if acc['id'] == 0x17: x['fader'] = acc['va']
                    elif acc['id'] == 0x20: x['send'][v] = acc['va']
                    elif acc['id'] == 0x16: x['pan'][v] = acc['va']
                    elif acc['id'] in ds: ds[acc['id']][v] = acc['va']
                    elif acc['id'] == 0x51:
                        x['p'][0x51] = acc['va']
                        if acc['va']:   # solo is exclusive by default on the Qu: cancel the others
                            for ch2, y in st.items():
                                if ch2 != acc['ch'] and y['p'].get(0x51):
                                    y['p'][0x51] = 0; nrpn(ch2, 0x51, 0, 0x07)
                    else: x['p'][acc['id']] = acc['va']

        def on_sysex(s):
            cmd = s[9] if len(s) > 9 else None
            if cmd == 0x10:
                out(SYSEX_PREFIX + [N, 0x11, 0x05, 1, 95, 0xF7])
                for c in CHANNELS:
                    x = st[c['ch']]
                    if c['kind'] != 'mutegroup': nrpn(c['ch'], 0x17, x['fader'], 0x07)
                    out([0x90 | N, c['ch'], 0x7F if x['mute'] else 0x3F, 0x80 | N, c['ch'], 0])
                    for pid, va in x['p'].items():
                        nrpn(c['ch'], pid, va, 0x07 if pid not in (0x57, 0x12, 0x5D) else 0x00)
                    if c['kind'] in ('input', 'stereo', 'fxret'):
                        for vx, v in x['send'].items(): nrpn(c['ch'], 0x20, v, vx)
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
                    nrpn(ch, 0x17, st[ch]['fader'], 0x07)
                else:
                    st[ch]['mute'] = not st[ch]['mute']
                    out([0x90 | N, ch, 0x7F if st[ch]['mute'] else 0x3F, 0x80 | N, ch, 0])

        async def meters():
            while not writer.is_closing():
                await asyncio.sleep(0.05)
                if meters_on[0]: out(SYSEX_PREFIX + [N, 0x13] + _meter_block(st, ds, time.monotonic()) + [0xF7])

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
            for t in tasks: t.cancel()
            writer.close()

    return await asyncio.start_server(client, '127.0.0.1', port)


if __name__ == '__main__':
    async def _main():
        srv = await start_mock_mixer(51325)
        print('Mock Qu-SB listening on 127.0.0.1:51325')
        async with srv: await srv.serve_forever()
    asyncio.run(_main())
