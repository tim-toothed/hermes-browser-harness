"""Optional Windows viewer provisioning. No network provisioning."""
from viewer_bundle import DIGEST, unpack
import json
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parent
PIN = DIGEST


def configure(home, args):
    root = home / 'browsered-remote'
    config = root / 'settings.json'
    node = shutil.which('node.exe')
    if not node or int(subprocess.check_output([node,'-p','process.versions.node.split(".")[0]'])) < 20:
        raise RuntimeError('Optional Remote Access requires Node.js 20+')
    if args.check_only:
        return
    root.mkdir(parents=True, exist_ok=True)
    viewer = root / PIN
    if not viewer.exists():
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            src = Path(tmp) / 'viewer'
            unpack(src)
            src.rename(viewer)
    # Gate the pinned bridge itself: no second, unauthenticated upstream port.
    server = viewer / 'dist/server'
    bridge = (server / 'bridge.js').read_text(encoding='utf8')
    for anchor, replacement in [
        ('createServer((req, res) => {','createServer((req, res) => {\n        if (!gate.http(req,res)) return;'),
        ('server: httpServer, path: "/ws"','server: httpServer, path: "/ws", verifyClient: gate.socket'),
    ]:
        if bridge.count(anchor) != 1:
            raise RuntimeError('Unexpected Browserface build; refusing unprotected viewer')
        bridge = bridge.replace(anchor, replacement)
    (server / 'protected.js').write_text('import { gate } from "./gate.mjs";\n'+bridge, encoding='utf8')
    shutil.copyfile(ROOT/'remote-access/windows/gate.mjs',server/'gate.mjs')
    shutil.copyfile(ROOT/'remote-access/payload/otp.html',server/'otp.html')
    subprocess.run([node,'--check',str(server/'gate.mjs')],check=True)
    temp = config.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(node=node, viewer=PIN)))
    temp.replace(config)
    print('Browserface installed; see browser.harness.remote_access in config.yaml')
