"""Close only Chrome launched for this temporary profile and debugging port."""
import json
from pathlib import Path
from urllib.request import urlopen

import psutil
from websockets.sync.client import connect


def close_chrome(exe, profile, port):
    def owned():
        for p in psutil.process_iter(['exe', 'cmdline']):
            args = p.info['cmdline'] or []
            if (p.info['exe'] and Path(p.info['exe']) == Path(exe)
                    and not any(a.startswith('--type=') for a in args)
                    and f'--remote-debugging-port={port}' in args
                    and any(a.startswith('--user-data-dir=') and Path(a.split('=', 1)[1]) == profile for a in args)):
                yield p

    for p in list(owned()):
        try:
            if any(c.status == 'LISTEN' and c.laddr.port == port for c in p.net_connections('tcp')):
                base = f'http://127.0.0.1:{port}'
                with urlopen(base + '/json/version', timeout=2) as response:
                    ws = json.load(response)['webSocketDebuggerUrl']
                if ws.startswith(f'ws://127.0.0.1:{port}/devtools/browser/'):
                    with connect(ws, open_timeout=2, close_timeout=2) as client:
                        client.send(json.dumps(dict(id=1, method='Browser.close')))
            p.wait(4)
        except psutil.NoSuchProcess:
            continue
        except Exception as exc:
            print('Test Chrome shutdown fallback:', type(exc).__name__)
            if p in list(owned()):
                p.kill()
                p.wait(8)
    if list(owned()):
        raise RuntimeError('Test Chrome still running')
    print('Test Chrome exited:', port)
