"""以 Chrome DevTools Protocol 操作無頭 Chrome 的最小用戶端（只用 Python 標準函式庫）。

提供真實的滑鼠移動、點擊、滾輪、鍵盤、觸控與截圖，供 run_tests.py 驗證互動行為。
"""
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request


def find_chrome():
    if os.environ.get('CHROME'):
        return os.environ['CHROME']
    for name in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser'):
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError('找不到 Chrome／Chromium；可用環境變數 CHROME 指定執行檔')


def chrome_version():
    try:
        return subprocess.run([find_chrome(), '--version'], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as error:  # pragma: no cover
        return f'unknown ({error})'


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class WebSocket:
    def __init__(self, url):
        hostport, path = url[len('ws://'):].split('/', 1)
        host, port = hostport.split(':')
        self.sock = socket.create_connection((host, int(port)))
        self.sock.settimeout(45)   # 瀏覽器卡住時丟出例外，不要讓整個測試無限期等下去
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f'GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                           f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        buffer = b''
        while b'\r\n\r\n' not in buffer:
            buffer += self.sock.recv(4096)
        if b' 101 ' not in buffer.split(b'\r\n')[0]:
            raise RuntimeError(f'WebSocket 交握失敗：{buffer[:120]!r}')
        self.buffer = buffer.split(b'\r\n\r\n', 1)[1]

    def _read(self, size):
        while len(self.buffer) < size:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise EOFError
            self.buffer += chunk
        out, self.buffer = self.buffer[:size], self.buffer[size:]
        return out

    def send(self, text):
        data = text.encode()
        head = bytes([0x81])
        if len(data) < 126:
            head += bytes([0x80 | len(data)])
        elif len(data) < 65536:
            head += bytes([0x80 | 126]) + struct.pack('>H', len(data))
        else:
            head += bytes([0x80 | 127]) + struct.pack('>Q', len(data))
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        out = b''
        while True:
            first, second = self._read(2)
            size = second & 0x7f
            if size == 126:
                size = struct.unpack('>H', self._read(2))[0]
            elif size == 127:
                size = struct.unpack('>Q', self._read(8))[0]
            payload = self._read(size)
            opcode = first & 0x0f
            if opcode == 9:
                continue
            if opcode == 8:
                raise EOFError
            out += payload
            if first & 0x80:
                return out.decode()


class Browser:
    """一個 Chrome 分頁，預設無頭。mouse=True 時回報具備滑鼠（hover / fine pointer），mobile=True 時模擬觸控手機。

    headless=False 會在桌面上開一個看得見的視窗（使用顯示卡），用來量測效能。
    """

    def __init__(self, shots_dir, width=1440, height=900, mobile=False, reduced=False, mouse=True, headless=True, gpu=False, flags=()):
        self.shots_dir = shots_dir
        self.profile = tempfile.mkdtemp(prefix='yam-cdp-')
        port = free_port()
        args = [find_chrome(), '--no-sandbox', f'--remote-debugging-port={port}', f'--user-data-dir={self.profile}']
        if headless:
            # gpu=True：無頭但仍使用顯示卡繪製，量測效能時不必在桌面上開視窗。
            args += ['--headless=new', '--hide-scrollbars', f'--window-size={width},{height}'] + (['--enable-gpu', '--ignore-gpu-blocklist'] if gpu else ['--disable-gpu'])
        else:
            # 視窗被其他視窗蓋住時 Chrome 會降低繪製頻率，量出來的影格數會失真。
            args += ['--no-first-run', '--no-default-browser-check', '--disable-backgrounding-occluded-windows',
                     '--disable-renderer-backgrounding', '--disable-background-timer-throttling', f'--window-size={width},{height + 90}']
        if headless and mouse and not mobile:
            # 無頭環境沒有輸入裝置，預設回報「不能 hover」；這裡明確宣告有滑鼠。
            args.append('--blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4')
        self.proc = subprocess.Popen(args + list(flags) + ['about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        page = None
        for _ in range(80):
            try:
                tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json'))
                page = [tab for tab in tabs if tab['type'] == 'page'][0]
                break
            except Exception:
                time.sleep(.25)
        if not page:
            raise RuntimeError('Chrome 沒有啟動')
        self.ws = WebSocket(page['webSocketDebuggerUrl'])
        self.counter = 0
        self.events = []
        for domain in ('Page', 'Runtime', 'Log', 'DOM', 'Accessibility'):
            self.cmd(domain + '.enable')
        if headless:
            self.cmd('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=mobile)
        if mobile:
            self.cmd('Emulation.setTouchEmulationEnabled', enabled=True)
        if reduced:
            self.cmd('Emulation.setEmulatedMedia', features=[{'name': 'prefers-reduced-motion', 'value': 'reduce'}])

    def cmd(self, method, **params):
        self.counter += 1
        self.ws.send(json.dumps({'id': self.counter, 'method': method, 'params': params}))
        while True:
            message = json.loads(self.ws.recv())
            if message.get('id') == self.counter:
                if 'error' in message:
                    raise RuntimeError(f'{method}: {message["error"]}')
                return message.get('result', {})
            self.events.append(message)

    def goto(self, url, wait=1.2):
        self.events.clear()
        self.cmd('Page.navigate', url=url)
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                if self.js('document.readyState') == 'complete':
                    break
            except RuntimeError:
                pass
            time.sleep(.1)
        time.sleep(wait)

    def js(self, expression):
        result = self.cmd('Runtime.evaluate', expression=expression, returnByValue=True, awaitPromise=True)
        if 'exceptionDetails' in result:
            details = result['exceptionDetails']
            raise RuntimeError(details.get('exception', {}).get('description', str(details)))
        return result['result'].get('value')

    def wait_for(self, expression, timeout=6.0, interval=.15):
        """輪詢到運算式為真；回傳最後的值（逾時則回傳最後一次的假值）。"""
        deadline = time.time() + timeout
        value = None
        while time.time() < deadline:
            value = self.js(expression)
            if value:
                return value
            time.sleep(interval)
        return value

    def errors(self):
        """頁面拋出的例外、console.error，以及資源載入失敗。"""
        found = []
        for event in self.events:
            method = event.get('method')
            if method == 'Runtime.exceptionThrown':
                details = event['params']['exceptionDetails']
                found.append(details.get('exception', {}).get('description', details.get('text')))
            elif method == 'Runtime.consoleAPICalled' and event['params']['type'] == 'error':
                found.append('console.error: ' + ' '.join(str(arg.get('value', arg.get('description'))) for arg in event['params']['args']))
            elif method == 'Log.entryAdded' and event['params']['entry'].get('level') == 'error':
                entry = event['params']['entry']
                found.append(f'{entry.get("text")} {entry.get("url", "")}'.strip())
        return found

    def move(self, x, y, start=None, steps=8):
        if start:
            for step in range(1, steps + 1):
                self.cmd('Input.dispatchMouseEvent', type='mouseMoved',
                         x=start[0] + (x - start[0]) * step / steps, y=start[1] + (y - start[1]) * step / steps)
                time.sleep(.02)
        else:
            self.cmd('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y)

    def click(self, x, y):
        self.move(x, y)
        self.cmd('Input.dispatchMouseEvent', type='mousePressed', x=x, y=y, button='left', clickCount=1)
        self.cmd('Input.dispatchMouseEvent', type='mouseReleased', x=x, y=y, button='left', clickCount=1)

    def tap(self, x, y):
        self.cmd('Input.dispatchTouchEvent', type='touchStart', touchPoints=[{'x': x, 'y': y}])
        self.cmd('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])

    def key(self, key, code=None, text=None, modifiers=0):
        params = dict(key=key, code=code or key, modifiers=modifiers)
        virtual = {'Enter': 13, 'Escape': 27, 'Tab': 9, 'ArrowLeft': 37, 'ArrowRight': 39, ' ': 32}.get(key)
        if virtual:
            params['windowsVirtualKeyCode'] = virtual
        down = dict(params)
        if text:
            down['text'] = text
        self.cmd('Input.dispatchKeyEvent', type='keyDown', **down)
        self.cmd('Input.dispatchKeyEvent', type='keyUp', **params)

    def type(self, text):
        self.cmd('Input.insertText', text=text)

    def wheel(self, delta_y, x=700, y=450):
        self.cmd('Input.dispatchMouseEvent', type='mouseWheel', x=x, y=y, deltaX=0, deltaY=delta_y)

    def scroll(self, y, wait=.5):
        self.js(f'window.scrollTo({{top:{y},behavior:"instant"}})')
        time.sleep(wait)

    def scroll_to(self, selector, offset=140, wait=1.2):
        top = self.js(f'document.querySelector({json.dumps(selector)}).getBoundingClientRect().top + scrollY')
        self.scroll(max(0, top - offset), wait)

    def center(self, selector):
        return self.js('(()=>{const r=document.querySelector(%s).getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2,r.width,r.height]})()' % json.dumps(selector))

    def ax_name(self, selector):
        """無障礙樹上的名稱（螢幕報讀軟體會唸出的內容）。"""
        root = self.cmd('DOM.getDocument', depth=0)['root']['nodeId']
        node = self.cmd('DOM.querySelector', nodeId=root, selector=selector)['nodeId']
        nodes = self.cmd('Accessibility.getPartialAXTree', nodeId=node, fetchRelatives=False)['nodes']
        return nodes[0].get('name', {}).get('value', '') if nodes else ''

    def shot(self, name):
        data = base64.b64decode(self.cmd('Page.captureScreenshot', format='png')['data'])
        os.makedirs(self.shots_dir, exist_ok=True)
        path = os.path.join(self.shots_dir, name + '.png')
        with open(path, 'wb') as handle:
            handle.write(data)
        try:
            from PIL import Image
            image = Image.open(path).convert('RGB')
            if image.width > 1200:
                image = image.resize((1200, round(image.height * 1200 / image.width)))
            image.save(os.path.join(self.shots_dir, name + '.jpg'), quality=74)
            os.remove(path)
            return name + '.jpg'
        except ImportError:
            return name + '.png'

    def shot_full(self, name, max_width=720):
        """整頁截圖（超出視窗的部分也拍），縮小後存成 JPEG，供各寬度版面的總覽使用。"""
        width, height = self.js('[document.documentElement.scrollWidth, Math.min(document.documentElement.scrollHeight, 14000)]')
        data = base64.b64decode(self.cmd('Page.captureScreenshot', format='png', captureBeyondViewport=True,
                                         clip={'x': 0, 'y': 0, 'width': width, 'height': height, 'scale': 1})['data'])
        os.makedirs(self.shots_dir, exist_ok=True)
        path = os.path.join(self.shots_dir, name + '.png')
        with open(path, 'wb') as handle:
            handle.write(data)
        try:
            from PIL import Image
            image = Image.open(path).convert('RGB')
            if image.width > max_width:
                image = image.resize((max_width, round(image.height * max_width / image.width)), Image.LANCZOS)
            image.save(os.path.join(self.shots_dir, name + '.jpg'), quality=78)
            os.remove(path)
            return name + '.jpg'
        except ImportError:
            return name + '.png'

    def close(self):
        try:
            self.cmd('Browser.close')
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
        shutil.rmtree(self.profile, ignore_errors=True)
