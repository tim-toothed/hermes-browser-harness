import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "installer"))
from lib import *
import lib as _installer
_installer.ROOT = Path(__file__).resolve().parent
import secrets
from importlib import import_module
def install(a):
    public_host=a.public_host or ''
    require(bool(public_host), 'Explicit --public-host required')
    require(Path('/etc/systemd/system/procvetaev-chrome.service').exists(),'Browser stage required')
    run('apt-get','install','-y','nodejs','npm','curl','ca-certificates')
    require(int(run('node','--version',capture=True).lstrip('v').split('.')[0]) >= 20,'Browserface requires Node.js 20 or newer')
    import subprocess
    subprocess.run(['systemctl','stop','procvetaev-browser-share.service','procvetaev-novnc.service','procvetaev-x11vnc.service'],check=False)
    destination='/opt/browserface'
    Path(destination).mkdir(parents=True,exist_ok=True)
    archive='/var/lib/browserface.tar.gz'
    run('curl','-fL','--retry','2','https://github.com/tim-toothed/browserface/archive/479c79fb8475fcece67181d63462c2dd1ae28346.tar.gz','-o',archive)
    run('tar','-xzf',archive,'-C',destination,'--strip-components=1')
    Path(archive).unlink()
    run('npm','--prefix',destination,'ci')
    run('npm','--prefix',destination,'run','build')
    # Preserve the broker capability path for HTTP and WebSocket requests.
    client=Path(destination)/'dist/client/main.js'
    bundle=client.read_text()
    bundle=bundle.replace('${location.host}/ws','${location.host}${location.pathname}ws')
    bundle=bundle.replace('"/api/extensions','"./api/extensions')
    client.write_text(bundle)
    for name in ('broker.py','core.py','store.py','otp.html'):copy_source('payload/'+name,'/usr/local/libexec/procvetaev-browser-harness/temporary-share/'+name)
    for name in ('procvetaev-share-broker.service','procvetaev-browser-share.service','procvetaev-browserface.service'):copy_source('payload/'+name,'/etc/systemd/system/'+name)
    if not Path('/etc/procvetaev-browser/.env').exists():copy_source('payload/share.env.example','/etc/procvetaev-browser/.env',0o600)
    import shutil
    shutil.copyfile(Path(__file__).parent/'payload/matrix-print.otf','/usr/local/libexec/procvetaev-browser-harness/temporary-share/matrix-print.otf')
    Path('/var/lib/procvetaev-browser-share').mkdir(parents=True,exist_ok=True)
    if not Path('/etc/procvetaev-browser/share.pepper').exists():put('/etc/procvetaev-browser/share.pepper',secrets.token_hex(32)+'\n',0o600)
    put('/etc/systemd/system/procvetaev-share-broker.service.d/standalone.conf','[Service]\nEnvironment=REMOTE_ACCESS_PUBLIC_BASE=https://'+public_host+'\nEnvironment=BROWSER_SHARE_PORT=6080\n')
    run('systemctl','daemon-reload');run('systemctl','enable','--now','procvetaev-share-broker.service');run('systemctl','restart','procvetaev-share-broker.service')
def check(a):
    active('procvetaev-share-broker.service')
    denial('http://127.0.0.1:8790/access/remote/invalid',[404,410])
    require('/usr/local/libexec/procvetaev-browser-harness/temporary-share/broker.py' in run('systemctl','show','procvetaev-share-broker.service','-p','ExecStart',capture=True),'Wrong broker owner')
if __name__=='__main__':stage_main('remote_access',install,check)
