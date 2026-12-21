import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "installer"))
from lib import active, copy_source, denial, put, require, run, stage_main
import lib as _installer
_installer.ROOT = Path(__file__).resolve().parent
import secrets
def install(a):
    public_host=a.public_host or ''
    require(bool(public_host), 'Explicit --public-host required')
    require(Path('/etc/systemd/system/hermes-chrome.service').exists(),'Browser stage required')
    import tempfile
    import subprocess
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from viewer_bundle import prepare_linux
    root = Path('/opt/browserface')
    root.mkdir(parents=True, exist_ok=True)
    current = root / 'runtime'
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / 'new'
        prepare_linux(stage)
        subprocess.run(['systemctl','stop','hermes-browser-share.service','hermes-browserface.service'],check=False)
        previous = Path(tmp) / 'old'
        if current.exists():
            current.rename(previous)
        try:
            stage.rename(current)
        except OSError:
            if previous.exists():
                previous.rename(current)
            raise
    for name in ('broker.py','core.py','store.py','otp.html'):copy_source('payload/'+name,'/usr/local/libexec/hermes-browsered/temporary-share/'+name)
    for name in ('hermes-share-broker.service','hermes-browser-share.service','hermes-browserface.service'):copy_source('payload/'+name,'/etc/systemd/system/'+name)
    if not Path('/etc/hermes-browser/.env').exists():copy_source('payload/share.env.example','/etc/hermes-browser/.env',0o600)
    import shutil
    shutil.copyfile(Path(__file__).parent/'payload/matrix-print.otf','/usr/local/libexec/hermes-browsered/temporary-share/matrix-print.otf')
    Path('/var/lib/hermes-browser-share').mkdir(parents=True,exist_ok=True)
    if not Path('/etc/hermes-browser/share.pepper').exists():put('/etc/hermes-browser/share.pepper',secrets.token_hex(32)+'\n',0o600)
    put('/etc/systemd/system/hermes-share-broker.service.d/standalone.conf','[Service]\nEnvironment=REMOTE_ACCESS_PUBLIC_BASE=https://'+public_host+'\nEnvironment=BROWSER_SHARE_PORT=6080\n')
    run('systemctl','daemon-reload');run('systemctl','enable','--now','hermes-share-broker.service');run('systemctl','restart','hermes-share-broker.service')
    from host_inventory import record
    record('remote')

def check(a):
    active('hermes-share-broker.service')
    denial('http://127.0.0.1:8790/access/remote/invalid',[404,410])
    require('/usr/local/libexec/hermes-browsered/temporary-share/broker.py' in run('systemctl','show','hermes-share-broker.service','-p','ExecStart',capture=True),'Wrong broker owner')
if __name__=='__main__':stage_main('remote_access',install,check)
