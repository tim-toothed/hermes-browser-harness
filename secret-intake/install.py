import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"installer"))
from lib import *
import lib as _installer
_installer.ROOT=Path(__file__).resolve().parent
import re
def install(a):
    copy_source('skill/SKILL.md',HOME/'skills/secret-intake/SKILL.md')
    value=a.public_host or ''
    require(bool(re.fullmatch(r'[A-Za-z0-9.-]+',value)) and not value.startswith('-'),'Valid node-local --public-host required')
    run(uv(),'venv','--python',runtime()[0],'/opt/secret-intake')
    run(uv(),'pip','install','--python','/opt/secret-intake/bin/python','python-dotenv')
    put(HOME/'skills/credential-resolver/service/credential_intake_server.py',source('server.py').replace('@PUBLIC_HOST@',value),0o600)
    copy_source('secret-intake.service','/etc/systemd/system/secret-intake.service')
    run('systemctl','daemon-reload');run('systemctl','enable','--now','secret-intake.service');run('systemctl','restart','secret-intake.service')
def check(a):
    active('secret-intake.service');denial('http://127.0.0.1:8792/v1/requests/00000000-0000-0000-0000-000000000000',[404])
    require('@PUBLIC_HOST@' not in (HOME/'skills/credential-resolver/service/credential_intake_server.py').read_text(),'Unrendered public host')
    installed=(HOME/'skills/credential-resolver/service/credential_intake_server.py').read_text()
    require('self.send_header("Referrer-Policy", "same-origin")' in installed,'Intake same-origin document policy missing')
    proxy=Path('/etc/caddy/remote-access.Caddyfile').read_text()
    require('@nonIntake not path /access/secret-intake/*' in proxy and 'header @nonIntake Referrer-Policy no-referrer' in proxy,'Proxy must not append conflicting intake policy')
    print('Service/rendered policy checks only; public browser save/readback/replay acceptance: PENDING')
if __name__=='__main__':stage_main('secret_intake',install,check)
