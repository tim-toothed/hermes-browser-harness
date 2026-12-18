"""Exercise the installed plugin and scheduler against the disposable smoke profile."""
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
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
from browsered import Browser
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
        raise AssertionError('SDK lifecycle deadline')

    with orders() as server:
        try:
            url = f'http://127.0.0.1:{server.server_port}/history'
            server.receipts = [os.urandom(8).hex()]
            script.write_text(prefix+f"""
with Browser(timeout_s=25) as b:
    b.goto_url({url!r})
    b.wait_for_element('main', visible=True)
    print(b.js('document.querySelector("main").innerText.split(": ").pop()'))
""", encoding='utf8')
            job = dict(id='sdk-smoke',name='collect',script=script.name,no_agent=True,
                       interpreter=sys.executable,deliver='local')
            runner = ('from cron.scheduler import run_job; '
                      f'ok,_,answer,error=run_job({job!r}); '
                      'assert ok, str(error)[-600:]; print(answer)')
            def run_job():
                return subprocess.run([sys.executable,'-c',runner],cwd=home,
                    capture_output=True,encoding='utf8',errors='replace',timeout=75)
            with pkg.Browser(timeout_s=20) as browser:
                try:
                    with browser:
                        raise AssertionError('nested session accepted')
                except pkg.BrowserError:
                    pass
                browser.goto_url(url)
                browser.wait_for_element('main')
                assert server.receipts[0] in browser.snapshot()['text']
                import sqlite3
                db = Path(pkg.tool._base_env()['BH_RUNTIME_DIR'])/'sites.sqlite'
                def waiting():
                    with sqlite3.connect(db) as conn:
                        return conn.execute('select count(*) from queue where waiter!=0').fetchone()[0]>0
                baseline = set(pages())
                count = server.history_reads
                queued = subprocess.Popen([sys.executable,str(script)],cwd=home, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE)
                try:
                    until(lambda: waiting() or queued.poll() is not None)
                    assert queued.poll() is None
                finally:
                    if queued.poll() is None:
                        queued.kill()
                    queued.communicate(timeout=10)
                until(lambda: not waiting() and set(pages())==baseline)
                assert server.history_reads==count
                print('killed waiter removed without navigation')
            until(lambda: url not in pages().values())
            print('SDK navigation, read and cleanup OK',flush=True)
            for invalid in (0, 1801, True):
                try:
                    pkg.Browser(timeout_s=invalid)
                except ValueError:
                    continue
                raise AssertionError('invalid timeout accepted')
            try:
                browser.js('1')
            except pkg.BrowserError:
                pass
            else:
                raise AssertionError('session reused after exit')
            try:
                with pkg.Browser() as b:
                    b.goto_url(url.replace('/history','/orders'))
                    b.wait_for_element('form')
                    refs = [int(x[1:x.index(']')]) for x in b.snapshot()['controls']]
                    b.fill(refs[2], 'SDK')
                    assert b.submit_once(refs[3])['dispatch']=='sent'
                    assert b.submit_once(refs[3])['dispatch']=='blocked'
                    b.wait_for_element('input[value="SDK"]')
                    assert server.writes==[('1042','SDK')]
                    b.wait_for_element('#missing',timeout=.2)
            except TimeoutError:
                assert server.writes==[('1042','SDK')]
            else:
                raise AssertionError('missing element accepted')
            until(lambda: url.replace('/history','/orders') not in pages().values())
            print('SDK single write, blocked replay, exception cleanup OK')
            with pkg.Browser() as b:
                b.goto_url(url.replace('/history','/transfer'))
                b.wait_for_element('a')
                link = b.snapshot()['controls'][1]
                b.click(int(link[1:link.index(']')]),wait_for='main:not(:has(a))')
                b.wait_for_element('main:not(:has(a))',timeout=3)
                assert server.receipts[0] in b.snapshot()['text']
                try:
                    b.js('throw new Error("sdk-test")')
                except pkg.BrowserError:
                    pass
                else:
                    raise AssertionError('JS failure swallowed')
            marker = home/'owner.txt'
            owner = prefix+f"""
from pathlib import Path
with Browser(timeout_s=20) as b:
    b.goto_url({url!r})
    b.wait_for_element('main')
    Path({str(marker)!r}).touch()
    sys.stdin.readline()
"""
            child = subprocess.Popen([sys.executable,'-c',owner],cwd=home,stdin=subprocess.PIPE)
            try:
                until(lambda: marker.exists() or child.poll() is not None)
                assert marker.exists()
                tab = next(k for k,v in pages().items() if v==url)
                before = server.history_reads
                with ThreadPoolExecutor(1) as pool:
                    pending = pool.submit(run_job)
                    try:
                        until(lambda: waiting() or pending.done())
                        assert not pending.done(), pending.result().stderr[-800:]
                        assert server.history_reads==before
                    finally:
                        child.kill()
                        child.wait(timeout=5)
                    result = pending.result()
                    assert result.returncode==0, result.stderr[-750:]
                    assert result.stdout.strip().endswith(server.receipts[0]), result.stdout[-240:]
                    until(lambda: tab not in pages() and url not in pages().values())
                    assert server.history_reads==before+1
                    print('no_agent FIFO, killed owner cleanup, exact receipt OK')
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
                child.stdin.close()
        finally:
            server.shutdown()
