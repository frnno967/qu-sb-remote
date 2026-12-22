#!/usr/bin/env python3
"""Desk channel links, the ducker, FX presets and settings, and the USB recorder (Qu-Drive) on a Qu mixer, over the Qu-Pad protocol (TCP 51326). Standard library only.

The Qu's MIDI protocol has no link, ducker or FX recall command, but Qu-Pad's own protocol does. Worked out from a
Qu-Pad capture against a Qu-SB on firmware 1.97 (not documented by Allen & Heath):

  TCP messages: 0x7F, type, length (uint16 little-endian), payload. The mixer also sends 9-byte
  messages starting 0xF7.
    7F 00 <port LE16>         hello: the client's UDP port; the mixer replies with its own UDP port
    7F 04 <id> 00             request; id 02 -> 7F 06 full-state dump
    7F 06 <dump>              state: 192-byte header, then a 192-byte record per input;
                              byte 0 of a record is 1 when that input is linked
    7F 09 <a> <b> <on> 00 00 00 FF FF FF FF
                              link (on=1) or unlink (on=0) inputs a and b (zero-based, a even).
                              The mixer echoes it as 00 <b> <on> ...
    F7 44 44 <param> 00 <input> 00 <value LE16>
                              set a ducker value (DUCK_PARAMS); not echoed or announced to anyone
    F7 47 47 06 00 <input> 00 <0|1> 00
                              channel's Ducker/Insert switch: 0 insert FX, 1 ducker
    F7 11 11 09 00 <fx unit> 00 <preset LE16>
                              recall a factory preset (index in FX_PRESETS) into FX unit 0-3
    F7 1A 1A 06 00 <fx unit> <param> <value LE16>
                              set one parameter of the effect in an FX unit (FX_CONTROLS)
    7F 04 00 01               identify: the mixer replies 7F 01 and starts sending the Qu-Drive counters
                              (UDP 7F 27). It allows few identified clients and closes extra ones, so
                              this is only sent once someone opens the Qu-Drive panel
    F7 46 46 <1B|13> 00 <value LE32>
                              stereo (1B) or multitrack (13) recorder: 4 arm, 3 start, 2 stop. For multitrack
                              3 is also play/pause. We get no reply; watch the counters
    F7 46 46 <cmd> 00 <value LE32>
                              playback: PLAY_CMD, SELECT_CMD (track index), SEEK_CMD (samples), LOAD_CMD
    7F 04 <1B|19> <count> <first LE16>
                              stereo (1B) or multitrack (19) track names: answered with 7F 22 or 7F 20 (_on_list)
    7F 04 0F 00               scene list: 7F 16, 01 00, then 100 records of 40 bytes: number from zero (LE16),
                              1 if stored, 5 unknown bytes, name (up to 14 characters, zero-padded).
                              Changes made by other clients aren't announced
    7F 17 <record>            name a scene (an empty one then counts as stored). Qu-Pad gets
                              7F 16, 00 00 and the new record back; we get no answer, so read the list
    F7 0F 0F <06|08> 00 00 00 <scene LE16>
                              store the current mix in a scene (06) or clear it (08); no answer either.
                              0C picks Qu-Pad's "Next" scene. Other numbers are unknown: DON'T try them, Qu-Pad
                              has a Reset Mix Settings button on the same page
    F7 15 15 23 00 <track> <source> 00 00
                              source of USB output / multitrack track 0-31 (ids: qu_protocol.TRACK_SOURCES)
    F7 15 15 27 00 <0|1> 00 00 00
                              channel, ST and group sources: 0 Insert Sends, 1 Direct Outs
  UDP: the client sends 7F 25 00 00 to the mixer's UDP port every second, or the mixer closes the
  TCP connection after about 6 s. The mixer streams meters to the client's UDP port; we ignore them.

Command line (for testing):
  qu_link.py [--ip IP]                  show which pairs are linked (read-only)
  qu_link.py [--ip IP] --set 7 on|off   link/unlink the pair starting at input 7
"""
import asyncio
import math
import socket
import struct
import time

PORT = 51326
REC = 192
INPUTS = 32
SCENES, SCENE_REC, SCENE_NAME = 100, 40, 14        # scenes, bytes per scene record, longest name
SCENE_STORE, SCENE_CLEAR = 0x06, 0x08
SCENES_EVERY = 20   # seconds between reads of the scene list
STATE_EVERY = 2     # seconds between state requests: ducker changes made elsewhere aren't announced

# Ducker settings, in each input's record of the state dump. Checked against Qu-Pad (Qu-SB, fw 1.97).
# cmd: the two bytes after F7 and the parameter number; off: byte offset in the record; base: the mixer's
# number for the lowest setting. The app uses value - base, so every setting runs 0..top.
# The rest is the same description the app's MIDI settings use (qu_protocol.PROC).
def _d(id, name, cmd, off, scale, base=0, top=1, **kw):
    return dict(id='dk_' + id, sec='duck', name=name, cmd=cmd, off=off, scale=scale, base=base, top=top,
                verified=True, **kw)


DUCK_SOURCES = {0: 'None'}
DUCK_SOURCES.update({i: 'CH %d' % i for i in range(1, 33)})
DUCK_SOURCES.update({33 + i: 'ST %d %s' % (i // 2 + 1, 'LR'[i % 2]) for i in range(6)})
DUCK_SOURCES.update({39 + i: 'FX %d Ret %s' % (i // 2 + 1, 'LR'[i % 2]) for i in range(8)})
DUCK_SOURCES.update({47 + i: 'Mix %d' % (i + 1) for i in range(4)})
DUCK_SOURCES.update({51 + i: 'Mix %d %s' % (i + 5, 'LR'[i % 2]) for i in range(6)})
DUCK_SOURCES.update({57: 'LR Pre L', 58: 'LR Pre R', 59: 'LR L', 60: 'LR R', 61: 'L+R Pre', 62: 'L+R'})
DUCK_SOURCES.update({63 + i: 'Grp %d %s' % (i + 1, 'LR'[i % 2]) for i in range(8)})
DUCK_SOURCES.update({71 + i: 'MTX %d %s' % (i + 1, 'LR'[i % 2]) for i in range(4)})
DUCK_SOURCES.update({83: 'PAFL L', 84: 'PAFL R'})      # 75-82 were never seen in Qu-Pad's list

DUCK_PARAMS = [
    _d('in', 'In', (0x44, 0x06), 34, 'bool'),
    _d('sel', 'Slot', (0x47, 0x06), 38, 'enum', options=['Insert FX', 'Ducker']),
    _d('gang', 'Trigger', (0x44, 0x08), 36, 'enum', options=['Single', 'Gang']),
    _d('src', 'Source', (0x44, 0x0E), 35, 'list', top=84, options=sorted(DUCK_SOURCES.items())),
    _d('thr', 'Threshold', (0x44, 0x09), 30, 'lin', 0x3800, 0x5A00, min=-72, max=18, unit='dB'),
    _d('depth', 'Depth', (0x44, 0x0A), 32, 'lin', 0x8000, 0x3C00, min=0, max=60, unit='dB', sign=False),
    _d('att', 'Attack', (0x44, 0x0B), 24, 'log', 0x641A, 8800, min=20, max=600, unit='ms'),
    _d('hold', 'Hold', (0x44, 0x0C), 28, 'log', 0x6B1B, 14286, min=40, max=10000, unit='ms'),
    _d('rel', 'Release', (0x44, 0x0D), 26, 'log', 0x7DA0, 7752, min=250, max=5000, unit='ms'),
]
DUCK_BY_ID = {d['id']: d for d in DUCK_PARAMS}

# Factory FX presets in the mixer's own order, (name, effect type). The index is what the recall command
# takes: 23 recalls, covering every type, were checked against Qu-Pad (Qu-SB, fw 1.97).
FX_PRESETS = [
    ('ADT 2Trk Vox', 9), ('ADT Choral Dly', 9), ('ADT Classic', 9), ('ADT EkoChorus', 9), ('Arena 1', 3),
    ('Arena 2', 3), ('Chamber Large', 3), ('Chamber Mid', 3), ('Chamber Small', 3), ('Chorus Bright', 8),
    ('Chorus Classic', 8), ('Chorus Deep', 8), ('Delay 2tap', 10), ('Delay Brass', 10),
    ('Delay Kraftwerk', 10), ('Delay Perc', 10), ('Delay Sax', 10), ('Delay Shimmer', 10),
    ('Delay Slap', 10), ('Delay Stereo', 10), ('Delay Vocal', 10), ('Delay Vocal 2', 10), ('EMT + Echo', 4),
    ('EMT 250', 4), ('EMT HF Vocal', 4), ('EMT Large', 4), ('EMT Live', 4), ('Empty Rack', 0),
    ('Flange Classic', 7), ('Flange Hard', 7), ('Flange Jangle', 7), ('Flange Space', 7), ('Hall 480', 2),
    ('Hall 481 Live', 2), ('Hall 482 Live', 2), ('Hall Barfoot', 2), ('Hall Brass', 3), ('Hall Bright', 2),
    ('Hall Choral HF', 2), ('Hall Drums', 3), ('Hall Echo', 3), ('Hall Large', 2), ('Hall Massive', 3),
    ('Hall Natural Small', 3), ('Hall Small Vocal', 2), ('Hall Small/Stage', 3), ('Hall Strings', 2),
    ('Hall Wide Large', 2), ('Hall Wide Small', 3), ('Overheads', 2), ('Plate Big Echo', 2),
    ('Plate Bright', 2), ("Plate Gold Dly'd", 2), ('Plate Gold US', 2), ('Plate Keys Barfoot', 2),
    ('Plate Perc', 2), ('Plate Small Space', 2), ('Plate Snare', 2), ('Plate Vocal', 2),
    ('Plate Vocal F', 2), ('Room KickBox', 5), ('Room Large', 5), ('Room Live Drums', 5),
    ('Room PianoBar', 5), ('Room Small', 5), ('Room Speech', 2), ('Slap Reverse', 2), ('Slap Verb', 2),
    ('SymphonicVox', 12), ('SymphonyStrngs', 12), ('Gate Echo', 14), ('Gate RevPan', 14),
    ('Gate Short', 14), ('Gated Big Pan', 14), ('Gated Drum Big', 14), ('Gated Drums Sml', 14),
    ('Gated Kick', 14), ('Gated Rev', 14), ('Gated Snare', 14), ('Gated Vocal', 14), ('Phaser Classic', 16),
    ('Phaser Manual', 16), ('Phaser Spatial', 16),
]
FX_TYPES = {0: 'None', 2: 'Reverb: Classic', 3: 'Reverb: Hall', 4: 'Reverb: EMT', 5: 'Reverb: Room', 7: 'Flanger',
            8: 'Chorus', 9: 'ADT Doubler', 10: 'Delay', 12: 'Symphonic Chorus', 14: 'Gated Verb', 16: 'Phaser'}
FX_UNITS = 4
FX_AT, FX_REC = 11574, 74       # state dump: preset name (20 bytes) of FX unit 1, distance to the next unit's
FX_PARAMS = 20                  # the effect's parameters (LE16 each) follow the name

# 2-tap delay: parameter numbers. With link on, Qu-Pad hides the right time and shows only the left.
FX_DELAY = 10
TAP = {'l': 5, 'r': 7}
TAP_LINK, LINK_ON, LINK_OFF = 6, 0x8010, 0x8000
TAP_MIN, TAP_MAX = 5, 1360      # ms, from A&H's MIDI document; 234-1166 ms was checked against Qu-Pad


def time_word(ms):
    """Milliseconds -> the mixer's 16-bit log time value (same scale as the ducker's times)."""
    return round(17876.6 + 5957.07 * math.log10(ms))


def word_time(word):
    return 10 ** ((word - 17876.6) / 5957.07)


def word_hz(word):
    """The mixer's 16-bit log frequency value -> Hz (4608 steps per octave)."""
    return 20 * 10 ** ((word - 10699) / 15307.7)


# The settings of each effect type, as Qu-Pad shows them. Which slot holds which setting, and the lowest and
# highest raw values, come from tables in the mixer's firmware; labels, scales and what each button does were
# checked against Qu-Pad by writing the slots of FX4 (Qu-SB, fw 1.97). As for the ducker, the app uses
# raw - base, so knobs run 0..top; buttons (enum, bool) use the option number, `step` raw steps apart.
def _fx(type, slot, name, scale, lo, hi, **kw):
    if scale == 'hz':
        kw.update(scale='log', min=word_hz(lo), max=word_hz(hi), unit='Hz')
    elif scale == 'time':
        kw.update(scale='log', min=word_time(lo), max=word_time(hi), unit='ms')
    elif scale == 'db':
        kw.update(scale='lin', max=kw['min'] + (hi - lo) / 256, unit='dB', sign=False)
    elif scale == 'num':                            # 16 raw steps per unit
        per = kw.pop('per', 16)
        kw = {'unit': '', 'dec': 0, 'min': (lo - 0x8000) / per if lo >= 0x7000 else lo / per, **kw}
        kw.update(scale='lin', max=kw['min'] + (hi - lo) / per)
    else:
        kw.update(scale=scale, step=16)
    top = (hi - lo) // 16 if 'step' in kw else hi - lo
    return dict(id='fx%d_%d' % (type, slot), sec='fx', type=type, slot=slot, name=name, base=lo, top=top, verified=True, **kw)


def _switch(type, slot, name, *options):
    if not options:
        return _fx(type, slot, name, 'bool', 0x8000, 0x8010)
    return _fx(type, slot, name, 'enum', 0x8000, 0x8000 + 16 * (len(options) - 1), options=list(options))


def _reverb(t):
    """The reverbs differ only in Decay Time's range and in what's on the first Expert page."""
    num = lambda slot, name, lo, hi, group, **kw: _fx(t, slot, name, 'num', lo, hi, group=group, **kw)
    db = lambda slot, name, group: _fx(t, slot, name, 'db', 0x5800, 0x8000, min=-40, group=group)
    refl, echo, tex, spec, lev = 'Reflections', 'Echoes', 'Decay texture', 'Decay spectrum', 'Reflection / decay level'
    if t == 4:
        first = [num(8, 'Decay Delay', 0x8000, 0x8280, 'Decay delay', unit='ms')]
    else:
        first = [num(6, 'Diffusion', 0x8000, 0x8140, refl), num(7, 'Size', 0x8010, 0x80A0, refl),
                 *([num(8, 'Shape', 0x8010, 0x8140, refl)] if t == 2 else []), num(9, 'Ref Detail', 0x8000, 0x8140, refl)]
    return [
        _fx(t, 2, 'Predelay', 'num', 0x8000, 0x8AA0, unit='ms'),
        _fx(t, 3, 'Decay Time', 'time', *((0x8260, 0x9AD6) if t == 4 else (0x745E, 0xA2E9))),
        _fx(t, 4, 'HF Decay', 'hz', 0xA162, 0xDD2E), _fx(t, 5, 'HF Slope', 'num', 0x8010, 0x80A0, dec=1),
        _fx(t, 0, 'LF Cut', 'hz', 0x29AA, 0x7797), _fx(t, 1, 'HF Cut', 'hz', 0xA162, 0xDD2E), *first,
        num(10, 'Echo 1', 0x8140, 0x8AA0, echo, unit='ms'), db(11, 'Echo 1 Level', echo),
        num(12, 'Echo 2', 0x8140, 0x8AA0, echo, unit='ms'), db(13, 'Echo 2 Level', echo),
        num(14, 'Body Diffusion', 0x8000, 0x8140, tex), num(15, 'Tail Diffusion', 0x8000, 0x8140, tex),
        num(16, 'Mod Depth', 0x8010, 0x8140, tex), num(17, 'Mod Speed', 0x8010, 0x8140, tex),
        num(18, 'LF Decay', 0x7F60, 0x8050, spec, dec=1), _fx(t, 19, 'LF XOver', 'hz', 0x29CB, 0x8F63, group=spec),
        num(20, 'Colour', 0x7F60, 0x8050, spec, dec=1), _fx(t, 21, 'Colour Freq', 'hz', 0x7D62, 0xD5B5, group=spec),
        db(22, 'Ref Level', lev), db(23, 'Decay Level', lev),
    ]


FX_CONTROLS = [p for t in (2, 3, 4, 5) for p in _reverb(t)] + [
    _switch(7, 0, 'LFO', 'Sine', 'Rect', 'Inv rect', 'Triangle', 'Manual'), _switch(7, 1, 'Stereo Split'),
    _fx(7, 2, 'Speed', 'num', 0x8010, 0x8140), _fx(7, 12, 'Manual', 'num', 0, 256, per=64, dec=1),
    _fx(7, 3, 'Depth', 'num', 0x8010, 0x8140), _switch(7, 4, 'Stereo Spread'),
    _fx(7, 5, 'Regenerate', 'num', 0x8010, 0x8140),
    _fx(7, 11, 'Emulation', 'enum', 0x8010, 0x8030, options=['Ambient', 'Vintage', 'Wild']),
    _switch(8, 0, 'LFO', 'Sine', 'Rect'), _switch(8, 1, 'LFO Stereo', 'Mono', 'Split'),
    _fx(8, 2, 'Rate', 'num', 0x8010, 0x8140), _fx(8, 3, 'Depth', 'num', 0x8010, 0x8140),
    _switch(8, 4, 'Width', 'Mono', 'Wide'), _switch(8, 5, 'Voices', 'Mono', 'Multi'),
    _fx(8, 8, 'Pan Speed', 'num', 0x8010, 0x8140), _fx(8, 9, 'Pan Depth', 'db', 0x8000, 0x9400, min=-40),
    _switch(9, 6, 'Tracks', 'Double', 'Quad'), _fx(9, 5, 'Separation', 'num', 0x8010, 0x8140),
    _fx(9, 3, 'Thickness', 'num', 0x8010, 0x8140), _switch(9, 4, 'Wide'),
    _fx(9, 7, 'Speed', 'num', 0x8010, 0x8140), _fx(9, 8, 'Depth', 'db', 0x8000, 0x9400, min=-40),
    _fx(10, 5, 'Left', 'time', 0x5616, 0x8EBF), _fx(10, 7, 'Right', 'time', 0x5616, 0x8EBF), _switch(10, 6, 'Link'),
    _fx(10, 8, 'Feedback', 'num', 0x8010, 0x8140), _fx(10, 9, 'Width', 'num', 0x8010, 0x8140), _switch(10, 4, 'Scatter'),
    _fx(10, 0, 'HPF In', 'hz', 0x29CB, 0xC562), _fx(10, 1, 'LPF In', 'hz', 0x7797, 0xDD2E),
    _fx(10, 2, 'FB Freq', 'hz', 0x8F63, 0xDD2E), _fx(10, 3, 'FB Slope', 'num', 0x8010, 0x80A0),
    _fx(12, 2, 'Frequency', 'num', 0x8010, 0x8140), _fx(12, 3, 'Depth', 'num', 0x8010, 0x8140),
    _fx(14, 1, 'Pattern', 'enum', 0x8000, 0x8020, options=['Classic', 'Panner', 'Powerbox']),
    _fx(14, 5, 'Width', 'enum', 0x8000, 0x8020, options=['Mono', 'Stereo', 'Wide']),
    _fx(14, 0, 'Predelay', 'num', 0x8000, 0x8AA0, unit='ms'), _fx(14, 2, 'Attack', 'num', 0x8000, 0x9F40, unit='ms'),
    _fx(14, 3, 'Hold', 'num', 0x8000, 0x9F40, unit='ms'), _fx(14, 4, 'Release', 'num', 0x8000, 0x9F40, unit='ms'),
    _fx(14, 6, 'Diffusion', 'num', 0x8000, 0x80A0),
    _fx(14, 7, 'Lo Cut', 'hz', 0x29AA, 0xBDE9), _fx(14, 8, 'Hi Cut', 'hz', 0x7797, 0xDD2E),
    _fx(16, 13, 'Phasing Stages', 'enum', 0x8010, 0x8060, options=['2', '4', '6', '8', '10', '12']),
    _fx(16, 12, 'Resonant Stages', 'enum', 0x8010, 0x8060, options=['2', '4', '6', '8', '10', '12']),
    _switch(16, 0, 'LFO', 'Sine', 'Rect', 'Inv rect', 'Triangle'), _switch(16, 1, 'Stereo', 'Mono', 'Split'),
    _fx(16, 2, 'Rate', 'num', 0x8010, 0x8140), _fx(16, 14, 'Depth', 'num', 0x8000, 0xA000),
    _fx(16, 15, 'Offset', 'num', 0x8030, 0x9680), _fx(16, 7, 'Mix Resonance', 'num', 0x8010, 0x8140),
]
FX_BY_ID = {p['id']: p for p in FX_CONTROLS}


def fx_value(p, word):
    """Raw word -> the app's value. Buttons can hold in-between or larger numbers (Width is 0-20): nearest option."""
    if p['scale'] == 'bool':
        return int(word > p['base'])
    v = word - p['base']
    return max(0, min(p['top'], round(v / 16) if 'step' in p else v))


def fx_word(p, v):
    return p['base'] + v * p.get('step', 1)


def msg(ty, payload=b''):
    return bytes([0x7F, ty]) + struct.pack('<H', len(payload)) + payload


def link_cmd(first, on):
    """first: zero-based index of the pair's left input (even)."""
    return msg(0x09, bytes([first, first + 1, 1 if on else 0, 0, 0, 0]) + b'\xff' * 4)


def pairs_from_state(d):
    """Zero-based left inputs of the linked pairs in a 7F 06 state dump."""
    flags = [d[REC + i * REC] == 1 for i in range(INPUTS) if REC + i * REC < len(d)]
    return {i for i in range(0, len(flags) - 1, 2) if flags[i] and flags[i + 1]}


def duck_cmd(d, inp, v):
    group, param = d['cmd']
    return struct.pack('<BBBBBBBH', 0xF7, group, group, param, 0, inp, 0, d['base'] + v)


def ducker_from_state(state):
    """{input: {setting id: 0..top}} from a 7F 06 state dump. Empty if any value is out of range: then
    this mixer's records aren't laid out as expected, and nothing should be shown or written."""
    if len(state) < REC * (INPUTS + 1):
        return {}
    out = {}
    for i in range(INPUTS):
        out[i] = vals = {}
        for d in DUCK_PARAMS:
            at = REC + i * REC + d['off']
            raw = struct.unpack_from('<H', state, at)[0] if d['scale'] in ('lin', 'log') else state[at]
            vals[d['id']] = v = raw - d['base']
            if not 0 <= v <= d['top']:
                return {}
    return out


def fx_from_state(state):
    """[{name, type, v: {setting id: 0..top}}] for each FX unit (delays also have l, r in ms and link) from a 7F 06 state dump; empty if it doesn't look like FX data."""
    out = []
    for n in range(FX_UNITS):
        at = FX_AT + n * FX_REC
        name = bytes(state[at:at + 20]).split(b'\0')[0]
        if len(state) < at + FX_REC - 2 or not name or not all(32 <= c < 127 for c in name):
            return []
        words = struct.unpack_from('<24H', state, at + FX_PARAMS)
        fx = {'name': name.decode('ascii'), 'type': state[at - 1]}
        fx['v'] = {p['id']: fx_value(p, words[p['slot']]) for p in FX_CONTROLS if p['type'] == fx['type']}
        if fx['type'] == FX_DELAY:
            fx.update({side: round(word_time(words[i])) for side, i in TAP.items()}, link=words[TAP_LINK] != LINK_OFF)
        out.append(fx)
    return out


DRIVE_RATE = 48000      # the Qu-Drive counters are in samples
# where the counters are in the 7F 27 payload; `num` is the selected (or just armed) track's index
DRIVE_FIELDS = {'mt_len': (0, 'I'), 'mt_pos': (4, 'I'), 'mt_max': (16, 'I'), 'mt_rec': (20, 'I'), 'mt_err': (28, 'I'),
                'mt_num': (32, 'H'), 'st_len': (34, 'I'), 'st_pos': (38, 'I'), 'st_num': (50, 'H'), 'st_on': (52, 'B'),
                'st_max': (53, 'I'), 'st_rec': (57, 'I'), 'st_rate': (61, 'I')}
# Counters that show something is running, and how long each may stand still before we take it as stopped:
# with a slow drive the recorded time stalls (1.3 s seen for stereo, 5.8 s for multitrack).
DRIVE_HOLD = {'st_rec': 3, 'mt_rec': 9, 'st_pos': 0.6, 'mt_pos': 0.6}
REC_CMD = {'st': 0x1B, 'mt': 0x13}
PLAY_CMD, SELECT_CMD, SEEK_CMD = {'st': 0x19, 'mt': 0x13}, {'st': 0x15, 'mt': 0x11}, {'st': 0x1A, 'mt': 0x14}
LOAD_CMD = 0x17         # 1: load the stereo player (needed once after a drive is plugged in)
PLAY_TOGGLE, PLAY_STOP = 3, 2
LIST_ID, LIST_REPLY = {'st': 0x1B, 'mt': 0x19}, {0x22: 'st', 0x20: 'mt'}     # track names
LIST_MAX = 100          # names per request, as Qu-Pad asks
TRACKS_AT, TRACKS = 21657, 18       # state dump: source of each multitrack track (ids: qu_protocol.TRACK_SOURCES)
DIRECT_AT = 21721                   # ... and whether channels record Insert Sends (0) or Direct Outs (1)
REC_ARM, REC_START, REC_STOP = 4, 3, 2


def drive_cmd(cmd, value):
    return struct.pack('<BBBBBI', 0xF7, 0x46, 0x46, cmd, 0, value)


def rec_cmd(kind, value):
    return drive_cmd(REC_CMD[kind], value)


class _Udp(asyncio.DatagramProtocol):
    def __init__(self, on_data): self.on_data = on_data
    def datagram_received(self, data, addr): self.on_data(data, addr)


class DeskLink:
    """Keeps a Qu-Pad-style connection open to read and set desk links, the ducker and FX presets.

    on_change() is called whenever `pairs` or `connected` changes, on_duck() whenever `duck` does,
    on_fx() whenever `fx` does, on_drive() whenever `drive` does, on_scenes() whenever `scenes` does.
    """

    def __init__(self, on_change=lambda: None, on_duck=lambda: None, on_fx=lambda: None, on_drive=lambda: None, on_names=lambda: None,
                 on_scenes=lambda: None):
        self.on_change = on_change
        self.on_duck = on_duck
        self.on_fx = on_fx
        self.on_names = on_names
        self.on_scenes = on_scenes
        self.scenes = {'list': None, 'busy': False, 'error': ''}    # list: {scene from 1: name}, stored ones only
        self._scene_recs = {}           # scene from 0 -> its 40-byte record
        self._scene_reads = 0           # whole lists received
        self._scene_task = None
        self.on_drive = on_drive
        self.drive = {'on': False}      # Qu-Drive: see _show_drive
        self._drive_want = False        # someone has opened the Qu-Drive panel
        self._drive_asked = self._drive_ok = False     # identify sent / answered on this connection
        self._drive_error = ''
        self._drive_raw = {}
        self._drive_moved = {}          # counter -> when it last went up
        self._drive_seen = 0
        self._tracks = []               # source ids of the multitrack tracks
        self._direct = False
        self.names = {'st': {}, 'mt': {}}       # track index -> file name on the USB drive
        self._names_new = {'st': {}, 'mt': {}}  # a list still coming in
        self._names_due = 0             # when to ask for them (again)
        self._tracks_set = -9           # when we last changed one of these
        self._play_kind = ''            # player that _play_task is about
        self._rec_kind = ''             # recorder that _rec_phase is about
        self._rec_phase = ''            # 'starting' or 'stopping' while we wait for the mixer
        self._rec_task = None
        self._play_task = None
        self.host = ''
        self.port = PORT        # the demo's simulated mixer listens elsewhere
        self.connected = False
        self.pairs = set()
        self.duck = {}          # input (zero-based) -> {setting id: value}; empty = not available
        self.fx = []            # per FX unit, see fx_from_state; empty = not available
        self._duck_set = -9     # when we last changed a ducker setting
        self._fx_set = -9       # ... or an FX setting
        self._refresh = lambda delay: None
        self._task = None
        self._writer = None

    def connect(self, host):
        self.disconnect()
        self.host = host
        if host:
            self._task = asyncio.ensure_future(self._run())

    def disconnect(self):
        if self._task: self._task.cancel(); self._task = None
        if self._writer: self._writer.close(); self._writer = None
        self._set(False, set())

    def set_link(self, first, on):
        """Link/unlink the pair whose left input is `first` (zero-based, even). False if not connected."""
        if not (self.connected and self._writer) or first % 2 or not 0 <= first < INPUTS:
            return False
        self._writer.write(link_cmd(first, on))
        return True

    def set_duck(self, inp, id, v):
        """Change one ducker setting (0..top) of a zero-based input. False if it can't be done."""
        d = DUCK_BY_ID.get(id)
        if not (self.connected and self._writer) or inp not in self.duck or not d or not 0 <= v <= d['top']:
            return False
        if d['scale'] == 'list' and v not in DUCK_SOURCES:
            return False
        self._writer.write(duck_cmd(d, inp, v))
        self._duck_set = time.monotonic()
        self.duck[inp][id] = v
        self.on_duck()
        self._refresh(0.6)      # switching to Gang makes the mixer reset the other settings
        return True

    def recall_fx(self, unit, preset):
        """Recall a factory preset into an FX unit (0-3), replacing its settings. False if it can't be done."""
        if not (self.connected and self._writer) or not 0 <= unit < len(self.fx) or not 0 <= preset < len(FX_PRESETS):
            return False
        self._writer.write(struct.pack('<BBBBBBBH', 0xF7, 0x11, 0x11, 0x09, 0, unit, 0, preset))
        self._refresh(0.4)
        return True

    def set_fx(self, unit, id, v):
        """Change one setting (0..top) of the effect in an FX unit. False if that effect isn't loaded there."""
        p = FX_BY_ID.get(id)
        if not (self.connected and self._writer) or not p or not 0 <= unit < len(self.fx) \
                or self.fx[unit]['type'] != p['type'] or not 0 <= v <= p['top']:
            return False
        word, fx = fx_word(p, v), self.fx[unit]
        self._writer.write(struct.pack('<BBBBBBBH', 0xF7, 0x1A, 0x1A, 0x06, 0, unit, p['slot'], word))
        self._fx_set = time.monotonic()
        fx['v'][id] = v
        if p['type'] == FX_DELAY:
            for side, slot in TAP.items():
                if slot == p['slot']: fx[side] = round(word_time(word))
            if p['slot'] == TAP_LINK: fx['link'] = bool(v)
        self.on_fx()
        self._refresh(0.6)
        return True

    def set_tap(self, unit, side, ms):
        """Set the left ('l') or right ('r') time of a delay. False if that FX unit isn't a delay."""
        if side not in TAP or not math.isfinite(ms):
            return False
        p = FX_BY_ID['fx%d_%d' % (FX_DELAY, TAP[side])]
        return self.set_fx(unit, p['id'], fx_value(p, time_word(max(TAP_MIN, min(TAP_MAX, ms)))))

    def set_tap_link(self, unit, on):
        return self.set_fx(unit, 'fx%d_%d' % (FX_DELAY, TAP_LINK), int(bool(on)))

    # ---- Qu-Drive ----
    def watch_drive(self):
        """Start following the USB recorder (the mixer only tells identified clients about it)."""
        self._drive_want = True
        self._drive_error = ''
        if self.connected and self._writer and not self._drive_asked: self._identify()
        self._show_drive()

    def _identify(self):
        self._drive_asked = True
        self._writer.write(msg(0x04, b'\x00\x01'))

    def _moving(self, field):
        return time.monotonic() - self._drive_moved.get(field, -99) < DRIVE_HOLD[field]

    def _on_udp(self, data):
        if data[:2] != b'\x7f\x27' or len(data) < 4 + 65: return
        raw = {k: struct.unpack_from('<' + f, data, 4 + at)[0] for k, (at, f) in DRIVE_FIELDS.items()}
        now, was = time.monotonic(), self._drive_raw
        for k in DRIVE_HOLD:
            if was and raw[k] > was[k]: self._drive_moved[k] = now
        if was and raw['mt_len'] != was['mt_len']: self._drive_moved.pop('mt_rec', None)     # recording saved
        self._drive_raw, self._drive_seen = raw, now
        self._show_drive()

    def _show_drive(self):
        """Publish the recorder's state. `on` = the mixer is sending counters; then `st` and `mt` are
        {phase, secs, max} for each recorder (idle, starting, recording, stopping), with its player's
        track index, length and position in seconds, and whether it's playing."""
        d = {'on': False}
        if time.monotonic() - self._drive_seen < 3 and self._drive_raw:
            r = self._drive_raw
            wait = self._play_kind if self._play_task and not self._play_task.done() else ''
            d = {'on': True, 'busy': bool(r['st_pos'] or r['mt_pos'] or wait),        # playing, about to, or paused
                 'errors': r['mt_err'], 'tracks': self._tracks, 'direct': self._direct}
            for k in ('st', 'mt'):
                phase = self._rec_phase if self._rec_kind == k else ''
                d[k] = {'phase': phase or ('recording' if self._moving(k + '_rec') else 'idle'),
                        'secs': r[k + '_rec'] // DRIVE_RATE, 'max': r[k + '_max'] // DRIVE_RATE,
                        'num': r[k + '_num'], 'len': r[k + '_len'] / DRIVE_RATE // 0.1 / 10,
                        'pos': r[k + '_pos'] // DRIVE_RATE, 'playing': self._moving(k + '_pos'), 'wait': wait == k}
        d['error'] = self._drive_error
        idle = lambda x: x['on'] and x['st']['phase'] == x['mt']['phase'] == 'idle'
        if idle(d) and not idle(self.drive): self._names_due = time.monotonic() + 1      # connected, or a new recording
        if d != self.drive:
            self.drive = d
            self.on_drive()

    def _ask_names(self):
        """Read the drive's track lists now and then while nothing is recorded or played."""
        d = self.drive
        if not d['on'] or d['busy'] or d['st']['phase'] != 'idle' or d['mt']['phase'] != 'idle': return
        if time.monotonic() < self._names_due: return
        self._names_due = time.monotonic() + 10         # a drive may have been changed
        for kind in LIST_ID: self._ask_list(kind, 0)

    def _ask_list(self, kind, first):
        self._writer.write(msg(0x04, struct.pack('<BBH', LIST_ID[kind], LIST_MAX, first)))

    def _on_list(self, kind, payload):
        """Track names: 01 00 = answer to a request, 00 00 = one new track; then index and 14-byte name each."""
        got = {}
        for at in range(2, len(payload) - 15, 16):
            name = payload[at + 2:at + 16].split(b'\0')[0].decode('latin-1')
            got[payload[at] | payload[at + 1] << 8] = ''.join(c for c in name if c.isprintable())
        if payload[:1] != b'\x01':
            names = {**self.names[kind], **got}
        else:
            if 0 in got: self._names_new[kind] = {}
            self._names_new[kind].update(got)
            if len(got) >= LIST_MAX: return self._ask_list(kind, max(got) + 1)      # there may be more
            names, self._names_new[kind] = self._names_new[kind], {}
        if names != self.names[kind]:
            self.names = {**self.names, kind: names}
            self.on_names()

    def ask_scenes(self):
        if self.connected and self._writer: self._writer.write(msg(0x04, b'\x0f\x00'))

    def _on_scenes(self, payload):
        for at in range(2, len(payload) - SCENE_REC + 1, SCENE_REC):
            rec = payload[at:at + SCENE_REC]
            n = rec[0] | rec[1] << 8
            if n >= SCENES: continue
            self._scene_recs[n] = rec
        if payload[:1] == b'\x01': self._scene_reads += 1
        self._show_scenes()

    def _show_scenes(self, **kw):
        name = lambda rec: ''.join(c for c in rec[8:].split(b'\0')[0].decode('latin-1') if c.isprintable())
        stored = {n + 1: name(r) for n, r in sorted(self._scene_recs.items()) if r[2]} if self._scene_recs else None
        new = {**self.scenes, 'list': stored, **kw}
        if new != self.scenes:
            self.scenes = new
            self.on_scenes()

    def scene(self, what, n, name='', over=False):
        """'store' the current mix in scene n (1-100), 'rename' it or 'clear' it. Storing over a scene
        that's in use needs over=True. False if it can't be done now; problems end up in scenes['error']."""
        if what not in ('store', 'rename', 'clear') or not 1 <= n <= SCENES: return False
        if not (self.connected and self._writer and self._scene_recs) or self.scenes['busy']: return False
        name = ''.join(c for c in str(name) if ' ' <= c <= '~').strip()[:SCENE_NAME].strip()
        self._show_scenes(busy=True, error='')
        self._scene_task = asyncio.ensure_future(self._scene_do(what, n - 1, name, over))
        return True

    async def _scene_do(self, what, n, name, over):
        async def read():
            seen = self._scene_reads
            self.ask_scenes()
            return await self._until(lambda: self._scene_reads > seen, 3)

        async def change(data, done):
            # the mixer answers Qu-Pad but not us, so read the list to check
            self._writer.write(data)
            for _ in range(5):
                await asyncio.sleep(0.15)
                if await read() and done(self._scene_recs[n]): return True
            return False

        async def go():
            # someone else may have changed the scenes: look again first
            if not await read(): return "The mixer didn't answer. Nothing was changed."
            rec = self._scene_recs[n]
            if what == 'store' and rec[2] and not over: return f'Scene {n + 1} is already in use. Nothing was stored.'
            if what != 'store' and not rec[2]: return f'Scene {n + 1} is empty.'
            command = lambda cmd: struct.pack('<BBBBBBBH', 0xF7, 0x0F, 0x0F, cmd, 0, 0, 0, n)
            if what != 'clear':
                new = name or ('' if rec[2] else f'Scene {n + 1}')
                text = new.encode().ljust(SCENE_REC - 8, b'\0')
                if new and text != rec[8:] and not await change(msg(0x17, rec[:8] + text), lambda r: r[8:] == text):
                    return "The mixer didn't accept the name." + (' Nothing was stored.' if what == 'store' else '')
            # storing over a scene leaves nothing to see in the list
            if what == 'store' and not await change(command(SCENE_STORE), lambda r: r[2]):
                return "The mixer didn't confirm storing the scene."
            if what == 'clear' and not await change(command(SCENE_CLEAR), lambda r: not r[2]):
                return "The mixer didn't confirm clearing the scene."
            return ''

        self._show_scenes(error=await go(), busy=False)

    def _reset_scenes(self):
        if self._scene_task: self._scene_task.cancel(); self._scene_task = None
        self._scene_recs = {}
        self._show_scenes(busy=False, error='')

    def record(self, kind, on):
        """Start or stop a stereo ('st') or multitrack ('mt') recording on the USB drive.
        False if it can't be done now."""
        d = self.drive
        if kind not in REC_CMD or not (self.connected and self._writer and d['on']): return False
        if on:
            if d['busy'] or d['st']['phase'] != 'idle' or d['mt']['phase'] != 'idle': return False
        elif d[kind]['phase'] not in ('starting', 'recording'):
            return False
        if self._rec_task: self._rec_task.cancel()
        self._drive_error = ''
        self._rec_kind, self._rec_phase = kind, 'starting' if on else 'stopping'
        self._rec_task = asyncio.ensure_future(self._start_rec(kind) if on else self._stop_rec(kind))
        self._show_drive()
        return True

    def _set_sources(self, sub, a, b=0):
        """Not while recording: that would change what is being recorded."""
        if not (self.connected and self._writer) or self.drive['mt']['phase'] != 'idle': return False
        self._writer.write(bytes([0xF7, 0x15, 0x15, sub, 0, a, b, 0, 0]))
        self._tracks_set = time.monotonic()
        self._refresh(0.6)
        return True

    def set_track_source(self, track, source):
        """Choose what multitrack track 0-17 records (a source id: qu_protocol.TRACK_SOURCES, 0 = none). The same
        setting feeds that USB output to a computer."""
        if not 0 <= track < len(self._tracks) or not 0 <= source <= 76 or not self._set_sources(0x23, track, source):
            return False
        self._tracks = [*self._tracks[:track], source, *self._tracks[track + 1:]]
        self._show_drive()
        return True

    def set_direct_outs(self, on):
        """Where channel, ST and group sources are taken: Direct Outs, or (off) Insert Sends."""
        if not self._set_sources(0x27, int(bool(on))): return False
        self._direct = bool(on)
        self._show_drive()
        return True

    def play(self, kind, what, v=0):
        """Playback of the USB drive's tracks: what = 'toggle' (play/pause), 'stop', 'seek' (to v seconds) or
        'select' (track index v). False if it can't be done now."""
        d = self.drive
        if kind not in PLAY_CMD or not (self.connected and self._writer and d['on']): return False
        if d['st']['phase'] != 'idle' or d['mt']['phase'] != 'idle': return False      # never touch a recording
        p, other = d[kind], d['mt' if kind == 'st' else 'st']
        self._drive_error = ''
        if what == 'stop':
            if self._play_task: self._play_task.cancel(); self._play_task = None
            self._writer.write(drive_cmd(PLAY_CMD[kind], PLAY_STOP))
        elif what == 'seek':
            if not 0 <= v < p['len']: return False
            self._writer.write(drive_cmd(SEEK_CMD[kind], int(v * DRIVE_RATE)))
        elif what in ('toggle', 'select'):
            if what == 'toggle' and other['playing']: return False
            if self._play_task and not self._play_task.done(): return False
            self._play_kind = kind
            self._play_task = asyncio.ensure_future(self._play(kind, what, int(v)))
            self._play_task.add_done_callback(lambda _: self._show_drive())
        else:
            return False
        self._show_drive()
        return True

    async def _play(self, kind, what, v):
        raw = lambda k: self._drive_raw.get(k, 0)
        if kind == 'st' and not raw('st_on'):
            self._writer.write(drive_cmd(LOAD_CMD, 1))
            await self._until(lambda: raw('st_on') and raw('st_len'), 4)
        if what == 'select':
            was = raw(kind + '_num')
            if not 0 <= v <= 0xFFFF: return
            self._writer.write(drive_cmd(SELECT_CMD[kind], v))
            # the mixer ignores a request for a track that isn't there
            if not (await self._until(lambda: raw(kind + '_num') == v, 1.5)
                    and await self._until(lambda: raw(kind + '_len'), 2)):
                self._writer.write(drive_cmd(SELECT_CMD[kind], was))
                self._drive_error = "There's no playable track there."
        elif raw(kind + '_len'):
            # wait for it to happen (a slow drive took over 1 s to start), so nothing else is sent meanwhile
            was, pos = self._moving(kind + '_pos'), raw(kind + '_pos')
            self._writer.write(drive_cmd(PLAY_CMD[kind], PLAY_TOGGLE))
            await self._until(lambda: not self._moving(kind + '_pos') if was else raw(kind + '_pos') > pos, 6)
        else:
            self._drive_error = 'No track to play.'

    async def _until(self, test, seconds):
        end = time.monotonic() + seconds
        while not test():
            if time.monotonic() > end: return False
            await asyncio.sleep(0.02)
        return True

    async def _arm(self, kind):
        """Arm a recorder. The mixer doesn't tell us directly when that's done."""
        raw = lambda k: self._drive_raw.get(k, 0)
        number = raw('mt_num')
        self._writer.write(rec_cmd(kind, REC_ARM))
        if kind == 'st':
            await asyncio.sleep(2.2)        # a freshly inserted drive took 2.1 s, later ones 0.1 s
            await self._until(lambda: raw('st_rate'), 6)
            return True
        # Multitrack's start command is also Play/Pause, so be sure before sending it: arming adds a track
        # (the newest track's number goes up), except for the first one on a drive, when nothing can play.
        if await self._until(lambda: raw('mt_num') > number, 8):
            await asyncio.sleep(0.3)
            return True
        return raw('mt_len') == 0

    async def _start_rec(self, kind):
        problem = "Recording didn't start. Is a USB drive plugged into the mixer?"
        if await self._arm(kind):
            count, pos = self._drive_raw.get(kind + '_rec', 0), self._drive_raw.get('mt_pos', 0)
            going = lambda: self._drive_raw.get(kind + '_rec', 0) > count
            played = lambda: kind == 'mt' and self._drive_raw.get('mt_pos', 0) > pos
            self._writer.write(rec_cmd(kind, REC_START))
            await self._until(lambda: going() or played(), 8)
            if going() and not played(): problem = ''
        if problem:
            self._writer.write(rec_cmd(kind, REC_STOP))       # don't leave it armed, playing or starting late
            self._drive_error = problem
        self._rec_phase = ''
        self._show_drive()

    async def _stop_rec(self, kind):
        # sent once: saving a multitrack recording took 8 s on a slow drive
        self._writer.write(rec_cmd(kind, REC_STOP))
        await asyncio.sleep(1)
        if not await self._until(lambda: not self._moving(kind + '_rec'), 30):
            self._drive_error = 'The mixer is still recording. Try Stop again.'
        self._rec_phase = ''
        self._show_drive()

    def _reset_drive(self):
        if self._rec_task: self._rec_task.cancel(); self._rec_task = None
        if self._play_task: self._play_task.cancel(); self._play_task = None
        self._rec_phase = ''
        self._drive_raw, self._drive_moved, self._drive_seen = {}, {}, 0
        self.names, self._names_new = {'st': {}, 'mt': {}}, {'st': {}, 'mt': {}}
        self._drive_asked = self._drive_ok = False
        self._show_drive()

    def _set_fx(self, fx):
        if fx != self.fx:
            self.fx = fx
            self.on_fx()

    def _set_duck(self, duck):
        if duck != self.duck:
            self.duck = duck
            self.on_duck()

    def _set(self, connected, pairs):
        if connected != self.connected or pairs != self.pairs:
            self.connected, self.pairs = connected, pairs
            self.on_change()
        if not connected:
            self._set_duck({})
            self._set_fx([])
            self._reset_drive()
            self._reset_scenes()

    async def _run(self):
        while True:
            udp = None
            try:
                udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                udp.bind(('', 0))
                udp.setblocking(False)
                reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), 5)
                self._writer = writer
                writer.write(msg(0x00, struct.pack('<H', udp.getsockname()[1])))
                await self._session(reader, writer, udp)
            except asyncio.CancelledError:
                if udp: udp.close()
                raise
            except Exception:
                pass
            if udp: udp.close()
            self._writer = None
            if self._drive_asked and not self._drive_ok:
                # closed instead of answering: no room for another identified client. Don't ask again
                # on our own, or the links and ducker would never stay connected.
                self._drive_want = False
                self._drive_error = 'The mixer refused. Too many Qu-Pads may be connected.'
            self._set(False, set())
            await asyncio.sleep(3)

    async def _session(self, reader, writer, udp):
        mixer_udp = None
        refresh = None
        loop = asyncio.get_running_loop()
        peer = writer.get_extra_info('peername')[0]
        udp, _ = await loop.create_datagram_endpoint(
            lambda: _Udp(lambda data, addr: self._on_udp(data) if addr[0] == peer else None), sock=udp)

        async def heartbeat():
            tick = 0
            while True:
                tick += 1
                if tick % STATE_EVERY == 0: request_state()     # also proves the link is alive
                if tick % SCENES_EVERY == 2: self.ask_scenes()
                if mixer_udp:
                    udp.sendto(b'\x7f\x25\x00\x00', (peer, mixer_udp))
                if self._drive_ok:
                    self._show_drive()                          # notices when the counters stop
                    self._ask_names()
                await asyncio.sleep(1)

        def request_state():
            nonlocal refresh
            if refresh: refresh.cancel()
            refresh = None
            if not writer.is_closing(): writer.write(msg(0x04, b'\x02\x00'))

        def refresh_in(delay):
            nonlocal refresh
            if refresh: refresh.cancel()
            refresh = loop.call_later(delay, request_state)

        self._refresh = refresh_in
        hb = asyncio.ensure_future(heartbeat())
        try:
            while True:
                first = await asyncio.wait_for(reader.readexactly(1), 45)
                if first[0] == 0xF7:
                    await reader.readexactly(8)
                    ty, payload = 0xF7, b''
                elif first[0] == 0x7F:
                    ty, n = struct.unpack('<BH', await reader.readexactly(3))
                    payload = await reader.readexactly(n)
                else:
                    raise ConnectionError('unexpected data from mixer')
                if ty == 0x00 and len(payload) == 2:
                    mixer_udp = struct.unpack('<H', payload)[0]
                    request_state()
                elif ty == 0x01:
                    self._drive_ok = True
                elif ty == 0x06:
                    self._set(True, pairs_from_state(payload))
                    if time.monotonic() - self._tracks_set > 0.5:
                        self._tracks = list(payload[TRACKS_AT:TRACKS_AT + TRACKS])
                        self._direct = payload[DIRECT_AT:DIRECT_AT + 1] == b'\x01'
                    if self._drive_want and not self._drive_asked: self._identify()
                    if time.monotonic() - self._fx_set > 0.5:
                        self._set_fx(fx_from_state(payload))
                    if time.monotonic() - self._duck_set > 0.5:     # else it may predate our own change
                        self._set_duck(ducker_from_state(payload))
                elif ty == 0x16:
                    self._on_scenes(payload)
                elif ty in LIST_REPLY and len(payload) >= 2:
                    self._on_list(LIST_REPLY[ty], payload)
                elif ty == 0x09 and len(payload) >= 3:
                    first_in = payload[1] & ~1
                    self._set(True, (self.pairs | {first_in}) if payload[2] else (self.pairs - {first_in}))
                if ty in (0x09, 0xF7) and refresh is None:
                    # a link changed somewhere (app, desk, Qu-Pad): re-read the state to be sure
                    refresh_in(0.5)
        finally:
            self._refresh = lambda delay: None
            hb.cancel()
            if refresh: refresh.cancel()
            udp.close()
            writer.close()


def main():
    import argparse
    ap = argparse.ArgumentParser(description='Read or set Qu desk channel links')
    ap.add_argument('--ip', default='192.168.1.70', help='mixer IP (default: Qu factory default)')
    ap.add_argument('--set', nargs=2, metavar=('FIRST_INPUT', 'on|off'))
    a = ap.parse_args()

    async def run():
        changed = asyncio.Event()
        dl = DeskLink(changed.set)
        dl.connect(a.ip)
        await asyncio.wait_for(changed.wait(), 5)
        if a.set:
            first = int(a.set[0]) - 1
            if first % 2: raise SystemExit('pairs start on odd inputs (1, 3, 5, ...)')
            changed.clear()
            dl.set_link(first, a.set[1] == 'on')
            await asyncio.wait_for(changed.wait(), 5)
            await asyncio.sleep(1)       # let the confirming state re-read arrive
        print('linked pairs:', ', '.join('%d+%d' % (i + 1, i + 2) for i in sorted(dl.pairs)) or 'none')
        dl.disconnect()

    asyncio.run(run())


if __name__ == '__main__':
    main()
