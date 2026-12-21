"""Find Qu mixers on the local network (stdlib only).

Two methods run together:
  1. UDP broadcast "QU Find" to port 51320 (what Qu-Pad does); any reply marks a mixer.
  2. A quick TCP sweep of each local /24 for port 51325 (MIDI over TCP). Each open port is
     asked for "Get System State", and the reply gives the model and firmware.
"""
import asyncio
import ipaddress
import json
import socket
import subprocess

from qu_protocol import SYSEX_PREFIX, MODELS

UDP_PORT = 51320
TCP_PORT = 51325
QU_DEFAULT_IP = '192.168.1.70'   # factory default IP of Qu mixers


def local_networks():
    """Return the IPv4 interfaces (address + prefix) of this computer, excluding loopback."""
    nets = []
    try:  # Linux (Ubuntu): iproute2 gives every interface with its prefix
        out = subprocess.run(['ip', '-j', '-4', 'addr'], capture_output=True, text=True, timeout=2).stdout
        for iface in json.loads(out or '[]'):
            for a in iface.get('addr_info', []):
                if a.get('family') == 'inet' and not a['local'].startswith('127.'):
                    nets.append(ipaddress.IPv4Interface(f"{a['local']}/{a['prefixlen']}"))
    except Exception:
        pass
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1)); ips.add(s.getsockname()[0]); s.close()
    except Exception:
        pass
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except Exception:
        pass
    known = {str(n.ip) for n in nets}
    for ip in ips:
        if not ip.startswith('127.') and ip not in known:
            nets.append(ipaddress.IPv4Interface(ip + '/24'))   # prefix unknown: assume /24
    return nets


def scan_targets(nets):
    """Hosts to sweep: each interface's /24 (or smaller subnet), plus the Qu default IP."""
    own = {str(n.ip) for n in nets}
    hosts = []
    for n in nets:
        if n.ip.is_link_local:
            continue
        net = n.network if n.network.prefixlen >= 24 else ipaddress.IPv4Network(f'{n.ip}/24', strict=False)
        hosts += [str(h) for h in net.hosts() if str(h) not in own]
    hosts.append(QU_DEFAULT_IP)
    return list(dict.fromkeys(hosts))


def parse_state_reply(buf):
    """Find a 'System State' reply (SysEx cmd 0x11) in a byte buffer."""
    pre = bytes(SYSEX_PREFIX)
    i = buf.find(pre)
    while i >= 0:
        if len(buf) >= i + 14 and buf[i + 9] == 0x11:
            box, major, minor = buf[i + 10], buf[i + 11], buf[i + 12]
            return {'model': MODELS.get(box, f'Qu (id {box})'), 'firmware': f'{major}.{minor}'}
        i = buf.find(pre, i + 1)
    return None


async def tcp_identify(host, connect_timeout=0.6, reply_timeout=1.5):
    """Return a mixer record if host has port 51325 open, else None."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, TCP_PORT), connect_timeout)
    except Exception:
        return None
    rec = {'host': host, 'model': None, 'firmware': None, 'name': None, 'via': 'tcp'}
    loop = asyncio.get_running_loop()
    try:
        writer.write(bytes([0xFE] + SYSEX_PREFIX + [0x7F, 0x10, 0x01, 0xF7]))
        buf, end = b'', loop.time() + reply_timeout
        while loop.time() < end:
            data = await asyncio.wait_for(reader.read(65536), max(0.05, end - loop.time()))
            if not data:
                break
            buf += data
            info = parse_state_reply(buf)
            if info:
                rec.update(info); break
    except Exception:
        pass
    finally:
        writer.close()
    return rec


class _Udp(asyncio.DatagramProtocol):
    def __init__(self, on_reply): self.on_reply = on_reply
    def datagram_received(self, data, addr): self.on_reply(data, addr[0])
    def error_received(self, exc): pass


async def discover(on_found=None, skip_hosts=(), seconds=2.5, nets=None):
    """Scan the network. Calls on_found(record) as mixers appear; returns the list when done."""
    nets = nets if nets is not None else local_networks()
    own = {str(n.ip) for n in nets} | {str(n.ip) for n in local_networks()}
    found = {}
    skip = set(skip_hosts)

    def report(rec):
        prev = found.get(rec['host'], {})
        merged = {**prev, **{k: v for k, v in rec.items() if v is not None}}
        if prev.get('via') and prev['via'] != rec.get('via'):
            merged['via'] = 'udp+tcp'
        found[rec['host']] = merged
        if on_found: on_found(merged)

    # 1. UDP broadcast
    udp_hosts = []
    def on_udp(data, ip):
        if ip in own or data.startswith(b'QU Find'):
            return
        name = ''.join(chr(b) for b in data if 32 <= b < 127).strip() or None
        udp_hosts.append(ip)
        report({'host': ip, 'name': name, 'via': 'udp', 'udp_raw': data.hex()})

    loop = asyncio.get_running_loop()
    transport = None
    try:
        transport, _ = await loop.create_datagram_endpoint(lambda: _Udp(on_udp), local_addr=('0.0.0.0', 0), allow_broadcast=True)
    except Exception:
        pass

    async def udp_task():
        if not transport:
            return
        targets = {'255.255.255.255'} | {str(n.network.broadcast_address) for n in nets if n.network.prefixlen < 32}
        for _ in range(3):
            for t in targets:
                for msg in (b'QU Find', b'QU Find\x00'):
                    try: transport.sendto(msg, (t, UDP_PORT))
                    except Exception: pass
            await asyncio.sleep(seconds / 3)

    # 2. TCP sweep
    sem = asyncio.Semaphore(64)
    async def probe(host):
        if host in skip:
            return
        async with sem:
            rec = await tcp_identify(host)
        if rec:
            report(rec)

    await asyncio.gather(udp_task(), *(probe(h) for h in scan_targets(nets)))
    # confirm UDP-only finds that the sweep didn't cover (e.g. other subnets)
    extra = [h for h in udp_hosts if not found[h].get('model') and h not in skip]
    await asyncio.gather(*(probe(h) for h in dict.fromkeys(extra)))
    if transport:
        transport.close()
    return list(found.values())


if __name__ == '__main__':
    async def _main():
        print('Networks:', ', '.join(str(n) for n in local_networks()) or 'none')
        print('Scanning…')
        res = await discover(lambda r: print('  found', r))
        print(f'Done: {len(res)} found.')
    asyncio.run(_main())
