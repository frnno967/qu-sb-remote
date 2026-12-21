#!/usr/bin/env python3
"""Headless Chrome check of the app (stdlib only): load PAGE_URL, run each JS expression in turn,
print its value and any page exceptions, and save a screenshot after each as OUT_PREFIX_N.png.

    python3 server.py --demo --still --no-open --stay --port 8765 &
    python3 headless_check.py http://127.0.0.1:8765/ /tmp/t "openProc(0x2C); procTab='peq'; renderProc(); 1"
"""
import base64, json, os, shutil, socket, struct, subprocess, sys, time, urllib.request
url, out, scripts = sys.argv[1], sys.argv[2], sys.argv[3:]
CHROME = os.environ.get('CHROME') or next((c for c in ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']
    if os.path.exists(c)), None) or next(filter(None, map(shutil.which, ['google-chrome', 'chromium', 'chromium-browser'])), None)
chrome = subprocess.Popen([CHROME, '--headless=new', '--remote-debugging-port=9333',
    '--user-data-dir=' + out + '_prof', '--window-size=1400,1000', '--hide-scrollbars', url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(50):
        try: tabs = json.load(urllib.request.urlopen('http://127.0.0.1:9333/json')); break
        except Exception: time.sleep(0.2)
    ws = [t for t in tabs if t['type'] == 'page'][0]['webSocketDebuggerUrl']
    host, path = ws[5:].split('/', 1); h, p = host.split(':')
    s = socket.create_connection((h, int(p)))
    s.sendall(f'GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n'.encode())
    buf = b''
    while b'\r\n\r\n' not in buf: buf += s.recv(4096)
    buf = buf.split(b'\r\n\r\n', 1)[1]
    def recv_exact(n):
        global buf
        while len(buf) < n: buf += s.recv(65536)
        r, buf = buf[:n], buf[n:]; return r
    def recv():
        b1, b2 = recv_exact(2); n = b2 & 0x7F
        if n == 126: n = struct.unpack('>H', recv_exact(2))[0]
        elif n == 127: n = struct.unpack('>Q', recv_exact(8))[0]
        return json.loads(recv_exact(n))
    mid = [0]
    def call(method, **params):
        mid[0] += 1; data = json.dumps({'id': mid[0], 'method': method, 'params': params}).encode()
        hdr = bytes([0x81]) + (bytes([0x80 | len(data)]) if len(data) < 126 else bytes([0x80 | 126]) + struct.pack('>H', len(data)) if len(data) < 65536 else bytes([0x80 | 127]) + struct.pack('>Q', len(data)))
        s.sendall(hdr + b'\0\0\0\0' + data)
        while True:
            m = recv()
            if m.get('method') == 'Runtime.exceptionThrown': print('EXCEPTION', json.dumps(m['params'])[:400])
            if m.get('method') == 'Runtime.consoleAPICalled': print('CONSOLE', [a.get('value') for a in m['params']['args']])
            if m.get('id') == mid[0]: return m
    call('Runtime.enable'); time.sleep(2.5)
    for i, js in enumerate(scripts):
        r = call('Runtime.evaluate', expression=js, awaitPromise=True, returnByValue=True)
        print(i, json.dumps(r.get('result', {}).get('result', {}).get('value'))[:1500], r.get('result', {}).get('exceptionDetails', {}).get('exception', {}).get('description', '')[:300])
        time.sleep(0.6)
        open(f'{out}_{i}.png', 'wb').write(base64.b64decode(call('Page.captureScreenshot')['result']['data']))
finally:
    chrome.kill()
