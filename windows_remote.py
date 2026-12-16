"""Optional Windows viewer provisioning. No network provisioning."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
PIN = '479c79fb8475fcece67181d63462c2dd1ae28346'


def configure(home, args):
    root = home / 'browsered-remote'
    config = root / 'settings.json'
    node, npm = shutil.which('node.exe'), shutil.which('npm.cmd')
    if not node or not npm or int(subprocess.check_output([node,'-p','process.versions.node.split(".")[0]'])) < 20:
        raise RuntimeError('Optional Remote Access requires Node.js 20+ and npm')
    if args.check_only:
        return
    root.mkdir(parents=True, exist_ok=True)
    viewer = root / PIN
    if not viewer.exists():
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            archive = Path(tmp) / 'source.zip'
            with urllib.request.urlopen(f'https://codeload.github.com/tim-toothed/browserface/zip/{PIN}',timeout=60) as response, archive.open('wb') as out:
                shutil.copyfileobj(response, out)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != 'cb87ef82bfe93478053efa2c2e42415588134aea848f8ddc13272142d6fd8666':
                raise RuntimeError('Browserface source checksum mismatch')
            with zipfile.ZipFile(archive) as z:
                z.extractall(tmp)
            src = Path(tmp) / ('browserface-' + PIN)
            for command in (['ci','--include=dev','--no-fund'], ['run','build']):
                subprocess.run([npm,*command],cwd=src,check=True,timeout=240)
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
