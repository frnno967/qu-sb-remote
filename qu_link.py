#!/usr/bin/env python3
"""Desk channel links on a Qu mixer, over the Qu-Pad protocol (TCP 51326). Standard library only.

The Qu's MIDI protocol has no link command, but Qu-Pad's own protocol does. Worked out from a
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
  UDP: the client sends 7F 25 00 00 to the mixer's UDP port every second, or the mixer closes the
  TCP connection after about 6 s. The mixer streams meters to the client's UDP port; we ignore them.

Command line (for testing):
  qu_link.py [--ip IP]                  show which pairs are linked (read-only)
  qu_link.py [--ip IP] --set 7 on|off   link/unlink the pair starting at input 7
"""
import asyncio
import socket
import struct

PORT = 51326
REC = 192
INPUTS = 32


def msg(ty, payload=b''):
    return bytes([0x7F, ty]) + struct.pack('<H', len(payload)) + payload


def link_cmd(first, on):
    """first: zero-based index of the pair's left input (even)."""
    return msg(0x09, bytes([first, first + 1, 1 if on else 0, 0, 0, 0]) + b'\xff' * 4)


def pairs_from_state(d):
    """Zero-based left inputs of the linked pairs in a 7F 06 state dump."""
    flags = [d[REC + i * REC] == 1 for i in range(INPUTS) if REC + i * REC < len(d)]
    return {i for i in range(0, len(flags) - 1, 2) if flags[i] and flags[i + 1]}


class DeskLink:
    """Keeps a Qu-Pad-style connection open to read and set desk links.

    on_change() is called whenever `pairs` or `connected` changes.
    """

    def __init__(self, on_change=lambda: None):
        self.on_change = on_change
        self.host = ''
        self.port = PORT        # the demo's simulated mixer listens elsewhere
        self.connected = False
        self.pairs = set()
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

    def _set(self, connected, pairs):
        if connected != self.connected or pairs != self.pairs:
            self.connected, self.pairs = connected, pairs
            self.on_change()

    async def _run(self):
        while True:
            udp = None
            try:
                udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)  # meters land here unread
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
            self._set(False, set())
            await asyncio.sleep(3)

    async def _session(self, reader, writer, udp):
        mixer_udp = None
        refresh = None
        loop = asyncio.get_running_loop()

        async def heartbeat():
            tick = 0
            while True:
                tick += 1
                if tick % 30 == 0: request_state()      # re-sync now and then; also proves the link is alive
                if mixer_udp:
                    try: udp.sendto(b'\x7f\x25\x00\x00', (self.host, mixer_udp))
                    except OSError: pass
                await asyncio.sleep(1)

        def request_state():
            nonlocal refresh
            refresh = None
            if not writer.is_closing(): writer.write(msg(0x04, b'\x02\x00'))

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
                elif ty == 0x06:
                    self._set(True, pairs_from_state(payload))
                elif ty == 0x09 and len(payload) >= 3:
                    first_in = payload[1] & ~1
                    self._set(True, (self.pairs | {first_in}) if payload[2] else (self.pairs - {first_in}))
                if ty in (0x09, 0xF7) and refresh is None:
                    # a link changed somewhere (app, desk, Qu-Pad): re-read the state to be sure
                    refresh = loop.call_later(0.5, request_state)
        finally:
            hb.cancel()
            if refresh: refresh.cancel()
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
