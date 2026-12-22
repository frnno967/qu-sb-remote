#!/usr/bin/env python3
"""Qu-SB Remote: browser remote control for Allen & Heath Qu-SB / Qu mixers. Standard library only.

    python3 server.py                        # opens the browser and searches for mixers
    python3 server.py --mixer 192.168.1.70   # connect straight away
    python3 server.py --demo                 # simulated mixer, no hardware needed
    options: --port 8080  --bind 0.0.0.0  --no-open  --stay  --exit-delay 8
Requires Python 3.8+. Quits when the last browser window on this computer closes (unless --stay).
"""
import argparse
import asyncio
import base64
import hashlib
import json
import mimetypes
import os
import signal
import socket
import struct
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qu_protocol import QuMixer, CHANNELS, BUSES, PROC, PROC_BY_ID, PROC_SECTIONS, GEQ_BANDS, RTA_FREQS, TRACK_SOURCES, record_levels  # noqa: E402
from daw_midi import DawPort  # noqa: E402
from discovery import discover, local_networks  # noqa: E402
from qu_link import DUCK_PARAMS, FX_CONTROLS, FX_PRESETS, FX_TYPES, DeskLink  # noqa: E402

HERE = Path(__file__).resolve().parent
PUBLIC = (HERE / 'public').resolve()
WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

ap = argparse.ArgumentParser(description='Qu-SB Remote')
ap.add_argument('--mixer', help='mixer IP address')
ap.add_argument('--port', type=int)
ap.add_argument('--bind')
ap.add_argument('--demo', action='store_true')
ap.add_argument('--still', action='store_true', help='demo: no simulated desk movement')
ap.add_argument('--allow-unverified', action='store_true',
                help='let the processing screens change settings whose protocol mapping is not verified yet')
ap.add_argument('--no-open', action='store_true')
ap.add_argument('--stay', action='store_true', help='keep running after the browser on this computer is closed')
ap.add_argument('--exit-delay', type=float, default=8, help='seconds to wait after the last local browser closes (default 8)')
ap.add_argument('--install-menu', action='store_true', help='Linux: add/repair "Qu-SB Remote" in the app menu, then exit')
ap.add_argument('--uninstall-menu', action='store_true', help='Linux: remove the app menu entry, then exit')
args = ap.parse_args()


# ---------- settings (kept outside the app folder so they survive updates) ----------
def _config_dir():
    if sys.platform.startswith('win'):
        base = Path(os.environ.get('APPDATA') or Path.home())
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / 'qu-sb-remote'


CONFIG_FILE = _config_dir() / 'config.json'
config = {}
for _f in (CONFIG_FILE, HERE / 'config.json'):     # second one: older versions kept it in the app folder
    try:
        config = json.loads(_f.read_text()); break
    except Exception:
        pass


def save_config():
    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(config, indent=2))
    except Exception as e:
        print('  could not save settings:', e)


# ---------- Linux app-menu launcher ----------
if args.install_menu or args.uninstall_menu:
    if not sys.platform.startswith('linux'):
        sys.exit('The app-menu launcher is for Linux. On Windows or Mac, use the Start Qu Remote launcher in this folder.')
    import linux_launcher
    linux_launcher.uninstall() if args.uninstall_menu else linux_launcher.install()
    sys.exit(0)

# A launcher that points somewhere else (folder moved, old version): replace it quietly.
if sys.platform.startswith('linux'):
    try:
        import linux_launcher
        if linux_launcher.needs_repair():
            linux_launcher.install(say=lambda *_: None); print('  (Updated the app menu launcher to this folder.)')
    except Exception:
        pass

HTTP_PORT = args.port or config.get('port', 8080)
BIND = args.bind or config.get('bind', '0.0.0.0')

mixer = QuMixer()
clients = set()
local_clients = set()      # browser windows on this computer
OWN_IPS = {str(n.ip) for n in local_networks()}
_exit_timer = None
_stop = None               # asyncio.Event, set to shut down


def is_local(writer):
    peer = (writer.get_extra_info('peername') or ('',))[0]
    if peer.startswith('::ffff:'): peer = peer[7:]
    return peer.startswith('127.') or peer == '::1' or peer in OWN_IPS


def local_client_gone():
    """Quit shortly after the last browser window on this computer closes (reloads reconnect in time)."""
    global _exit_timer
    if args.stay or local_clients or _exit_timer: return
    def maybe_exit():
        global _exit_timer
        _exit_timer = None
        if not local_clients:
            print('  Browser closed – exiting. (Use --stay to keep running for phones/tablets.)', flush=True)
            _stop.set()
    _exit_timer = asyncio.get_running_loop().call_later(args.exit_delay, maybe_exit)


def local_client_back():
    global _exit_timer
    if _exit_timer: _exit_timer.cancel(); _exit_timer = None


# ---------- WebSocket helpers ----------
def ws_frame(obj):
    payload = json.dumps(obj, separators=(',', ':')).encode()
    n = len(payload)
    if n < 126: head = bytes([0x81, n])
    elif n < 65536: head = bytes([0x81, 126]) + struct.pack('>H', n)
    else: head = bytes([0x81, 127]) + struct.pack('>Q', n)
    return head + payload


def send_to(writer, obj):
    if not writer.is_closing():
        writer.write(ws_frame(obj))


def broadcast(obj):
    frame = ws_frame(obj)
    for w in list(clients):
        if not w.is_closing(): w.write(frame)


def hello():
    return {'t': 'hello', 'channels': CHANNELS, 'buses': BUSES, 'state': mixer.state,
            'info': mixer.info, 'host': mixer.host, 'demo': args.demo, 'scan': scan,
            'daw': daw.ok, 'ds': mixer.ds, **links_msg(), 'remote': remote_urls(),
            'duck': duck_msg()['v'], 'fx': desk.fx, 'drive': desk.drive, 'driveNames': desk.names, 'scenes': desk.scenes, 'trackSources': {i: s[0] for i, s in TRACK_SOURCES.items()}, 'fxPresets': FX_PRESETS, 'fxTypes': FX_TYPES,
            'proc': {'params': PROC + DUCK_PARAMS + FX_CONTROLS, 'sections': SECTIONS, 'geqBands': GEQ_BANDS,
                     'unlocked': proc_unlocked()}, 'rtaFreqs': RTA_FREQS, 'rtaCh': rta['ch']}


# The ducker and FX settings aren't in the MIDI protocol: they go over the Qu-Pad-port connection (qu_link.py).
_at = [s['id'] for s in PROC_SECTIONS].index('gate') + 1
SECTIONS = [{'id': 'fx', 'label': 'FX', 'kinds': ['fxret']}] + PROC_SECTIONS[:_at] + [{'id': 'duck', 'label': 'Ducker', 'kinds': ['input']}] + PROC_SECTIONS[_at:]


def duck_msg():
    """Ducker settings by channel; empty when the Qu-Pad-port connection isn't up."""
    return {'t': 'duck', 'v': {0x20 + i: d for i, d in desk.duck.items()}}


def proc_unlocked():
    """Unverified processing parameters may be written: always on the demo mixer, otherwise only on request."""
    return bool(args.demo or args.allow_unverified)


def links_msg():
    """Desk links when the Qu-Pad-port connection is up, otherwise the app's own links."""
    if desk.connected:
        return {'links': sorted(0x20 + i for i in desk.pairs), 'linkMode': 'desk'}
    return {'links': sorted(links), 'linkMode': 'app'}


def connect_desk_link():
    desk.connect('127.0.0.1' if args.demo else mixer.host)


# ---------- spectrum on any channel's EQ ----------
# The Qu has one RTA, fed by the solo (PAFL) bus, so showing a channel's spectrum means soloing it. A browser
# asks for this every 2 seconds while its EQ screen is open; when it stops asking (closed, asleep, network
# gone), the solos are put back as they were.
PAFL = 0x51
RTA_KEEP = 6
RTA_CHANNELS = {c['ch'] for c in CHANNELS if c['kind'] not in ('main', 'dca', 'mutegroup')}
rta = {'ch': None, 'prev': [], 'client': None, 'until': 0, 'since': 0}


def soloed():      # the mixer's first sync only mentions the solos that are on
    return [ch for ch, s in mixer.state.items() if (s.get('p') or {}).get(PAFL) == 1]


def set_solo(ch, on):
    mixer.set_param(ch, PAFL, int(on), 7)


def rta_channels(ch):
    """The channels that light up when ch is soloed: a linked pair goes together."""
    left = ch & ~1
    linked = 0x20 <= ch < 0x40 and (left - 0x20 in desk.pairs if desk.connected else False)
    return {left, left + 1} if linked else {ch}


def rta_ready():
    return mixer.info['connected'] and mixer.info['synced']


def rta_ask(client, ch):
    """A browser wants the spectrum of channel ch, or (None) no longer does."""
    if ch is None:
        if rta['client'] is client: rta_stop()
        return
    if not rta_ready() or ch not in RTA_CHANNELS:
        return
    if rta['ch'] == ch and rta['client'] is client:
        rta['until'] = time.monotonic() + RTA_KEEP
        return
    before = rta['prev'] if rta['ch'] is not None else soloed()     # moving on to another channel keeps the original solos
    for other in soloed():
        if other not in rta_channels(ch): set_solo(other, False)
    if ch not in soloed(): set_solo(ch, True)
    rta.update(ch=ch, prev=before, client=client, until=time.monotonic() + RTA_KEEP, since=time.monotonic())
    broadcast({'t': 'rta', 'ch': ch})


def rta_stop(restore=True):
    ch, prev = rta['ch'], rta['prev']
    if ch is None: return
    rta.update(ch=None, prev=[], client=None)
    if restore:
        for own in rta_channels(ch):
            if own not in prev and own in soloed(): set_solo(own, False)
        for other in prev:
            if other not in soloed(): set_solo(other, True)
    broadcast({'t': 'rta', 'ch': None})


def rta_check():
    if rta['ch'] is None or not rta_ready(): return      # no mixer: the solo is undone once it's back
    if time.monotonic() - rta['since'] < 0.7: return      # the mixer is still echoing our own changes
    now = set(soloed())
    if rta['ch'] not in now or now - rta_channels(rta['ch']): rta_stop(restore=False)   # someone changed the solos: theirs stand
    elif rta['client'] not in clients or time.monotonic() > rta['until']: rta_stop()


def on_client_message(m, client=None):
    t = m.get('t')
    ch = int(m.get('ch', 0) or 0)
    v = max(0, min(127, int(m.get('v', 0) or 0)))
    if t == 'fader': mixer.set_fader(ch, v)
    elif t == 'send': mixer.set_send(ch, int(m.get('vx', 0)), v)
    elif t == 'assign': mixer.set_assign(ch, int(m.get('vx', 0)), bool(m.get('on')))
    elif t == 'prepost': mixer.set_prepost(ch, int(m.get('vx', 0)), bool(m.get('pre')))
    elif t == 'dca': mixer.set_group_assign(ch, int(m.get('grp', 0)), bool(m.get('on')))
    elif t == 'mg': mixer.set_group_assign(ch, int(m.get('grp', 0)), bool(m.get('on')), mute_group=True)
    elif t == 'pan': mixer.set_pan(ch, int(m.get('vx', 0)), min(0x4A, v))
    elif t == 'mute': mixer.set_mute(ch, bool(m.get('on')))
    elif t == 'name': mixer.set_name(ch, m.get('name', ''))
    elif t == 'scene': mixer.recall_scene(int(m.get('n', 1)))
    elif t == 'mmc': daw.send(str(m.get('cmd', '')))
    elif t == 'connect' and not args.demo:
        rta_stop()
        mixer.connect(str(m.get('host', '')).strip())
        connect_desk_link()
        config['host'] = mixer.host
        save_config()
    elif t == 'disconnect' and not args.demo:
        rta_stop()
        mixer.disconnect()
        desk.disconnect()
    elif t == 'param':
        mixer.set_param(ch, int(m.get('id', 0)), v, int(m.get('vx', 7)))
    elif t == 'proc':
        d = PROC_BY_ID.get(int(m.get('id', -1)))
        if d and (d['verified'] or proc_unlocked()):
            mixer.set_proc(ch, d['id'], v, int(m.get('vx', 0)))
    elif t == 'duck':
        desk.set_duck(ch - 0x20, m.get('id'), int(m.get('v', -1)))
    elif t == 'fx':
        desk.recall_fx(int(m.get('n', -1)), int(m.get('v', -1)))
    elif t == 'fxset':
        desk.set_fx(int(m.get('n', -1)), m.get('id'), int(m.get('v', -1)))
    elif t == 'tap':
        desk.set_tap(int(m.get('n', -1)), m.get('side'), float(m.get('ms', 0)))
    elif t == 'taplink':
        desk.set_tap_link(int(m.get('n', -1)), bool(m.get('on')))
    elif t == 'scenes':         # scene panel: read the list again, store, rename or clear
        if m.get('cmd') == 'list': desk.ask_scenes()
        else: desk.scene(m.get('cmd'), int(m.get('n', 0)), m.get('name') or '', bool(m.get('over')))
    elif t == 'drive':          # open the Qu-Drive panel, or start/stop a recording
        if m.get('cmd') == 'watch': desk.watch_drive()
        elif m.get('cmd') in ('record', 'stop'): desk.record(m.get('kind'), m['cmd'] == 'record')
        elif m.get('cmd') == 'source': desk.set_track_source(int(m.get('n', -1)), int(m.get('v', -1)))
        elif m.get('cmd') == 'direct': desk.set_direct_outs(bool(m.get('on')))
        elif m.get('cmd') == 'play': desk.play(m.get('kind'), m.get('what'), float(m.get('v', 0)))
    elif t == 'link':
        # link an input pair (odd channel + the next one): on the desk itself when the Qu-Pad-port
        # connection is up (the mixer then reports back), otherwise only in this app
        if 0x20 <= ch < 0x40 and (ch - 0x20) % 2 == 0:
            if not desk.set_link(ch - 0x20, bool(m.get('on'))):
                (links.add if m.get('on') else links.discard)(ch)
                config['links'] = sorted(links); save_config()
                broadcast({'t': 'links', **links_msg()})
    elif t == 'rta':
        rta_ask(client, None if m.get('ch') is None else ch)
    elif t == 'scan':
        start_scan()
    elif t == 'quit' and client is not None and not is_local(client):
        send_to(client, {'t': 'bye', 'remote': True})       # a phone or tablet only disconnects itself
    elif t == 'quit':
        print('  Quit requested from the browser.', flush=True)
        broadcast({'t': 'bye'})
        asyncio.get_running_loop().call_later(0.3, _stop.set)


# ---------- network scan ----------
scan = {'running': False, 'mixers': []}


def start_scan():
    if scan['running']:
        broadcast({'t': 'scan', **scan}); return
    scan.update(running=True, mixers=[])
    broadcast({'t': 'scan', **scan})

    def found(rec):
        scan['mixers'] = [m for m in scan['mixers'] if m['host'] != rec['host']] + [rec]
        broadcast({'t': 'scan', **scan})

    async def run():
        skip = []
        if args.demo:  # the simulated mixer is the only one there is
            found({'host': 'demo', 'model': 'Qu-SB (simulated)', 'firmware': '1.95', 'via': 'demo', 'current': True})
        else:
            if mixer.info['connected']:   # the Qu takes one TCP client: don't knock on the one we're using
                skip.append(mixer.host)
                found({'host': mixer.host, 'model': mixer.info.get('model'), 'firmware': mixer.info.get('firmware'), 'via': 'connected', 'current': True})
            try:
                await discover(found, skip_hosts=skip)
            except Exception as e:
                print('scan error:', e)
        scan['running'] = False
        broadcast({'t': 'scan', **scan})
        print(f"  [scan] found {len(scan['mixers'])}: " + ', '.join(f"{m['host']} ({m.get('model') or '?'})" for m in scan['mixers']), flush=True)

    asyncio.ensure_future(run())


daw = DawPort()     # the DAW buttons: a MIDI port for recording software on this computer
links = set(config.get('links', []))   # app-only links, used when the desk link can't be reached
desk = DeskLink(lambda: broadcast({'t': 'links', **links_msg()}), lambda: broadcast(duck_msg()),
                lambda: broadcast({'t': 'fx', 'v': desk.fx}),
                lambda: broadcast({'t': 'drive', 'v': desk.drive}),
                lambda: broadcast({'t': 'names', 'v': desk.names}),
                lambda: broadcast({'t': 'scenes', 'v': desk.scenes}))
mixer.on('update', lambda u: broadcast({'t': 'upd', **u}))
mixer.on('ds', lambda d: broadcast({'t': 'ds', **d}))

# Meters: the mixer sends them fast; forward the latest at most ~15 times a second.
# Payload: for each channel in CHANNELS order, [left, right, preamp] in whole dB (-90 = silence/none).
_latest_meters = None
_latest_rta = None
def _on_meters(m):
    global _latest_meters
    _latest_meters = m
def _on_rta(r):
    global _latest_rta
    _latest_rta = r
mixer.on('meters', _on_meters)
mixer.on('rta', _on_rta)
_meter_values = []
def _on_values(v):
    global _meter_values
    _meter_values = v
mixer.on('meter_values', _on_values)
_CH_ORDER = [c['ch'] for c in CHANNELS]


async def meter_pump():
    global _latest_meters, _latest_rta
    while True:
        await asyncio.sleep(1 / 15)
        rta_check()
        m, _latest_meters = _latest_meters, None
        r, _latest_rta = _latest_rta, None
        if m is None or not clients: continue
        flat = []
        for ch in _CH_ORDER:
            l, r2, pre = m.get(ch, (-90, -90, -90))
            flat += [max(-90, min(30, round(l))), max(-90, min(30, round(r2))), max(-90, min(30, round(pre)))]
        msg = {'t': 'm', 'v': flat}
        if r:
            msg['rta'] = r
        if desk.drive['on']:        # levels going to the USB recorder
            msg['d'] = record_levels(_meter_values, desk.drive['tracks'], desk.drive['direct'])
        broadcast(msg)

mixer.on('info', lambda info: broadcast({'t': 'info', 'info': info, 'host': mixer.host}))
mixer.on('reset', lambda: broadcast(hello()))
mixer.on('scene', lambda n: broadcast({'t': 'scene', 'n': n}))
mixer.on('info', lambda i: print(f"  [mixer] {'connected' if i['connected'] else 'disconnected'}"
                                 f"{', synced' if i['synced'] else ''}"
                                 f"{' – ' + i['model'] + ' fw ' + i['firmware'] if i.get('model') else ''}"
                                 f"{' (' + i['error'] + ')' if i.get('error') else ''}", flush=True))


async def websocket_session(reader, writer, key):
    accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
    writer.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                  f'Sec-WebSocket-Accept: {accept}\r\n\r\n').encode())
    sock = writer.get_extra_info('socket')
    if sock is not None: sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    clients.add(writer)
    local = is_local(writer)
    if local:
        local_clients.add(writer); local_client_back()
    send_to(writer, {**hello(), 'local': local})
    try:
        while True:
            b0, b1 = await reader.readexactly(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126: n = struct.unpack('>H', await reader.readexactly(2))[0]
            elif n == 127: n = struct.unpack('>Q', await reader.readexactly(8))[0]
            mask = await reader.readexactly(4) if b1 & 0x80 else None
            data = bytearray(await reader.readexactly(n))
            if mask:
                for i in range(n): data[i] ^= mask[i & 3]
            if op == 0x1:
                try: on_client_message(json.loads(data), writer)
                except Exception as e: print('bad message:', e)
            elif op == 0x8:
                writer.write(b'\x88\x00'); break
            elif op == 0x9:
                writer.write(bytes([0x8A, len(data)]) + bytes(data))
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        clients.discard(writer)
        if local:
            local_clients.discard(writer); local_client_gone()
        writer.close()


all_conns = set()   # every open socket, so shutdown can close idle browser "preconnect" sockets too


async def handle_http(reader, writer):
    all_conns.add(writer)
    try:
        await _handle_http(reader, writer)
    finally:
        all_conns.discard(writer)
        writer.close()


async def _handle_http(reader, writer):
    try:
        head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 30)   # drop idle sockets
    except Exception:
        return
    lines = head.decode('latin-1').split('\r\n')
    try: method, target, _ = lines[0].split(' ', 2)
    except ValueError: writer.close(); return
    headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(':') for l in lines[1:] if l)}
    path = target.split('?')[0]
    if path == '/ws' and headers.get('upgrade', '').lower() == 'websocket':
        return await websocket_session(reader, writer, headers.get('sec-websocket-key', ''))
    if path == '/': path = '/index.html'
    f = (PUBLIC / path.lstrip('/')).resolve()
    if PUBLIC in f.parents and f.is_file():
        body = f.read_bytes()
        ctype = mimetypes.guess_type(str(f))[0] or 'application/octet-stream'
        if ctype.startswith('text/'): ctype += '; charset=utf-8'
        writer.write(f'HTTP/1.1 200 OK\r\nContent-Type: {ctype}\r\nContent-Length: {len(body)}\r\n'
                     'Cache-Control: no-cache\r\nConnection: close\r\n\r\n'.encode() + body)
    else:
        writer.write(b'HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\nConnection: close\r\n\r\nNot found')
    await writer.drain()
    writer.close()


def remote_urls():
    """Addresses other devices on the network can open; none when bound to loopback only."""
    if BIND.startswith('127.') or BIND == 'localhost': return []
    return [f'{a}:{HTTP_PORT}' for a in lan_addresses()]


def lan_addresses():
    addrs = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(('10.255.255.255', 1)); addrs.add(s.getsockname()[0]); s.close()
    except Exception: pass
    return [a for a in addrs if not a.startswith('127.')]


async def main():
    if args.demo:
        from mock_mixer import start_mock_mixer
        mock = await start_mock_mixer(0, wiggle=not args.still)
        mixer.port = mock.sockets[0].getsockname()[1]
        desk.port = mock.link_port
        mixer.connect('127.0.0.1')
    else:
        host = args.mixer or config.get('host', '')
        if host: mixer.connect(host)
    connect_desk_link()
    global _stop
    _stop = asyncio.Event()
    url = f'http://localhost:{HTTP_PORT}'
    try:
        server = await asyncio.start_server(handle_http, BIND, HTTP_PORT)
    except OSError as e:
        # Port taken: most likely Qu-SB Remote is already running, so just show it.
        print(f'  Port {HTTP_PORT} is already in use, so Qu-SB Remote is probably already running;')
        print(f'  opening {url}. Use --port to run a second copy.')
        if not args.no_open:
            try: webbrowser.open(url)
            except Exception: pass
        mixer.disconnect(silent=True)
        return
    print(f"\n  Qu-SB Remote running{' (DEMO – simulated mixer)' if args.demo else ''}")
    print(f'  This computer:  {url}')
    if BIND == '0.0.0.0':
        for a in lan_addresses(): print(f'  Phones/tablets: http://{a}:{HTTP_PORT}')
    if mixer.host and not args.demo: print(f'  Mixer:          {mixer.host}:51325')
    print('  Closes automatically when you close the browser window here.' if not args.stay else '  Press Ctrl+C to stop.')
    print(flush=True)
    if not args.no_open:
        try: webbrowser.open(url)
        except Exception: pass
    asyncio.ensure_future(meter_pump())
    try: asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, _stop.set)
    except (NotImplementedError, RuntimeError): pass      # Windows
    try: await _stop.wait()
    finally: rta_stop()                                   # also on Ctrl+C: don't leave a channel soloed
    # Backstop: whatever happens below, the process is gone within 3 s.
    backstop = threading.Timer(3, lambda: os._exit(0)); backstop.daemon = True; backstop.start()
    server.close()
    mixer.disconnect(silent=True)
    desk.disconnect()
    for w in list(all_conns):
        try: w.transport.abort()
        except Exception: pass
    await asyncio.sleep(0.1)


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
