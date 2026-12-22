"""Response budgets for the native Harness CLI subprocess only."""
import json
import math
import os
import socket
import time
from pathlib import Path

SLOW = {
    'Page.navigate', 'Page.reload', 'Runtime.evaluate', 'Runtime.callFunctionOn',
    'Input.dispatchKeyEvent', 'Input.dispatchMouseEvent', 'Input.insertText',
}


def _waiting():
    # Separate control channel: never resend the original command.
    endpoint = Path(os.environ['BROWSERED_CONTROL'])
    request = {'meta': 'waiting'}
    if os.name == 'nt':
        state = json.loads(endpoint.read_text(encoding='utf8'))
        request['token'] = state['token']
        conn = socket.create_connection(('127.0.0.1', state['port']), timeout=1)
    else:
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    with conn:
        conn.settimeout(1)
        if os.name != 'nt':
            conn.connect(str(endpoint))
        conn.sendall((json.dumps(request) + '\n').encode())
        with conn.makefile('rb') as stream:
            return json.loads(stream.readline(1024)).get('waiting') is True


class _Response:
    def __init__(self, conn):
        self.conn = conn
        self.sendall = conn.sendall

    def recv(self, size):
        while True:
            try:
                return self.conn.recv(size)
            except TimeoutError:
                if time.monotonic() >= DEADLINE or not _waiting():
                    raise
                self.conn.settimeout(min(self.conn.gettimeout(), max(.01, DEADLINE - time.monotonic())))


def install_capture(helpers, shot, activate):
    import base64
    import uuid

    original = helpers.capture_screenshot
    if original.__module__ != shot.__name__:
        return  # Keep workspace overrides.

    def capture_screenshot(path=None, full=False, max_dim=None):
        if not path:
            root = Path(os.environ.get('BH_AGENT_WORKSPACE') or helpers.ipc._TMP)
            folder = root / 'screenshots' / os.environ['BU_NAME']
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f'{uuid.uuid4().hex}.jpg'
        path = os.fspath(path)
        if not path.lower().endswith(('.jpg', '.jpeg')):
            return original(path, full, max_dim)
        if shot._activation_check(activate)():
            shot._bring_to_front_if_hidden(helpers.cdp, helpers.current_tab)
        result = helpers.cdp('Page.captureScreenshot', format='jpeg', quality=85,
                             captureBeyondViewport=full, _response_timeout=shot.JPEG_DEADLINE_S)
        data = base64.b64decode(result['data'])
        if max_dim:
            import io

            from PIL import Image

            with Image.open(io.BytesIO(data)) as image:
                if max(image.size) > max_dim:
                    image.thumbnail((max_dim, max_dim))
                    image.save(path, quality=85)
                    return path
        Path(path).write_bytes(data)
        return path

    helpers.capture_screenshot = capture_screenshot


def install():
    from browser_harness import helpers

    try:
        slow = float(os.environ.get('BH_IPC_TIMEOUT', '30'))
    except ValueError:
        slow = 30.0
    if not 0 < slow < math.inf:
        slow = 30.0
    original = helpers.ipc.request

    def request(conn, token, req):
        method = req.get('method')
        budget = conn.gettimeout()
        if method in SLOW and budget == helpers.DEFAULT_IPC_RESPONSE_TIMEOUT_SECONDS:
            budget = slow
        elif method == 'Page.captureScreenshot' and budget == 60:
            budget = max(60, slow)
        if method and budget:
            conn.settimeout(min(budget, max(.01, DEADLINE - time.monotonic())))
            conn = _Response(conn)
        return original(conn, token, req)

    helpers.ipc.request = request


if __name__ == '__main__':
    DEADLINE = float(os.environ['BROWSERED_DEADLINE'])
    install()
