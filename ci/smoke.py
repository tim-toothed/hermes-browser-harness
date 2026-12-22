import importlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.request import urlopen

if not __debug__:
    raise RuntimeError("Assertions required")
os.chdir(Path(__file__).resolve().parents[1])
with tempfile.TemporaryDirectory(
    dir=os.environ.get("TMPDIR"), ignore_cleanup_errors=True
) as root:
    os.environ["HERMES_HOME"] = root
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    u = os.environ["BROWSER_CDP_URL"] = "http://127.0.0.1:" + str(port)
    profile = Path(root) / "test-profile"
    exe = shutil.which("google-chrome") or os.environ.get(
        "CHROME_PATH", "C:/Program Files/Google/Chrome/Application/chrome.exe"
    )
    cfg = {
        "browser": {
            "cdp_url": u,
            "harness": {
                "executable": exe,
                "user_data_dir": str(profile),
                "profile_directory": "Default",
            },
        }
    }

    def save(**fields):
        settings = json.loads(json.dumps(cfg))
        settings["browser"]["harness"].update(fields)
        Path(root, "config.yaml").write_text(json.dumps(settings))

    save()
    sys.path.insert(0, str(Path.cwd().parent))
    pkg = importlib.import_module(Path.cwd().name)
    from hermes_cli.config import read_raw_config

    assert read_raw_config().get("browser") == cfg["browser"], (
        "isolated Hermes config unavailable"
    )
    t = pkg.tool
    assert (
        t._launch_config() == cfg["browser"]["harness"]
        and t._configured_cdp_url() == u
        and t._cdp_ready(u)
    ), t._launch_config()
    task = uuid.uuid4().hex
    proc = None
    if sys.platform == "linux":
        proc = subprocess.Popen(
            [
                exe,
                "--user-data-dir=" + str(profile),
                "--headless=new",
                "--profile-directory=Default",
                "--remote-debugging-port=" + str(port),
                "--no-first-run",
                "about:blank",
                "--no-sandbox",
            ],
            stderr=subprocess.DEVNULL,
        )
        for i in range(120):
            if t._cdp_ready(u) is None:
                break
            time.sleep(0.1)

    def call(**kw):
        return json.loads(
            pkg._handle_browser_exec(
                dict(code='print(current_tab()["targetId"])', **kw), task_id=task
            )
        )

    try:
        first = call()
        assert first.get("success"), str(first)[:420]
        print("first", first["output"][:6])
        assert call()["output"] == first["output"]
        print("reuse OK")
        for fields in [
            {"user_data_dir": root},
            {"executable": sys.executable},
            {"profile_directory": "Profile 7"},
        ]:
            save(**fields)
            bad = call()
            print(bad.get("error"))
            assert bad.get("error"), bad
        save()
        reg = Path(root) / "skills/browser-harness/browser-profiles.json"
        reg.parent.mkdir(parents=True, exist_ok=True)
        reg.write_text(
            json.dumps(
                {
                    "default": "agent",
                    "profiles": {
                        "agent": {"user_data_dir": str(profile)},
                        "other": {"user_data_dir": root},
                    },
                }
            )
        )
        assert call(profile_id="agent")["output"] == first["output"]
        assert call(profile_id="other").get("error")
        print("registry OK")
        pkg._handle_browser_exec({'code':'js("window.browsered=95")'}, task_id=task)
        key = json.loads(pkg._access({'action':'park'}, task_id=task))['handoff_id']
        pkg._on_session_end(task_id=task)
        task = uuid.uuid4().hex
        resumed = json.loads(pkg._access({'action':'resume','handoff_id':key}, task_id=task))
        assert resumed.get('target_id') == first['output'].strip(), resumed.keys()
        assert call()['output'] == first['output']
        assert json.loads(pkg._handle_browser_exec({'code':'print(js("window.browsered"))'}, task_id=task))['output'].strip()=='95'
        print('handoff OK')
        pkg._on_session_end(task_id=task)
        for _ in range(50):
            if first["output"].strip() not in {
                x["id"] for x in json.load(urlopen(u + "/json/list"))
            }:
                break
            time.sleep(0.05)
        assert first["output"].strip() not in {
            x["id"] for x in json.load(urlopen(u + "/json/list"))
        }
        print("cleanup OK")
        from concurrent.futures import ThreadPoolExecutor
        workers = [uuid.uuid4().hex for _ in range(2)]
        def execute(worker, code):
            reply = json.loads(pkg._handle_browser_exec({'code':code}, task_id=worker))
            assert reply.get('success'), str(reply)[-600:]
            return reply['output'].strip()
        def start(worker):
            return execute(worker, f"js('window.owner=\"{worker}\"');print(current_tab()['targetId'])")
        a,b = workers
        try:
            with ThreadPoolExecutor(2) as pool:
                left,right = pool.map(start, workers)
            assert left != right
            from orders import orders
            from contextlib import ExitStack
            assert execute(a,"print(js('window.owner'))")==a
            with orders() as shared, ExitStack() as cleanup:
                cleanup.callback(shared.shutdown)
                url = f'http://127.0.0.1:{shared.server_port}/transfer'
                import sqlite3
                c, other = uuid.uuid4().hex, uuid.uuid4().hex
                workers.extend([c, other])
                db_path = Path(t._base_env()['BH_RUNTIME_DIR'])/'sites.sqlite'
                def queued(count):
                    end = time.monotonic()+15
                    while time.monotonic()<end:
                        with sqlite3.connect(db_path) as db:
                            n = db.execute('SELECT count(*) FROM queue WHERE waiter!=0').fetchone()[0]
                        db.close()
                        if n == count:
                            return
                        time.sleep(.05)
                    raise AssertionError(('waiters',n,count))
                execute(a, f"goto_url('{url}');wait_for_load();js(\"localStorage.store='A'\")")
                with ThreadPoolExecutor(3) as pool:
                    try:
                        second = pool.submit(execute,b,f"goto_url('{url}');wait_for_load();print(js('localStorage.store'));js(\"localStorage.store='B'\")")
                        queued(1)
                        third = pool.submit(execute,c,f"goto_url('{url}');wait_for_load();print(js('localStorage.store'))")
                        queued(2)
                        alternate=url.replace('127.0.0.1','localhost')
                        execute(other,f"goto_url('{alternate}');wait_for_load();wait_for_element('button');assert js('localStorage.store') is None")
                        assert execute(a,"print(js('localStorage.store'))")=='A'
                        assert not second.done() and not third.done()
                        fourth = pool.submit(execute,other,f"goto_url('{url}');wait_for_load();print(js('localStorage.store'))")
                        queued(3)
                        pkg._on_session_end(task_id=a)
                        assert second.result(timeout=15)=='A' and not third.done()
                        assert execute(b,"print(current_tab()['targetId'])")==right
                        pkg._on_session_end(task_id=b)
                        assert third.result(timeout=15)=='B'
                        pkg._on_session_end(task_id=c)
                        assert fourth.result(timeout=15)=='B'
                        print('automatic FIFO A -> B -> C -> D; independent host completed; queue released')
                    finally:
                        for worker in workers:
                            pkg._on_session_end(task_id=worker)

        finally:
            for worker in workers:
                pkg._on_session_end(task_id=worker)
        from scheduled_smoke import check as scheduled_check
        scheduled_check(pkg, Path(root), u)
        if sys.platform == 'win32':
            def pages():
                with urlopen(u+'/json/list',timeout=3) as response:
                    return {x['id']:x['url'] for x in json.load(response) if x['type']=='page'}

            task = uuid.uuid4().hex
            only = call()['output'].strip()
            others = pages()
            assert only in others and all(url=='about:blank' for tid,url in others.items() if tid!=only),others
            for tid in others.keys()-{only}:
                with urlopen(u+'/json/close/'+tid,timeout=3):
                    pass
            for _ in range(50):
                if set(pages())=={only}: break
                time.sleep(.05)
            assert set(pages())=={only}
            pkg._on_session_end(task_id=task)
            for _ in range(50):
                if only not in pages(): break
                time.sleep(.05)
            remaining=pages()
            assert only not in remaining and list(remaining.values())==['about:blank'],remaining
            print('last page replaced OK')
            task = uuid.uuid4().hex
            manual = call()['output'].strip()
            with urlopen(u+'/json/close/'+next(iter(remaining)),timeout=3):
                pass
            execute(task, "goto_url('about:blank#manual')")
            assert json.loads(pkg._access({'action':'leave_open'},task_id=task))=={'left_open':manual}
            pkg._on_session_end(task_id=task)
            assert pages()=={manual:'about:blank#manual'},pages()
            task=uuid.uuid4().hex
            assert call()['output'].strip()!=manual
            pkg._on_session_end(task_id=task)
            for _ in range(50):
                if set(pages())=={manual}: break
                time.sleep(.05)
            assert pages()=={manual:'about:blank#manual'},pages()
            print('sole manual tab survives both session ends OK')
    finally:
        try:
            pkg._on_session_end(task_id=task)
        finally:
            if proc:
                proc.terminate()
                proc.wait(timeout=10)
            else:
                from cleanup_chrome import close_chrome
                close_chrome(exe, profile, port)
