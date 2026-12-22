#!/usr/bin/env python3
"""Write test for the ducker over the Qu-Pad protocol: change Depth and Attack, read back, restore.

WRITES TO THE MIXER (two ducker values on one input, put back afterwards). Refuses to start unless that
input's ducker is off and its Ducker/Insert switch is on FX, so the test can't be heard.

  ducker_test.py IP [INPUT]      (input number, default 3)
"""
import select
import socket
import struct
import sys
import time

from qupad_watch import HDR, REC, msg, take

# name: (command id, offset in the input's record, test value)
TESTS = {'Depth 20 dB': (0x0A, 32, 0x9400), 'Attack 119 ms': (0x0B, 24, 0x7626)}


class Desk:
    def __init__(self, ip):
        self.ip, self.buf, self.beat, self.mixer_udp = ip, bytearray(), 0, None
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(('', 0))
        self.tcp = socket.create_connection((ip, 51326), 5)
        self.tcp.sendall(msg(0x00, struct.pack('<H', self.udp.getsockname()[1])))
        self.wait(lambda ty, body: ty == 0x00 and len(body) == 2)

    def wait(self, want, timeout=5):
        """Pump messages until want(type, body); returns that body."""
        end = time.time() + timeout
        while time.time() < end:
            if self.mixer_udp and time.time() - self.beat >= 1:
                self.udp.sendto(msg(0x25), (self.ip, self.mixer_udp))
                self.beat = time.time()
            ready = select.select([self.tcp, self.udp], [], [], 0.1)[0]
            if self.udp in ready:
                self.udp.recv(65536)
            if self.tcp in ready:
                data = self.tcp.recv(65536)
                if not data:
                    raise ConnectionError('mixer closed the connection')
                self.buf += data
            while True:
                m = take(self.buf)
                if m is None:
                    break
                ty, body = (0xF7, m) if m[0] == 0xF7 else (m[1], m[4:])
                if ty == 0x00 and len(body) == 2:
                    self.mixer_udp = struct.unpack('<H', body)[0]
                if want(ty, body):
                    return body
        raise TimeoutError('no answer from the mixer')

    def state(self):
        time.sleep(0.3)
        self.tcp.sendall(msg(0x04, b'\x02\x00'))
        return self.wait(lambda ty, body: ty == 0x06)

    def set(self, param, inp, value):
        self.tcp.sendall(struct.pack('<BBBBBBBH', 0xF7, 0x44, 0x44, param, 0, inp, 0, value))

    def close(self):
        self.tcp.close()
        self.udp.close()


def diff(a, b):
    return [i for i in range(max(len(a), len(b))) if a[i:i + 1] != b[i:i + 1]]


def main():
    ip, inp = sys.argv[1], int(sys.argv[2]) - 1 if len(sys.argv) > 2 else 2
    if not 0 <= inp < 32:
        raise SystemExit('input must be 1-32')
    base = HDR + inp * REC
    desk = Desk(ip)
    before = desk.state()
    if before[base + 34] or before[base + 38]:
        raise SystemExit('refusing: ducker is on, or the switch is on Ducker. Nothing was written.')
    word = lambda d, off: struct.unpack_from('<H', d, base + off)[0]
    ok = True
    try:
        for name, (param, off, value) in TESTS.items():
            orig = word(before, off)
            if orig == value:
                raise SystemExit('%s is already the current value' % name)
            desk.set(param, inp, value)
            now = desk.state()
            other = [i for i in diff(before, now) if i not in (base + off, base + off + 1)]
            good = word(now, off) == value and not other
            ok &= good
            print('%-14s wrote %04x, read back %04x (was %04x), other bytes changed: %s  %s'
                  % (name, value, word(now, off), orig, other or 'none', 'PASS' if good else 'FAIL'))
            desk.set(param, inp, orig)
            back = word(desk.state(), off)
            ok &= back == orig
            print('%-14s restored to %04x  %s' % ('', back, 'PASS' if back == orig else 'FAIL'))
    finally:
        try:
            now = desk.state()
        except OSError:
            desk.close()
            desk = Desk(ip)
            now = desk.state()
        for param, off, _ in TESTS.values():
            if word(now, off) != word(before, off):
                desk.set(param, inp, word(before, off))
        left = diff(before, desk.state())
        print('final state vs before:', 'identical' if not left else 'DIFFERENT at bytes %s' % left)
        desk.close()
    sys.exit(0 if ok and not left else 1)


if __name__ == '__main__':
    main()
