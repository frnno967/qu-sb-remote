#!/usr/bin/env python3
"""Watch a Qu mixer over the Qu-Pad protocol (TCP 51326) and log what changes. Read-only.

Only sends the hello, the UDP heartbeat and full-state requests (7F 04 02 00); never a setting.
Logs every message the mixer sends, and every byte that differs between successive state dumps.
Change one control at a time in Qu-Pad while this runs.

  qupad_watch.py IP OUT.log [SECONDS] [--port N] [--every S] [--window N]

Writes OUT.log, OUT.log.first.bin and OUT.log.last.bin (state dumps). Stop early: touch OUT.log.stop
With --window (a macOS window number, e.g. QuickTime mirroring the iPad), it also screenshots that window
into OUT.log.shots/ each time the settings come to rest, and logs the file name as SHOT.
"""
import argparse
import os
import select
import socket
import struct
import subprocess
import time

HDR = REC = 192


def msg(ty, payload=b''):
    return bytes([0x7F, ty]) + struct.pack('<H', len(payload)) + payload


def where(off):
    return 'hdr+%d' % off if off < HDR else 'rec%d+%d' % divmod(off - HDR, REC)


def take(buf):
    """Remove one whole message from buf; None if it isn't all there yet."""
    if not buf:
        return None
    if buf[0] == 0xF7:
        n = 9
    elif buf[0] == 0x7F:
        if len(buf) < 4:
            return None
        n = 4 + struct.unpack_from('<H', buf, 2)[0]
    else:
        raise SystemExit('unexpected byte from mixer: %02x' % buf[0])
    if len(buf) < n:
        return None
    m = bytes(buf[:n])
    del buf[:n]
    return m


def main():
    ap = argparse.ArgumentParser(description='Log Qu-Pad protocol changes (read-only)')
    ap.add_argument('ip')
    ap.add_argument('out')
    ap.add_argument('seconds', nargs='?', type=float, default=600)
    ap.add_argument('--port', type=int, default=51326)
    ap.add_argument('--every', type=float, default=1.0, help='seconds between state requests')
    ap.add_argument('--window', help='window number to screenshot after each change')
    a = ap.parse_args()
    if a.window:
        os.makedirs(a.out + '.shots', exist_ok=True)

    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(('', 0))
    tcp = socket.create_connection((a.ip, a.port), 5)
    tcp.sendall(msg(0x00, struct.pack('<H', udp.getsockname()[1])))

    t0 = time.time()
    beat = ask = 0.0
    mixer_udp = state = None
    buf = bytearray()
    dumps = 0
    moved = False       # settings changed since the last screenshot
    log = open(a.out, 'w')

    def say(s):
        line = '%s %8.3f %s' % (time.strftime('%H:%M:%S'), time.time() - t0, s)
        print(line, flush=True)
        log.write(line + '\n')
        log.flush()

    try:
        while time.time() - t0 < a.seconds and not os.path.exists(a.out + '.stop'):
            now = time.time()
            if mixer_udp and now - beat >= 1:
                udp.sendto(msg(0x25), (a.ip, mixer_udp))
                beat = now
            if mixer_udp and now - ask >= a.every:
                tcp.sendall(msg(0x04, b'\x02\x00'))
                ask = now
            ready = select.select([tcp, udp], [], [], 0.1)[0]
            if udp in ready:
                udp.recv(65536)     # meters
            if tcp not in ready:
                continue
            data = tcp.recv(65536)
            if not data:
                say('mixer closed the connection')
                break
            buf += data
            while True:
                m = take(buf)
                if m is None:
                    break
                ty, body = (0xF7, b'') if m[0] == 0xF7 else (m[1], m[4:])
                if ty == 0x00 and len(body) == 2:
                    mixer_udp = struct.unpack('<H', body)[0]
                    say('hello, mixer UDP port %d' % mixer_udp)
                elif ty == 0x06:
                    dumps += 1
                    if state is None:
                        say('first state dump, %d bytes' % len(body))
                        open(a.out + '.first.bin', 'wb').write(body)
                    elif len(body) != len(state):
                        say('state dump size changed: %d -> %d' % (len(state), len(body)))
                    else:
                        d = [i for i in range(len(body)) if body[i] != state[i]]
                        if d:
                            moved = True
                        elif moved and a.window:    # at rest: this dump matches what's on screen
                            moved = False
                            name = 'shot_%08.2f.png' % (time.time() - t0)
                            subprocess.Popen(['screencapture', '-x', '-o', '-l', a.window,
                                              os.path.join(a.out + '.shots', name)])
                            say('SHOT  ' + name)
                        if len(d) > 64:
                            say('STATE %d bytes changed, first 64:' % len(d))
                        for i in d[:64]:
                            say('STATE %5d %-10s %02x -> %02x' % (i, where(i), state[i], body[i]))
                    state = body
                else:
                    say('MSG   ' + (m[:96].hex(' ') + (' ... (%d bytes)' % len(m) if len(m) > 96 else '')))
    except KeyboardInterrupt:
        pass
    finally:
        tcp.close()
        udp.close()
        if state is not None:
            open(a.out + '.last.bin', 'wb').write(state)
        say('done, %d state dumps' % dumps)
        log.close()


if __name__ == '__main__':
    main()
