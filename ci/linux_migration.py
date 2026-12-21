"""Disposable container only. Exercise a persistent login across service UIDs."""
import json, os, secrets, subprocess, threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from subprocess import run
import sys

assert Path('/.dockerenv').exists() and os.getuid()==0
old = Path('/var/lib/procvetaev-browser')
new = Path('/var/lib/hermes-browser')
home = Path('/root/.hermes')
skill = home/'skills/browser-harness'
skill.mkdir(parents=True)
(home/'config.yaml').write_text('browser: {}')
(skill/'.linux-browser-harness-owned').touch()
reg = skill/'browser-profiles.json'
reg.write_bytes(sys.stdin.buffer.read())
for root in (old,new):
    run(['useradd','-r','-U','-M','-d',str(root),root.name],check=True)
old.mkdir()
run(['chown',old.name,old],check=True)
secret = 'session='+secrets.token_hex(18)
class Site(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        self.send_response(200)
        if self.path=='/login': self.send_header('Set-Cookie',secret+'; Path=/; Max-Age=3600; HttpOnly')
        self.end_headers()
        self.wfile.write(b'signed-in' if self.headers.get('Cookie')==secret else b'guest')
site=ThreadingHTTPServer(('127.0.0.1',0),Site)
threading.Thread(target=site.serve_forever,daemon=True).start()
def visit(root,path,expect):
    out=subprocess.check_output(['runuser','-u',root.name,'--','google-chrome-stable','--headless','--no-sandbox','--disable-dev-shm-usage','--no-first-run','--disable-background-networking','--user-data-dir='+str(root/'chrome-profile'),'--dump-dom',f'http://127.0.0.1:{site.server_port}/'+path],stderr=subprocess.DEVNULL,timeout=25)
    assert expect in out, out[:100]
    print(root.name,path,expect,flush=True)
def migrate(action):
    run([sys.executable,'/src/installer/migrate_linux.py',action],check=True)
visit(old,'login',b'guest')
visit(old,'account',b'signed-in')
before=reg.read_bytes()
os.environ['PATH'] = '/tmp:' + os.environ['PATH']
Path('/tmp/python3').symlink_to(sys.executable)
run(['bash','/src/install-browser-linux.sh','--migration-plan'],check=True)
assert before==reg.read_bytes() and not new.exists()
migrate('stage')
visit(new,'account',b'signed-in')
import signal
proc = subprocess.Popen(['runuser','-u',new.name,'--','google-chrome-stable','--headless','--no-sandbox','--disable-dev-shm-usage','--no-first-run','--disable-background-networking','--user-data-dir='+str(new/'chrome-profile'),'--remote-debugging-port=9222','about:blank'],stderr=subprocess.DEVNULL)
try:
    migrate('verify')
    blocked = run([sys.executable,'/src/installer/migrate_linux.py','rollback'],capture_output=True)
    assert blocked.returncode and b'Stop Chrome' in blocked.stderr
finally:
    proc.send_signal(signal.SIGTERM)
    proc.wait(timeout=15)
migrate('rollback')
assert reg.read_bytes()==before
visit(old,'account',b'signed-in')
