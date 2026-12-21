"""Offline migration of an installer-owned Linux Chrome home. Run as root."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get('HERMES_HOME', '/root/.hermes'))
SKILL = HOME / 'skills/browser-harness'
REG = SKILL / 'browser-profiles.json'
OLD = Path('/var/lib/procvetaev-browser')
NEW = Path('/var/lib/hermes-browser')
BACK = HOME / 'backups/browsered-linux-transition'
PROFILE = runpy.run_path(str(ROOT / 'linux/scripts/browser-profile'))
STATE = PROFILE['STATE']
SOURCE_STATE = Path('/run') / OLD.name / STATE.name


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args):
    subprocess.run(args, check=True)


def plan():
    require((SKILL / '.linux-browser-harness-owned').is_file(), 'Missing installer marker')
    require(OLD.is_dir() and OLD.resolve() == OLD, 'Invalid old service home')
    require(not os.path.lexists(NEW), 'Destination already exists; refusing merge')
    require(not os.path.lexists(BACK), 'Previous migration exists; inspect before retry')
    require(not any(p.is_symlink() for p in (SKILL, REG, HOME/'config.yaml', HOME/'backups')), 'Linked metadata')
    require(not (HOME/'data/browsered').exists(), 'Destination metadata exists')
    require(not STATE.exists(), 'Existing selected profile')
    require((HOME/'config.yaml').is_file(), 'Missing Hermes config')
    require(OLD.stat().st_uid == pwd.getpwnam(OLD.name).pw_uid, 'Unexpected source owner')
    data = json.loads(REG.read_text())
    for item in data['profiles'].values():
        path = Path(item['user_data_dir'])
        require(path.is_dir() and path.resolve() == path and OLD in path.parents, 'Missing or external profile')
        item['user_data_dir'] = str(NEW / path.relative_to(OLD))
    data = PROFILE['normalize_registry'](data)
    selected = data['default']
    if SOURCE_STATE.exists():
        state = json.loads(SOURCE_STATE.read_text())
        selected = state['profile_id']
        require(str(OLD / Path(data['profiles'][selected]['user_data_dir']).relative_to(NEW)) == state['user_data_dir'], 'Selected profile path changed')
        require(selected in data['profiles'], 'Unknown selected profile')
    flags = OLD/'chrome-args.json'
    if flags.exists():
        require(not flags.is_symlink() and str(OLD) not in flags.read_text(), 'Review flags before migration')
    require(not list(Path('/etc/systemd/system').glob('*chrome.service.d/*.conf')), 'Review custom Chrome drop-ins')
    print('Profiles:', len(data['profiles']), 'default:', data['default'], 'selected:', selected,
          'copy:', OLD, '->', NEW, 'backup:', BACK, flush=True)
    return data, selected


def offline():
    require(not PROFILE['process_profiles']() and not PROFILE['cdp_ready'](), 'Stop Chrome before migration')
    for p in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            args = p.read_bytes().split(b'\0')
        except FileNotFoundError:
            continue
        require(not any(x.startswith(b'--user-data-dir=' + bytes(root)) for root in (OLD, NEW) for x in args), 'Profile is open')


def stage(data, selected):
    offline()
    user = pwd.getpwnam(NEW.name)
    require(user.pw_uid != 0 and user.pw_dir == str(NEW), 'Unexpected service account')
    BACK.mkdir(parents=True, mode=0o700)
    shutil.copytree(SKILL, BACK/'registry', symlinks=True)
    shutil.copy2(HOME/'config.yaml', BACK/'config.yaml')
    try:
        copy_home(user)
    except BaseException:
        BACK.rename(BACK.with_name(BACK.name + '.interrupted-' + str(time.time_ns())))
        raise
    PROFILE['write_registry'](data)
    PROFILE['write_state'](selected, data['profiles'][selected])
    require(PROFILE['load_registry']() == data, 'Registry readback failed')
    print('Staged. Original Chrome home retained.')


def copy_home(user):
    with tempfile.TemporaryDirectory(dir=NEW.parent) as temp:
        copy = Path(temp)/'home'
        run('cp', '-a', '--reflink=auto', '--', OLD, copy)
        from itertools import chain
        for path in chain([copy], copy.rglob('*')):
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                # Process-local sockets and locks cannot follow the copied home.
                if path.name in {'SingletonSocket', 'SingletonCookie', 'SingletonLock'} or (
                    path.parent == copy/'.config/pulse' and path.name.endswith('-runtime')
                    and os.readlink(path).startswith('/tmp/pulse-')
                ):
                    path.unlink()
                    continue
                require(not os.path.isabs(os.readlink(path)), 'Absolute link needs review')
                require(path.resolve().is_relative_to(copy), 'External link in Chrome home; review offline')
            else:
                require(stat.S_ISREG(mode) or stat.S_ISDIR(mode), 'Unexpected special file')
                os.chmod(path, stat.S_IMODE(mode) & 0o700)
            os.chown(path, user.pw_uid, user.pw_gid, follow_symlinks=False)
        offline()
        (BACK/'inode').write_text(str(copy.stat().st_ino))
        require(not os.path.lexists(NEW), 'Destination appeared')
        copy.rename(NEW)



def rollback():
    offline()
    require(not NEW.is_symlink() and str(NEW.stat().st_ino) == (BACK/'inode').read_text(), 'Destination changed')
    require(OLD.is_dir() and (BACK/'registry').is_dir(), 'Missing original')
    if SKILL.exists():
        SKILL.rename(BACK/'failed-policy')
    if (HOME/'data/browsered').exists():
        (HOME/'data/browsered').rename(BACK/'failed-data')
    shutil.copytree(BACK/'registry', SKILL, symlinks=True)
    shutil.copy2(BACK/'config.yaml', HOME/'config.yaml')
    STATE.unlink(missing_ok=True)
    NEW.rename(NEW.with_name(NEW.name + '.failed-' + str(time.time_ns())))
    BACK.rename(BACK.with_name(BACK.name + '.rolled-back-' + str(time.time_ns())))
    print('Restored prior configuration; copied home quarantined.')


UNITS = ('procvetaev-browser-idle.timer', 'procvetaev-share-broker.service')
TARGET = 'procvetaev-browser.target'
JOURNAL = HOME / 'backups/browsered-transition-units.json'


def active(name):
    result = subprocess.run(['systemctl', 'is-active', name], capture_output=True, text=True)
    require(result.stdout.strip() in ('active', 'inactive', 'failed', 'unknown'), 'Cannot determine state of ' + name)
    return result.returncode == 0


SYSTEM = Path('/etc/systemd/system')
RETIRED = BACK / 'units'
LEGACY = {TARGET, *UNITS, *('procvetaev-' + s + '.service' for s in (
    'browser-idle', 'browser-share', 'chrome', 'xvfb', 'x11vnc', 'novnc',
    'openbox', 'websockify', 'pulseaudio', 'browserface'))}


def retire_units():
    candidates = []
    for name in sorted(LEGACY):
        path = SYSTEM / name
        if not os.path.lexists(path):
            continue
        require(path.is_file() and not path.is_symlink() and not active(name),
                'Inspect active or linked service: ' + name)
        status = subprocess.run(['systemctl', 'is-enabled', name], capture_output=True, text=True)
        require(status.stdout.strip() in ('disabled', 'static', 'indirect'), 'Inspect ' + name)
        candidates.append(path)
        drop = SYSTEM / (name + '.d')
        if os.path.lexists(drop):
            require(drop.is_dir() and not drop.is_symlink(), 'Linked drop-in directory')
            candidates.append(drop)
    RETIRED.mkdir(mode=0o700)
    for path in candidates:
        shutil.move(str(path), RETIRED / path.name)
    run('systemctl', 'daemon-reload')


def restore_services():
    require(HOME == Path('/root/.hermes'), 'Unexpected Hermes home')
    saved = json.loads(JOURNAL.read_text())
    require(set(saved) == {*UNITS, TARGET}, 'Invalid unit journal')
    if (BACK/'inode').exists() and NEW.exists():
        for unit in ('hermes-browser-idle.timer', 'hermes-browser.target'):
            if active(unit):
                run('systemctl', 'stop', unit)
        if Path('/etc/systemd/system/hermes-browser-idle.timer').exists():
            run('systemctl','disable','hermes-browser-idle.timer')
        if RETIRED.exists():
            for path in RETIRED.iterdir():
                require(path.name.removesuffix('.d') in LEGACY and not os.path.lexists(SYSTEM/path.name),
                        'Conflicting legacy unit: ' + path.name)
                shutil.move(str(path), SYSTEM / path.name)
        inventory = Path('/etc/hermes-browser/install.json')
        if inventory.exists():
            shutil.move(str(inventory), BACK/'failed-install.json')
        rollback()
        # Preflight excluded every destination unit before this transaction.
        for source in (ROOT / 'linux/systemd').glob('hermes-*'):
            target = Path('/etc/systemd/system') / source.name
            if (not target.is_symlink() and target.is_file()
                    and target.read_bytes() == source.read_bytes() and not active(source.name)):
                target.unlink()
        run('systemctl', 'daemon-reload')
    for unit in UNITS:
        if saved[unit]['enabled']:
            run('systemctl', 'enable', unit)
    for unit in (TARGET, *UNITS):
        if saved[unit]['active']:
            run('systemctl', 'start', unit)
    JOURNAL.rename(JOURNAL.with_suffix('.restored-' + str(time.time_ns())))


def transition():
    require(HOME == Path('/root/.hermes'), 'Only the default Linux service home is supported')
    require(not Path('/etc/hermes-browser/install.json').exists(), 'Existing host inventory')
    require(not JOURNAL.exists(), 'Pending migration; inspect journal first')
    plan()
    require(not any(active(u) for u in ('procvetaev-browser-share.service', 'procvetaev-x11vnc.service', 'hermes-browser.target')), 'Active share or destination')
    require(not any(os.path.lexists(Path('/etc/systemd/system') / unit.name) for unit in (ROOT/'linux/systemd').glob('hermes-*')), 'Existing Browsered units')
    # Verify native preload and cron in a fresh Hermes process before stopping Chrome.
    run(sys.executable, ROOT/'installer/check_native_skills.py')
    plugins = subprocess.check_output(['hermes','plugins','list','--plain','--no-bundled'], text=True)
    enabled = {row.split()[-1] for row in plugins.splitlines() if row.split() and row.split()[0] == 'enabled'}
    require('browsered' in enabled and 'browser-harness' not in enabled, 'Switch plugin IDs first')
    saved = {TARGET: {'active': active(TARGET)}}
    for unit in UNITS:
        enabled = subprocess.run(['systemctl','is-enabled',unit], capture_output=True, text=True).stdout.strip()
        require(enabled in ('enabled','disabled'), 'Inspect legacy unit: ' + unit)
        saved[unit] = {'enabled': enabled == 'enabled', 'active': active(unit)}
    try:
        account = pwd.getpwnam(NEW.name)
        require(account.pw_dir == str(NEW) and account.pw_uid != 0, 'Unexpected service account')
    except KeyError:
        run('useradd','--system','--user-group','--home-dir',NEW,'--no-create-home','--shell','/usr/sbin/nologin',NEW.name)
    JOURNAL.parent.mkdir(mode=0o700, exist_ok=True)
    with JOURNAL.open('x') as out:
        json.dump(saved,out)
    try:
        for unit in UNITS:
            run('systemctl','disable','--now',unit)
        run('systemctl','stop',TARGET)
        stage(*plan())
        retire_units()
        run('bash', ROOT/'install-browser-linux.sh')
        run('systemctl','start','hermes-browser.target')
        verify()
    except BaseException:
        restore_services()
        raise
    print('Check the signed-in account before resuming jobs. Remote access needs separate setup.')


def verify():
    profiles = PROFILE['load_registry']()
    selected = PROFILE['read_state'](profiles) or profiles['default']
    expected = profiles['profiles'][selected]['user_data_dir']
    for _ in range(60):
        processes = [p for p in PROFILE['process_profiles']()
                     if Path('/proc', str(p['pid']), 'comm').read_text().strip() == 'chrome'
                     and b'--type=' not in Path('/proc', str(p['pid']), 'cmdline').read_bytes()]
        if len(processes) == 1 and processes[0]['user_data_dir'] == expected and PROFILE['cdp_ready']():
            require(Path('/proc',str(processes[0]['pid'])).stat().st_uid == pwd.getpwnam(NEW.name).pw_uid, 'Wrong owner')
            print('Verified Chrome:', selected)
            return
        time.sleep(.5)
    raise RuntimeError('Chrome failed readiness check')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan','stage','rollback','verify','apply','restore'])
    flags = {'--migration-plan':'plan','--migrate':'apply','--rollback-migration':'restore'}
    action = parser.parse_args([flags.get(x,x) for x in sys.argv[1:]]).action
    require(os.geteuid() == 0 and HOME.is_absolute(), 'Root and absolute home required')
    with open('/run/browsered-transition.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if action == 'apply':
            transition()
        elif action == 'restore':
            restore_services()
        elif action == 'plan':
            plan()
        elif action == 'stage':
            stage(*plan())
        elif action == 'rollback':
            rollback()
        else:
            verify()


if __name__ == '__main__':
    main()
