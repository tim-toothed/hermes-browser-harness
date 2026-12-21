"""Linux host payload ownership. Never remove shared packages or browser data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HOME = Path(os.environ.get('HERMES_HOME', '/root/.hermes'))
DATA = HOME / 'data/browsered'
MANIFEST = Path('/etc/hermes-browser/install.json')
SYSTEM = Path('/etc/systemd/system')
BIN = Path('/usr/local/libexec/hermes-browsered')
VIEWER = Path('/opt/browserface/runtime')
BASE = ['hermes-browser-idle.timer', 'hermes-browser.target', 'hermes-chrome.service',
        'hermes-browser-idle.service', 'hermes-xvfb.service']
REMOTE = ['hermes-share-broker.service', 'hermes-browser-share.service', 'hermes-browserface.service']
PACKAGES = ['google-chrome-stable', 'xvfb', 'curl', 'ca-certificates']


def files(component):
    if component == 'base':
        yield from (SYSTEM / name for name in BASE)
        yield Path('/etc/tmpfiles.d/hermes-browser.conf')
        for name in ('browser-idle-check', 'browser-profile', 'chrome_preferences.py',
                     'browser-chrome-launch', 'install-browser-extensions', 'browser-install-state'):
            yield BIN / name
    elif component == 'remote':
        yield from (SYSTEM / name for name in REMOTE)
        yield SYSTEM / 'hermes-share-broker.service.d/standalone.conf'
        for name in ('broker.py', 'core.py', 'store.py', 'otp.html', 'matrix-print.otf'):
            yield BIN / 'temporary-share' / name
        for path in VIEWER.rglob('*'):
            if path.is_file() or path.is_symlink():
                yield path
    else:
        raise ValueError(component)


def digest(path):
    if path.parent.resolve() != path.parent:
        raise RuntimeError(f'Linked parent: {path}')
    if path.is_symlink():
        if VIEWER not in path.parents:
            raise RuntimeError(f'Linked payload: {path}')
        return 'link:' + os.readlink(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load():
    if MANIFEST.is_symlink() or MANIFEST.parent.resolve() != MANIFEST.parent:
        raise RuntimeError('Linked inventory')
    data = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {
        'schema': 1, 'home': str(HOME), 'components': {}}
    if data['schema'] != 1 or data['home'] != str(HOME):
        raise RuntimeError('Inventory belongs to another installation')
    return data


def packages():
    result = subprocess.run(['dpkg-query', '-W', '-f=${Package} ${db:Status-Status} ${Version}\n',
                             *PACKAGES], capture_output=True, text=True)
    return {name: version for name, status, version in map(str.split, result.stdout.splitlines())
            if status == 'installed'}


def record(component, before=None):
    data = load()
    data['components'][component] = {
        'units': BASE if component == 'base' else REMOTE,
        'files': {str(p): digest(p) for p in files(component)}}
    if before is not None:
        prior = data.get('dependencies', {})
        data['dependencies'] = {name: {'version': version, 'shared': True,
            'preexisting': prior.get(name, {}).get('preexisting', name in before)}
            for name, version in packages().items()}
    with tempfile.NamedTemporaryFile(dir=MANIFEST.parent, mode='w', delete=False) as out:
        json.dump(data, out, sort_keys=True, indent=2)
    os.replace(out.name, MANIFEST)
    if load() != data:
        raise RuntimeError('Inventory readback failed')


def remove(apply):
    data = load()
    paths, units = [], []
    for component, names in [('remote', REMOTE), ('base', BASE)]:
        if component not in data['components']:
            if any(os.path.lexists(SYSTEM / name) for name in names):
                raise RuntimeError('Untracked services: ' + component)
            continue
        allowed = set(files(component))
        for key, expected in data['components'][component]['files'].items():
            path = Path(key)
            if not os.path.lexists(path):
                continue
            if path not in allowed or digest(path) != expected:
                raise RuntimeError(f'Inspect changed payload: {path}')
            paths.append(path)
        for name in names:
            if (SYSTEM / name) not in paths:
                raise RuntimeError('Incomplete service inventory: ' + name)
            units.append(name)
    print(json.dumps({'apply': apply, 'units': units, 'files': len(paths),
                      'preserve': [str(DATA), '/var/lib/hermes-browser', *PACKAGES]}))
    if not apply or not paths:
        return
    def ctl(*args):
        subprocess.run(['systemctl', *args], check=True)
    for name in ('hermes-share-broker.service', 'hermes-browser-idle.timer'):
        if name in units:
            ctl('disable', '--now', name)
    ctl('stop', *units)
    state = DATA / '.linux-browser-harness-install-state.json'
    if state.exists():
        helper = BIN / 'browser-install-state'
        if helper not in paths:
            raise RuntimeError('Missing restore helper')
        subprocess.run([sys.executable, helper, 'restore', state], check=True)
        state.unlink()
    for path in paths:
        path.unlink()
    ctl('daemon-reload')
    MANIFEST.unlink()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['before', 'record', 'plan', 'remove'])
    parser.add_argument('prior', nargs='?')
    args = parser.parse_args()
    if args.action == 'before':
        load()
        print(json.dumps(packages()))
    elif args.action == 'record':
        record('base', json.loads(args.prior))
    else:
        remove(args.action == 'remove')
