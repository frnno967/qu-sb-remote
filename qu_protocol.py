"""Allen & Heath Qu-series MIDI-over-TCP protocol (Qu firmware V1.9+), asyncio, stdlib only.

Works with Qu-SB, Qu-Pac, Qu-16/24/32. Port 51325, one TCP client at a time.
"""
import asyncio

SYSEX_PREFIX = [0xF0, 0x00, 0x00, 0x1A, 0x50, 0x11, 0x01, 0x00]
MODELS = {1: 'Qu-16', 2: 'Qu-24', 3: 'Qu-32', 4: 'Qu-Pac', 5: 'Qu-SB'}

CHANNELS = []
def _add(ch, label, kind): CHANNELS.append({'ch': ch, 'label': label, 'kind': kind})
for i in range(32): _add(0x20 + i, f'Ip {i + 1}', 'input')
for i in range(3): _add(0x40 + i, f'ST {i + 1}', 'stereo')
for i in range(4): _add(0x08 + i, f'FX Ret {i + 1}', 'fxret')
_add(0x67, 'Main LR', 'main')
for i in range(4): _add(0x60 + i, f'Mix {i + 1}', 'mix')
_add(0x64, 'Mix 5-6', 'mix'); _add(0x65, 'Mix 7-8', 'mix'); _add(0x66, 'Mix 9-10', 'mix')
for i in range(4): _add(0x68 + i, f'Grp {i * 2 + 1}-{i * 2 + 2}', 'group')
_add(0x6C, 'Mtx 1-2', 'matrix'); _add(0x6D, 'Mtx 3-4', 'matrix')
for i in range(4): _add(0x00 + i, f'FX Send {i + 1}', 'fxsend')
for i in range(4): _add(0x10 + i, f'DCA {i + 1}', 'dca')
for i in range(4): _add(0x50 + i, f'Mute Grp {i + 1}', 'mutegroup')

# Destination buses for "sends on faders": vx = send index (NRPN ID 0x20), panVx = pan index (ID 0x16).
BUSES = [
    {'id': 'LR', 'label': 'Main LR', 'master': 0x67, 'vx': None, 'panVx': 0x07},
    {'id': 'M1', 'label': 'Mix 1', 'master': 0x60, 'vx': 0x00},
    {'id': 'M2', 'label': 'Mix 2', 'master': 0x61, 'vx': 0x01},
    {'id': 'M3', 'label': 'Mix 3', 'master': 0x62, 'vx': 0x02},
    {'id': 'M4', 'label': 'Mix 4', 'master': 0x63, 'vx': 0x03},
    {'id': 'M56', 'label': 'Mix 5-6', 'master': 0x64, 'vx': 0x04, 'panVx': 0x04},
    {'id': 'M78', 'label': 'Mix 7-8', 'master': 0x65, 'vx': 0x05, 'panVx': 0x05},
    {'id': 'M910', 'label': 'Mix 9-10', 'master': 0x66, 'vx': 0x06, 'panVx': 0x06},
    {'id': 'G12', 'label': 'Grp 1-2', 'master': 0x68, 'vx': 0x08, 'panVx': 0x08},
    {'id': 'G34', 'label': 'Grp 3-4', 'master': 0x69, 'vx': 0x09, 'panVx': 0x09},
    {'id': 'G56', 'label': 'Grp 5-6', 'master': 0x6A, 'vx': 0x0A, 'panVx': 0x0A},
    {'id': 'G78', 'label': 'Grp 7-8', 'master': 0x6B, 'vx': 0x0B, 'panVx': 0x0B},
    {'id': 'FX1', 'label': 'FX 1', 'master': 0x00, 'vx': 0x10},
    {'id': 'FX2', 'label': 'FX 2', 'master': 0x01, 'vx': 0x11},
    {'id': 'FX3', 'label': 'FX 3', 'master': 0x02, 'vx': 0x12},
    {'id': 'FX4', 'label': 'FX 4', 'master': 0x03, 'vx': 0x13},
]


def blank_state():
    # asn = mix/grp/FX send assign on/off (key = send VX); pp = send pre/post (key = send VX, 1 = pre)
    # dca / mg = DCA-group / mute-group membership (key = group index 0-3, value 0/1)
    return {c['ch']: {'fader': 0, 'mute': False, 'name': '', 'pan': {}, 'send': {}, 'p': {}, 'geq': {},
                      'asn': {}, 'pp': {}, 'dca': {}, 'mg': {}} for c in CHANNELS}


# Per-channel parameters kept in state[ch]['p'][id] (NRPN parameter IDs from the Qu MIDI protocol)
CH_PARAMS = {
    0x19: 'local gain',     # VA 00-7F = -5..+60 dB, VX 07
    0x69: 'local 48V',      # 0 off / 1 on, VX 07
    0x57: 'preamp source',  # 0 local / 1 dSNAKE
    0x12: 'USB source',     # 0 preamp / 1 USB
    0x5D: 'dSNAKE patch',   # VA = dSNAKE socket feeding this channel (sent by the mixer only)
    0x52: 'trim',           # USB-source trim, 00-7F = -24..+24 dB, 40 = 0 dB
    0x54: 'stereo trim',    # ST1-3 trim, same range
    0x51: 'PAFL (solo)',    # 0 off / 1 on, VX 07 (the mixer reports changes, e.g. when another solo cancels it)
    0x56: 'output balance', # stereo outputs (0x64-0x6D): 0 left, 25 centre, 4A right
    0x18: 'LR assign',      # 0 off / 1 on, VX 07 — whether the source feeds Main L/R
}
# ---------- channel processing ----------
# Which channel kinds have each processing section, as reported in a real Qu-SB's full sync (fw 1.97).
PROC_SECTIONS = [
    {'id': 'hpf', 'label': 'HPF', 'kinds': ['input', 'stereo', 'fxret']},
    {'id': 'gate', 'label': 'Gate', 'kinds': ['input', 'stereo']},
    {'id': 'peq', 'label': 'PEQ', 'kinds': ['input', 'stereo', 'fxret', 'mix', 'main', 'group', 'matrix']},
    {'id': 'comp', 'label': 'Comp', 'kinds': ['input', 'stereo', 'mix', 'main', 'group', 'matrix']},
    {'id': 'delay', 'label': 'Delay', 'kinds': ['input', 'stereo', 'fxret', 'mix', 'main', 'group', 'matrix']},
    {'id': 'geq', 'label': 'GEQ', 'kinds': ['mix', 'main', 'group', 'matrix']},
]
# Processing parameters, kept in state[ch]['p'][id] (GEQ bands in state[ch]['geq'][band]).
# The IDs come from the mixer's full sync, matched to settings by their default values. Entries with
# verified=True were checked against Qu-Pad's display on a real Qu-SB (fw 1.97); the rest are GUESSES
# until checked on the desk. Unverified parameters are read-only on a real mixer
# unless the app is started with --allow-unverified (the demo mixer always allows them).
# Scales (raw 0-127 -> display): bool; enum (options, raw values in 'values' if not 0, 1, 2...);
# steps (fixed values, see PEQ_WIDTHS); lin min..max (raw 0..top, default 127); bip (64 = 0, +-max);
# log min..max (exponential). Delay time is 14 bits over two IDs.
def _p(pid, sec, name, scale, band=None, verified=False, **kw):
    return dict(id=pid, sec=sec, name=name, scale=scale, band=band, verified=verified, **kw)

# PEQ width: 25 fixed widths in octaves, widest first (raw value rising = narrower), as Qu-Pad shows them.
# Raw = round((index + first) * 127 / grid): LM/HM use grid 24 from raw 0; LF/HF use grid 25 from one
# step up (raw 0x05 = 1.5 oct), and their Type (bell 0, shelf 6 for LF / 7 for HF) is a separate ID.
# Checked against Qu-Pad on a Qu-SB, fw 1.97 (2026-12-21).
PEQ_WIDTHS = dict(
    steps=[1.5, 1.4, 1.3, 1.2, 1.1, 1, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 2 / 3, 0.6, 0.55, 0.5, 0.45, 0.4,
           1 / 3, 0.3, 0.25, 0.2, 1 / 6, 0.13, 1 / 9],
    labels=['1.5', '1.4', '1.3', '1.2', '1.1', '1', '0.95', '0.9', '0.85', '0.8', '3/4', '0.7', '2/3', '0.6',
            '0.55', '0.5', '0.45', '0.4', '1/3', '0.3', '1/4', '0.2', '1/6', '0.13', '1/9'], unit='oct')
# Compressor ratio: 17 fixed steps, raw = round(index * 127 / 16); None = infinity. Checked against Qu-Pad.
COMP_RATIOS = dict(steps=[1, 1.05, 1.1, 1.2, 1.3, 1.4, 1.6, 1.8, 2, 2.2, 2.6, 3.2, 4, 5, 6, 10, None],
                   labels=['1:1', '1.05:1', '1.1:1', '1.2:1', '1.3:1', '1.4:1', '1.6:1', '1.8:1', '2:1', '2.2:1',
                           '2.6:1', '3.2:1', '4:1', '5:1', '6:1', '10:1', '∞:1'], unit='')

PROC = [
    _p(0x14, 'hpf', 'In', 'bool', verified=True),
    _p(0x13, 'hpf', 'Frequency', 'log', min=20, max=2000, unit='Hz', verified=True),
    _p(0x6A, 'hpf', 'Polarity', 'bool', verified=True),
    _p(0x46, 'gate', 'In', 'bool', verified=True),
    _p(0x44, 'gate', 'Threshold', 'lin', min=-72, max=18, unit='dB', verified=True),
    _p(0x45, 'gate', 'Depth', 'lin', min=0, max=60, unit='dB', sign=False, verified=True),
    _p(0x41, 'gate', 'Attack', 'log', min=0.05, max=300, unit='ms', verified=True),
    _p(0x43, 'gate', 'Hold', 'log', min=10, max=5000, unit='ms', verified=True),
    _p(0x42, 'gate', 'Release', 'log', min=10, max=1000, unit='ms', verified=True),
    _p(0x11, 'peq', 'In', 'bool', verified=True),
    _p(0x04, 'peq', 'Type', 'enum', band='LF', options=['Bell', 'Shelf'], values=[0, 6], verified=True),
    _p(0x01, 'peq', 'Gain', 'bip', band='LF', max=15, unit='dB', verified=True),
    _p(0x02, 'peq', 'Freq', 'log', band='LF', min=20, max=20000, unit='Hz', verified=True),
    _p(0x03, 'peq', 'Width', 'steps', band='LF', grid=25, first=1, **PEQ_WIDTHS, verified=True),
    _p(0x05, 'peq', 'Gain', 'bip', band='LM', max=15, unit='dB', verified=True),
    _p(0x06, 'peq', 'Freq', 'log', band='LM', min=20, max=20000, unit='Hz', verified=True),
    _p(0x07, 'peq', 'Width', 'steps', band='LM', grid=24, first=0, **PEQ_WIDTHS, verified=True),
    _p(0x09, 'peq', 'Gain', 'bip', band='HM', max=15, unit='dB', verified=True),
    _p(0x0A, 'peq', 'Freq', 'log', band='HM', min=20, max=20000, unit='Hz', verified=True),
    _p(0x0B, 'peq', 'Width', 'steps', band='HM', grid=24, first=0, **PEQ_WIDTHS, verified=True),
    _p(0x10, 'peq', 'Type', 'enum', band='HF', options=['Bell', 'Shelf'], values=[0, 7], verified=True),
    _p(0x0D, 'peq', 'Gain', 'bip', band='HF', max=15, unit='dB', verified=True),
    _p(0x0E, 'peq', 'Freq', 'log', band='HF', min=20, max=20000, unit='Hz', verified=True),
    _p(0x0F, 'peq', 'Width', 'steps', band='HF', grid=25, first=1, **PEQ_WIDTHS, verified=True),
    _p(0x68, 'comp', 'In', 'bool', verified=True),
    _p(0x61, 'comp', 'Type', 'enum', options=['Manual Peak', 'Manual RMS', 'Auto Slow Opto', 'Auto Punchbag'], verified=True),
    _p(0x66, 'comp', 'Threshold', 'lin', min=-46, max=18, unit='dB', verified=True),
    _p(0x65, 'comp', 'Ratio', 'steps', grid=16, first=0, **COMP_RATIOS, verified=True),
    _p(0x62, 'comp', 'Attack', 'log', min=0.3, max=300, unit='ms', verified=True),
    _p(0x63, 'comp', 'Release', 'log', min=100, max=2000, unit='ms', verified=True),
    _p(0x67, 'comp', 'Gain', 'lin', min=0, max=18, unit='dB', verified=True),
    _p(0x64, 'comp', 'Knee', 'enum', options=['Hard', 'Soft'], verified=True),
    _p(0x6D, 'delay', 'In', 'bool', verified=True),
    # Input/stereo/FX-ret: raw 0-64 (top), 64 = 85.0 ms (checked on an input against Qu-Pad).
    # Outputs (mix/main/group/matrix): raw 0-127 = 0-170 ms, per A&H's Qu MIDI Protocol V1.9+ doc,
    # checked against Qu-Pad on Mix 1 and Main LR. The ms-per-step is the same ~1.33 ms either way. 0x6B = Insert In/Out (doc).
    _p(0x6C, 'delay', 'Time', 'lin', min=0, max=85, top=64, unit='ms', verified=True,
       wide=dict(kinds=['mix', 'main', 'group', 'matrix'], max=170, top=127)),
    _p(0x71, 'geq', 'In', 'bool', verified=True),
    _p(0x70, 'geq', 'Band', 'bip', max=12, unit='dB', verified=True),   # VX = band 0-27 (0 = 31 Hz)
]
PROC_BY_ID = {d['id']: d for d in PROC}
GEQ_ID = 0x70
GEQ_BANDS = ['31', '40', '50', '63', '80', '100', '125', '160', '200', '250', '315', '400', '500', '630',
             '800', '1k', '1k25', '1k6', '2k', '2k5', '3k15', '4k', '5k', '6k3', '8k', '10k', '12k5', '16k']

# dSNAKE preamp parameters are addressed by socket (VX), kept in ds[id][socket]
DS_PARAMS = {0x58: 'dSNAKE gain', 0x59: 'dSNAKE pad', 0x5A: 'dSNAKE 48V'}
WRITABLE_PARAMS = {0x19, 0x69, 0x52, 0x54, 0x58, 0x59, 0x5A, 0x51, 0x18, 0x12, 0x57, 0x56}
BALANCE_CHANNELS = range(0x64, 0x6E)

# MIDI Machine Control transport codes (F0 7F 7F 06 TC F7).
MMC_TC = {'stop': 0x01, 'play': 0x02, 'ff': 0x04, 'rew': 0x05, 'record': 0x06, 'pause': 0x09}


# ---------- meters ----------
def unpack_7in8(data):
    """Undo the Qu's 7-bit packing: each group of 8 MIDI bytes starts with a byte holding the
    top bits of the next 7. Returns the 8-bit bytes."""
    out = bytearray()
    for g in range(0, len(data), 8):
        grp = data[g:g + 8]
        msb = grp[0]
        for j, b in enumerate(grp[1:]):
            out.append(b | (0x80 if msb & (1 << (6 - j)) else 0))
    return out


def pack_7in8(raw):
    """Inverse of unpack_7in8 (used by the simulated mixer)."""
    out = []
    for g in range(0, len(raw), 7):
        grp = raw[g:g + 7]
        out.append(sum(1 << (6 - j) for j, b in enumerate(grp) if b & 0x80))
        out += [b & 0x7F for b in grp]
    return out


def meter_values(data):
    """Meter payload -> list of dB values (16-bit little-endian, 7Q8 fixed point, 0x8000 offset).
    Byte order confirmed on a real Qu-SB (fw 1.97): silence reads -110 dB."""
    raw = unpack_7in8(data)
    return [(int.from_bytes(raw[k:k + 2], 'little') - 0x8000) / 256 for k in range(0, len(raw) - 1, 2)]


# Qu-32 / Qu-Pac / Qu-SB meter block layout, checked against a real Qu-SB (fw 1.97, 790 values per block).
# Every channel has a block of 10 meters; a stereo channel has a block for L followed by a block for R.
# Input block, as measured: 0-3 preamp..pre-dynamics (equal with flat processing), 4-5 after processing,
# 6 post-fader/pan, 7-9 gate/compressor status (about 0 dB when idle).
# Mix/LR block: 0 is silent on Main LR, 1-6 carry the bus signal.
# After the matrix (from value 640) come outputs, a 31-band RTA and other meters the app doesn't use.
IN_METER = 3      # input block: pre-fader channel signal (what the desk's strip meter shows)
PRE_METER = 0     # input block: post-preamp, used for the gain-staging light
MIX_METER = 5     # mix block: bus signal
METER_LAYOUT = [
    ('in', list(range(0x20, 0x38)), 10),       # inputs 1-24              (values 0-239)
    ('st_in', [0x40, 0x41, 0x42], 20),          # ST 1-3, L then R         (240-299)
    ('skip', [None], 20),                       # two blocks the app doesn't show (300-319)
    ('in', list(range(0x38, 0x40)), 10),        # inputs 25-32             (320-399)
    ('mix', [0x60, 0x61, 0x62, 0x63], 10),      # mono mixes 1-4           (400-439)
    ('st_mix', [0x64, 0x65, 0x66, 0x67], 20),   # mixes 5-6, 7-8, 9-10, Main LR (440-519; LR confirmed at 500)
    ('st_mix', [0x68, 0x69, 0x6A, 0x6B], 20),   # groups                   (520-599)
    ('st_mix', [0x6C, 0x6D], 20),               # matrix                   (600-639)
]

# Which channels meter as true stereo (two distinct L/R bars); the rest are mono (one bar).
STEREO_METER_CHANNELS = {c for kind, chans, _ in METER_LAYOUT if kind in ('st_in', 'st_mix')
                         for c in chans if c is not None}
for _c in CHANNELS:
    _c['stereo'] = _c['ch'] in STEREO_METER_CHANNELS

# ---- RTA (31-band 1/3-octave spectrum) ----
# In the meter block's Stereo Monitor block (per the protocol doc): RTA L then RTA R, 31 bands each.
# For Qu-32/Pac/SB the monitor block starts at value 640; RTA L at 656, RTA R at 687.
RTA_BASE_L, RTA_BASE_R, RTA_N = 656, 687, 31
RTA_FREQS = [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
             1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000, 20000]

def rta_bands(values):
    """31-band spectrum (dB) from a decoded meter value list: per-band max of the L and R RTA.
    The Qu has one RTA, fed by the PAFL/monitor bus (Main LR when nothing is soloed)."""
    if len(values) < RTA_BASE_R + RTA_N:
        return []
    return [max(-90, round(max(values[RTA_BASE_L + k], values[RTA_BASE_R + k]))) for k in range(RTA_N)]


def _source_meters():
    """Qu-Drive track source id -> (label, meter value, meter value when set to Direct Outs).

    Ids checked in Qu-Pad for one of each kind. For inputs the meter with Insert Sends (post-preamp) was
    checked too; the other meters follow A&H's meter table and haven't been compared with Qu-Pad."""
    out = {}
    def block(first, label, start, ins, direct):
        out[first] = (label, start + ins, start + direct)
    for n in range(32): block(1 + n, f'CH {n + 1}', n * 10 if n < 24 else 320 + (n - 24) * 10, PRE_METER, 6)
    for n in range(6): block(33 + n, f'ST {n // 2 + 1} {"LR"[n % 2]}', 240 + n * 10, PRE_METER, 6)
    for n in range(8): block(39 + n, f'FX {n // 2 + 1} {"LR"[n % 2]}', 718 + n // 2 * 18, 7 + n % 2, 7 + n % 2)
    for n in range(4): block(47 + n, f'Mix {n + 1}', 400 + n * 10, 5, 5)
    for n in range(6): block(51 + n, f'Mix {n + 5} {"LR"[n % 2]}', 440 + n * 10, 5, 5)
    for n, (label, k) in enumerate((('Pre L', 645), ('Pre R', 646), ('LR L', 647), ('LR R', 648), ('L+R Pre', 649), ('L+R', 650))):
        block(57 + n, label, k, 0, 0)
    for n in range(8): block(63 + n, f'Grp {n + 1} {"LR"[n % 2]}', 520 + n * 10, 1, 5)
    for n in range(4): block(71 + n, f'Mtx {n + 1} {"LR"[n % 2]}', 600 + n * 10, 5, 5)
    for n in range(2): block(75 + n, f'PAFL {"LR"[n]}', 640 + n, 0, 0)
    return out


TRACK_SOURCES = _source_meters()


def record_levels(values, tracks, direct=False):
    """Levels (whole dB) going to Qu-Drive: stereo recorder L, R, then one per multitrack track (None: no source).

    `tracks` are source ids; `direct` = the mixer's CH/ST/Grp source is Direct Outs rather than Insert Sends."""
    def level(k):
        return max(-90, min(30, round(values[k]))) if k < len(values) else -90
    return [level(653), level(654)] + [level(TRACK_SOURCES[t][2 if direct else 1]) if t in TRACK_SOURCES else None
                                       for t in tracks]


def map_meters(values):
    """dB value list -> {ch: (left, right, preamp)}. Stereo: L block (10) then R block (10)."""
    out, pos, n = {}, 0, len(values)
    for kind, chans, size in METER_LAYOUT:
        for ch in chans:
            if pos + size > n:
                return out
            if kind == 'in':
                v = values[pos + IN_METER]; out[ch] = (v, v, values[pos + PRE_METER])
            elif kind == 'st_in':
                out[ch] = (values[pos + IN_METER], values[pos + 10 + IN_METER],
                           max(values[pos + PRE_METER], values[pos + 10 + PRE_METER]))
            elif kind == 'mix':
                v = values[pos + MIX_METER]; out[ch] = (v, v, v)
            elif kind == 'st_mix':
                l, r = values[pos + MIX_METER], values[pos + 10 + MIX_METER]
                out[ch] = (l, r, max(l, r))
            pos += size
    return out


class MidiParser:
    """Splits a raw MIDI byte stream into (status, data) messages and SysEx blocks.
    Handles running status and drops realtime bytes such as 0xFE active sensing."""
    def __init__(self, on_msg, on_sysex):
        self.on_msg, self.on_sysex = on_msg, on_sysex
        self.status, self.data, self.sysex = 0, [], None

    def feed(self, buf):
        for b in buf:
            if b >= 0xF8:
                continue
            if b == 0xF0:
                self.sysex = [b]; continue
            if self.sysex is not None:
                self.sysex.append(b)
                if b == 0xF7:
                    s, self.sysex = self.sysex, None
                    self.on_sysex(s)
                elif len(self.sysex) > 65536:
                    self.sysex = None
                continue
            if b & 0x80:
                self.status, self.data = b, []; continue
            if not self.status:
                continue
            self.data.append(b)
            need = 1 if (self.status & 0xF0) in (0xC0, 0xD0) else 2
            if len(self.data) == need:
                d, self.data = self.data, []
                self.on_msg(self.status, d)


class QuMixer:
    def __init__(self, host='', port=51325):
        self.host, self.port = host, port
        self.n = 0                      # Qu MIDI channel 0-15, learned from the mixer
        self.state = blank_state()
        self.ds = {i: {} for i in DS_PARAMS}
        self.box = None
        self.info = {'connected': False, 'synced': False, 'model': None, 'firmware': None, 'error': None}
        self._listeners = {}
        self._writer = None
        self._task = None
        self._nrpn = {}
        self._parser = MidiParser(self._on_msg, self._on_sysex)

    # ---- tiny event emitter ----
    def on(self, event, fn): self._listeners.setdefault(event, []).append(fn)
    def _emit(self, event, *a):
        for fn in self._listeners.get(event, []): fn(*a)

    def _set_info(self, **patch):
        self.info.update(patch); self._emit('info', self.info)

    # ---- connection ----
    def connect(self, host=None):
        if host is not None: self.host = host
        self.disconnect(silent=True)
        if self.host:
            self._task = asyncio.ensure_future(self._run())

    def disconnect(self, silent=False):
        if self._task: self._task.cancel(); self._task = None
        if self._writer: self._writer.close(); self._writer = None
        if not silent: self._set_info(connected=False, synced=False)

    async def _run(self):
        while True:
            keepalive = None
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), 5)
                sock = writer.get_extra_info('socket')
                if sock is not None:
                    import socket; sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self._writer = writer
                self.state = blank_state()
                self.ds = {i: {} for i in DS_PARAMS}
                self._set_info(connected=True, synced=False, error=None)
                self._emit('reset')
                self._write([0xFE])
                # Get System State, all-call, flag 1 = full parameter sync (Qu-Pad style)
                self._write(SYSEX_PREFIX + [0x7F, 0x10, 0x01, 0xF7])
                keepalive = asyncio.ensure_future(self._keepalive())
                while True:
                    data = await reader.read(4096)
                    if not data: break
                    self._parser.feed(data)
                self._set_info(error='Mixer closed the connection')
            except asyncio.CancelledError:
                if keepalive: keepalive.cancel()
                raise
            except Exception as e:
                self._set_info(error=str(e) or type(e).__name__)
            if keepalive: keepalive.cancel()
            self._writer = None
            self._set_info(connected=False, synced=False)
            await asyncio.sleep(3)

    async def _keepalive(self):
        # The Qu drops idle connections (5 s in sync mode, 12 s otherwise).
        tick = 0
        while True:
            await asyncio.sleep(1)
            self._write([0xFE])
            tick += 1
            if self.info.get('synced') and tick % 5 == 0:
                self.meters_on()          # harmless to repeat; keeps meters flowing

    def meters_on(self, on=True):
        self._write(SYSEX_PREFIX + [self.n, 0x12, 1 if on else 0, 0xF7])

    def _write(self, data):
        if self._writer and not self._writer.is_closing():
            self._writer.write(bytes(data))

    # ---- outgoing commands (also update local state) ----
    def _nrpn_out(self, ch, pid, va, vx):
        b = 0xB0 | self.n
        self._write([b, 0x63, ch, b, 0x62, pid, b, 0x06, va & 0x7F, b, 0x26, vx & 0x7F])

    def set_fader(self, ch, v): self._nrpn_out(ch, 0x17, v, 0x07); self._apply(ch, 'fader', v)
    def set_send(self, ch, vx, v): self._nrpn_out(ch, 0x20, v, vx); self._apply(ch, 'send', v, vx)
    def set_pan(self, ch, vx, v): self._nrpn_out(ch, 0x16, v, vx); self._apply(ch, 'pan', v, vx)

    def set_assign(self, ch, vx, on):
        """Route a source into a mix/group/FX send (NRPN 0x55, VX = send index)."""
        v = 1 if on else 0
        self._nrpn_out(ch, 0x55, v, vx); self._apply(ch, 'asn', v, vx)

    def set_prepost(self, ch, vx, pre):
        """Send pre- or post-fader for one mix/group/FX send (NRPN 0x50, VX = send index; 1 = pre)."""
        v = 1 if pre else 0
        self._nrpn_out(ch, 0x50, v, vx); self._apply(ch, 'pp', v, vx)

    def set_group_assign(self, ch, grp, on, mute_group=False):
        """Add/remove a channel to DCA group (0x40) or mute group (0x5C). grp = 0-3.
        VA packs the group index with the on bit (0x40); VX is 07."""
        pid = 0x5C if mute_group else 0x40
        va = (0x40 if on else 0) | (grp & 0x0F)
        self._nrpn_out(ch, pid, va, 0x07)
        self._apply(ch, 'mg' if mute_group else 'dca', 1 if on else 0, grp & 0x0F)

    def set_param(self, ch, pid, va, vx):
        if pid not in WRITABLE_PARAMS: return
        if pid == 0x56:
            if ch not in BALANCE_CHANNELS: return
            va = min(va, 0x4A)
        self._nrpn_out(ch, pid, va, vx)
        self._apply_param(ch, pid, va, vx)

    def set_proc(self, ch, pid, va, vx=0x00):
        """Write a processing parameter (see PROC). The caller decides whether that is allowed."""
        if pid not in PROC_BY_ID: return
        self._nrpn_out(ch, pid, va, vx)
        if pid == GEQ_ID: self._apply(ch, 'geq', va, vx)
        else: self._apply(ch, 'p', va, pid)

    def _apply_param(self, ch, pid, va, vx):
        if pid in DS_PARAMS:
            self.ds[pid][vx] = va
            self._emit('ds', {'id': pid, 'vx': vx, 'val': va})
        elif pid in CH_PARAMS:
            self._apply(ch, 'p', va, pid)

    def set_mute(self, ch, on):
        b = 0x90 | self.n
        self._write([b, ch, 0x7F if on else 0x3F, b, ch, 0x00])
        self._apply(ch, 'mute', bool(on))

    def set_name(self, ch, name):
        clean = ''.join(c for c in str(name) if 0x20 <= ord(c) <= 0x7E)[:6]
        self._write(SYSEX_PREFIX + [self.n, 0x03, ch] + list(clean.encode('ascii')) + [0xF7])
        self._apply(ch, 'name', clean)

    def recall_scene(self, num):
        ss = max(0, min(99, int(num) - 1))
        b = 0xB0 | self.n
        self._write([b, 0x00, 0x00, b, 0x20, 0x00, 0xC0 | self.n, ss])
        self._emit('scene', num)

    def send_mmc(self, cmd):
        """MIDI Machine Control transport (F0 7F 7F 06 TC F7). Meant for a DAW connected
        to the desk. Tested on a Qu-SB: Record does not start the desk's own Qu-Drive recorder.
        There is no transport status back over MIDI, so this is fire-and-forget."""
        tc = MMC_TC.get(cmd)
        if tc is None: return
        self._write([0xF0, 0x7F, 0x7F, 0x06, tc, 0xF7])
        self._emit('mmc', cmd)

    async def request_names(self):
        for c in CHANNELS:
            if c['kind'] == 'mutegroup': continue
            self._write(SYSEX_PREFIX + [self.n, 0x01, c['ch'], 0xF7])
            await asyncio.sleep(0.015)

    def _apply(self, ch, key, val, sub=None):
        c = self.state.get(ch)
        if c is None: return
        if sub is None: c[key] = val
        else: c[key][sub] = val
        self._emit('update', {'ch': ch, 'key': key, 'val': val, 'sub': sub})

    # ---- incoming ----
    def _on_msg(self, status, d):
        hi, chn = status & 0xF0, status & 0x0F
        if chn != self.n: return
        if hi == 0x90:
            ch, vel = d
            if vel: self._apply(ch, 'mute', vel >= 0x40)
        elif hi == 0xB0:
            acc = self._nrpn.setdefault(chn, {})
            cc, v = d
            if cc == 0x63: acc['ch'] = v
            elif cc == 0x62: acc['id'] = v
            elif cc == 0x06: acc['va'] = v
            elif cc == 0x26 and 'ch' in acc and 'id' in acc and 'va' in acc:
                ch, pid, va = acc['ch'], acc['id'], acc['va']
                if pid == 0x17: self._apply(ch, 'fader', va)
                elif pid == 0x20: self._apply(ch, 'send', va, v)
                elif pid == 0x16: self._apply(ch, 'pan', va, v)
                elif pid == 0x55: self._apply(ch, 'asn', va, v)
                elif pid == 0x50: self._apply(ch, 'pp', va, v)
                elif pid == 0x40: self._apply(ch, 'dca', 1 if va & 0x40 else 0, va & 0x0F)
                elif pid == 0x5C: self._apply(ch, 'mg', 1 if va & 0x40 else 0, va & 0x0F)
                elif pid in CH_PARAMS or pid in DS_PARAMS: self._apply_param(ch, pid, va, v)
                elif pid == GEQ_ID: self._apply(ch, 'geq', va, v)
                elif pid in PROC_BY_ID: self._apply(ch, 'p', va, pid)
        elif hi == 0xC0:
            self._emit('scene', d[0] + 1)

    def _on_sysex(self, s):
        if len(s) < 10 or s[1:8] != SYSEX_PREFIX[1:8]: return
        cmd = s[9]
        if cmd == 0x11 and len(s) >= 14:
            if s[8] <= 0x0F: self.n = s[8]
            self.box = s[10]
            self._set_info(model=MODELS.get(s[10], f'Qu (id {s[10]})'), firmware=f'{s[11]}.{s[12]}', midiChannel=self.n + 1)
        elif cmd == 0x14:
            self._set_info(synced=True)
            asyncio.ensure_future(self.request_names())
            if self.box in (3, 4, 5):   # meter layout known for Qu-32 / Qu-Pac / Qu-SB
                self.meters_on()
        elif cmd == 0x13 and self.box in (3, 4, 5):
            vals = meter_values(s[10:-1])
            self._emit('meter_values', vals)
            self._emit('meters', map_meters(vals))
            self._emit('rta', rta_bands(vals))
        elif cmd == 0x02 and len(s) >= 12:
            name = bytes(s[11:-1]).decode('ascii', 'replace').replace('\0', '').strip()
            self._apply(s[10], 'name', name)
