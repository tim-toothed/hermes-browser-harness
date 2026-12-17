"""Install the same verified Browserface runtime on both platforms."""
import hashlib
import io
from pathlib import Path
import subprocess
import tarfile
import urllib.request
import zipfile

BUNDLE = Path(__file__).resolve().parent / 'remote-access/browserface.zip'
DIGEST = '636b1e4ffbc9c07261a3d8ef389bcda4fd6d9ea496b0009624bb49deb0f47f42'
NODE = 'node-v22.24.0-linux-x64'
NODE_SHA = 'd97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2'


def unpack(destination):
    data = BUNDLE.read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise RuntimeError('Browserface checksum mismatch')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(destination)


def prepare_linux(destination):
    unpack(destination)
    node = destination / 'node'
    system = Path('/usr/bin/node')
    if system.exists() and int(subprocess.check_output([system, '-p', 'process.versions.node.split(".")[0]'])) >= 20:
        node.symlink_to(system)
    else:
        if subprocess.check_output(['dpkg', '--print-architecture']).strip() != b'amd64':
            raise RuntimeError('Install Node.js 20+ for this architecture')
        url = f'https://nodejs.org/dist/v22.24.0/{NODE}.tar.xz'
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != NODE_SHA:
            raise RuntimeError('Node.js checksum mismatch')
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:xz') as archive:
            for name, target in [('bin/node', node), ('LICENSE', destination / 'NODE-LICENSE')]:
                target.write_bytes(archive.extractfile(f'{NODE}/{name}').read())
        node.chmod(0o755)
    client = destination / 'dist/client/main.js'
    bundle = client.read_text()
    bundle = bundle.replace('${location.host}/ws','${location.host}${location.pathname}ws')
    client.write_text(bundle.replace('"/api/extensions','"./api/extensions'))
    subprocess.run([node, '--check', destination / 'dist/server/cli.js'], check=True)
    destination.chmod(0o755)
