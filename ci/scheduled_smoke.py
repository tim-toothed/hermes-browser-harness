"""Exercise the installed plugin and scheduler against the disposable smoke profile."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

from orders import orders


def check(pkg, home, endpoint):
    plugin = home / 'plugins' / 'browsered'
    plugin.mkdir(parents=True)
    source = Path(pkg.__file__).parent
    for path in source.glob('*.py'):
        shutil.copy(path, plugin)
    for name in ('browsered', 'skills'):
        shutil.copytree(source/name, plugin/name, ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(source/'plugin.yaml', plugin)
    scripts = home/'scripts'
    scripts.mkdir(exist_ok=True)
    script = scripts/'collect.py'
    prefix = """import sys
from hermes_constants import get_hermes_home
sys.path.insert(0, str(get_hermes_home() / 'plugins'))
from browsered.scheduled import harness
"""
    def pages():
        with urlopen(endpoint+'/json/list',timeout=3) as reply:
            return {p['id']:p['url'] for p in json.load(reply) if p['type']=='page'}

    def until(condition):
        end = time.monotonic()+25
        while time.monotonic()<end:
            if condition():
                return
            time.sleep(.1)
        raise AssertionError('Harness lifecycle deadline')

    with orders() as server:
        try:
            url = f'http://127.0.0.1:{server.server_port}/history'
            server.receipts = [os.urandom(8).hex()]
            script.write_text(prefix+f"""
with harness() as b:
    b.goto_url({url!r})
    b.wait_for_element('main')
    print(b.js('document.querySelector("main").innerText.split(": ").pop()'))
""", encoding='utf8')
            job = dict(id='scheduled-smoke',name='collect',script=script.name,no_agent=True,
                       deliver='local')
            runner = ('from cron.scheduler import run_job; '
                      f'ok,_,answer,error=run_job({job!r}); '
                      'assert ok, str(error)[-600:]; print(answer)')
            def run_job():
                return subprocess.run([sys.executable,'-c',runner],cwd=home,
                    capture_output=True,encoding='utf8',errors='replace',timeout=75)
            baseline = set(pages())
            result = run_job()
            assert result.returncode == 0, result.stderr[-750:]
            assert result.stdout.strip().endswith(server.receipts[0]), result.stdout[-240:]
            until(lambda: set(pages()) == baseline)
            assert server.history_reads == 1
            print('no_agent receipt and cleanup OK')
        finally:
            server.shutdown()
