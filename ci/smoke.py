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
            t.handle_browser_exec(
                dict(code='print(current_tab()["targetId"])', **kw), task_id=task
            )
        )

    try:
        first = call()
        assert first.get("success"), str(first)[:420]
        print("first", first["output"][:6])
        assert call()["output"] == first["output"]
        print("reuse OK")
        check = json.loads(
            t.handle_browser_exec(
                {
                    "code": f"""from PIL import Image
import browsered
import sys
assert sys.executable == {sys.executable!r}, sys.executable
print(browsered.__file__)
cdp("Page.bringToFront")
with Image.open(capture_screenshot(path={str(Path(root) / "test.png")!r}, max_dim=200)) as image:
    assert max(image.size) == 200
    image.verify()
assert http_get('{u}/json/version')
"""
                },
                task_id=task,
            )
        )
        print(check.get("output", str(check)[:300]), check.get("stderr", "")[-500:])
        assert (
            check["success"] and str(Path.cwd() / "browsered") in check["output"]
        )
        from orders import orders

        if os.getenv('STUDIO_SMOKE'):
            from studio import setup, PROMPT
            for mode in ('studio-menu', 'studio-canvas'):
                from contextlib import ExitStack
                with orders() as lab, ExitStack() as cleanup:
                    cleanup.callback(lab.shutdown)
                    folder = Path(root) / mode
                    folder.mkdir()
                    setup(lab, folder, mode)
                    script = f"""goto_url('http://127.0.0.1:{lab.server_port}/studio')
assert wait_for_element('[contenteditable]')
wait_for_load()
controls=snapshot(visual=True)['controls']
ids=[int(x.split(']')[0][1:]) for x in controls]
assert select_option(ids[0],'Pro')=='Pro'
assert select_option(ids[1],'16:9')=='16:9'
source={str(folder / 'brief.txt')!r}
if {mode!r}=='studio-menu':
    menu=click(ids[{3+lab.buttons.index('attach')}],wait_for='section button')
    local=next(x for x in menu['revealed'] if 'С устройства' in x)
    click(int(local.split(']')[0][1:]),wait_for='input')
    assert wait_for_element('input')
    upload_file('input',source)
else:
    drop_file('section',source)
ref=snapshot()['controls']
fill(next(int(x.split(']')[0][1:]) for x in ref if 'Промпт' in x),{PROMPT!r})
if {mode!r}=='studio-menu':
    click_ready('#bar button:nth-child({lab.buttons.index('send')+1})')
else:
    x,y=js('(()=>{{const r=document.querySelector("canvas").getBoundingClientRect();return [r.left+{100*lab.buttons.index('send')+50},r.top+40]}})()')
    click_at_xy(x,y)
result=wait_for_download_control(timeout=12)
assert result['download_control'] and 'result.txt' in result['text'],result
print(download_file('output button',{str(lab.downloads / 'result.txt')!r}))
"""
                    result=json.loads(t.handle_browser_exec(dict(code=script),task_id=task))
                    print(mode,lab.events,str(result)[-550:])
                    expected=['drop'] if mode=='studio-canvas' else ['attach','local']
                    assert result['success'] and lab.events==expected+['send','download']
                    assert (lab.downloads/'result.txt').read_bytes()==lab.artifact

        with orders() as server:
            try:
                code = f"""base='http://127.0.0.1:{server.server_port}'
for path, selector, expected in [('shop','td','1042'),('shop-empty','#empty','No orders'),('shop-error','[role=alert]','HTTP 503')]:
    goto_url(base+'/'+path)
    assert wait_for_element('main[aria-busy=true]')
    assert js('document.querySelector("h1").innerText')=='North Store'
    assert wait_for_element('main[aria-busy=false]')
    assert js('document.querySelector("main").innerText').strip()==expected
    assert wait_for_element(selector,visible=True)
print('shop: delayed, empty, 503 OK')
goto_url(base+'/spa')
assert wait_for_element('input[type=search]')
cdp('Emulation.setFocusEmulationEnabled', enabled=True)
js("document.querySelector('input').focus()")
assert submit_search(timeout=.3)['observation']=='timeout'
fill_input('input','query')
results=submit_search(timeout=5)
assert results['observation']=='changed' and results['items'][0]['text']=='Result 1042',results
print('SPA OK',results['observation'])
goto_url(base+'/orders')
wait_for_load()
selector='form[action="/1042"] input'
assert wait_for_element(selector)
x,y=js("Array.from([document.forms[1].querySelector('button').getBoundingClientRect()],r=>[r.x+r.width/2,r.y+r.height/2])[0]")
js("document.body.insertAdjacentHTML('beforeend','<div id=cover style=position:fixed;inset:0;background:#eee></div>')")
cdp('Page.bringToFront')
assert inspect_click(x,y)['hit']=='div#cover'
button='form[action="/1042"] button'
for target, error in [('button','ambiguous'),(button,'covered')]:
    try:
        click_ready(target, timeout=.2)
    except RuntimeError as exc:
        assert error in str(exc), exc
    else:
        raise AssertionError(target)
js("document.querySelector('#cover').remove()")
assert inspect_click(x,y)['control']=='button'
print('click inspection OK')
cdp('Emulation.setFocusEmulationEnabled',enabled=True)
old=snapshot()['controls']
items=groups()['items']
assert len(items)==2 and '1041' in items[0]['title'] and '1042' in items[1]['text'],items
assert 'Самовывоз' not in str(items)
rows=[action for item in items for action in item['actions']]
print(rows)
refs=[int(row.split(']')[0][1:]) for row in rows]
assert len(refs)==4 and '1042' in rows[2] and 'button' in rows[3]
try:
    click(int(old[-1].split(']')[0][1:]))
except RuntimeError as exc:
    assert 'No click sent: stale reference. Current controls:' in str(exc)
else:
    raise AssertionError('stale click')
# The recovery snapshot replaces the group IDs. Resolve the same order again.
try:
    fill(refs[2], 'must not be written')
except RuntimeError as exc:
    assert 'Stale' in str(exc)
else:
    raise AssertionError('stale fill')
assert js('document.forms[1].elements.note.value') != 'must not be written'
rows = groups()['items'][1]['actions']
assert len(rows) == 2 and '1042' in rows[0] and 'button' in rows[1], rows
refs[2:] = [int(row.split(']')[0][1:]) for row in rows]
print('refs:',refs[2],refs[3])
"""
                first_map = json.loads(t.handle_browser_exec({"code":code}, task_id=task))
                assert first_map.get('success'), str(first_map)[-700:]
                field, submit = map(int, first_map['output'].split('refs:')[-1].split())
                code = f"""selector='form[action="/1042"] input'
refs=[None,None,{field},{submit}]
fill(refs[2],'После 18:00')
print(js('document.forms[1].elements.note.value'))
js("document.body.insertAdjacentHTML('beforeend','<div id=cover style=position:fixed;inset:0></div>'); setTimeout(()=>document.querySelector('#cover').remove(),300); true")
result=click(refs[3],wait_for=selector+'[value="После 18:00"]')
assert result['observation']=='matched' and '1042' in result['text'],result
print('semantic action OK')
assert wait_for_element(selector+'[value="После 18:00"]')
assert js('document.forms[0].elements.note.value')=='Самовывоз'
"""
                reply = json.loads(t.handle_browser_exec({"code": code}, task_id=task))
                assert reply.get("success"), (
                    reply.get("stderr", "")[-600:],
                    server.writes,
                    reply.get("output"),
                )
                assert server.writes == [("1042", "После 18:00")] and server.readback
                print(reply["output"], "draft OK")
                def invoke(script):
                    result=json.loads(t.handle_browser_exec({'code':script},task_id=task))
                    assert result.get('success'),str(result)[-650:]
                    return result['output']
                invoke(f"goto_url('http://127.0.0.1:{server.server_port}/transfer');assert wait_for_element('button')")
                invoke("""try:
    submit_once('#absent',timeout=.25)
except RuntimeError as err:
    assert 'No click sent' in str(err),err
else:
    raise AssertionError('missing target')
result=submit_once('button',wait_for='#receipt',timeout=.6)
assert result['dispatch']=='sent' and result['observation']=='timeout',result""")
                assert len(server.receipts)==1,(server.receipts,server.attempts)
                observed=invoke("""ref=int(snapshot()['controls'][0].split(']')[0][1:])
assert submit_once(ref)['dispatch']=='blocked'
assert submit_once((10,10))['dispatch']=='blocked'
click_ready('a')
assert wait_for_element('main')
print(snapshot())""")
                assert len(server.receipts)==1 and server.receipts[0] in observed
                print('lost response: one write, replay blocked, receipt recovered')
                server.receipts.clear()
                server.deduplicate=True
                server.attempts.clear()
                invoke(f"goto_url('http://127.0.0.1:{server.server_port}/transfer');wait_for_load();assert wait_for_element('button')")
                invoke("""assert submit_once('button',operation='another-request')['dispatch']=='sent'
assert wait_for_element('output:not(:empty)')""")
                assert len(set(server.attempts))==len(server.by_key)==1
                print('transport attempts',len(server.attempts),'unique request IDs',len(server.by_key))
            finally:
                server.shutdown()
        import statistics

        times = []
        for i in range(7):
            a = time.perf_counter()
            assert call()["output"] == first["output"]
            times.append((time.perf_counter() - a) * 1000)
        print("median", round(statistics.median(times)))
        r = json.loads(
            t.handle_browser_exec(
                {"code": Path("ci/tabs.py").read_text(encoding="utf8")}, task_id=task
            )
        )
        print(r.get("output") or str(r)[:300])
        assert r["success"]
        for fields in [
            {"user_data_dir": root},
            {"executable": sys.executable},
            {"profile_directory": "Profile 7"},
        ]:
            save(**fields)
            bad = call()
            print(bad.get("error"))
            assert "ownership check failed" in bad.get("error", "")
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
        assert "mismatch" in call(profile_id="other")["error"]
        print("registry OK")
        import ast

        parked = json.loads(
            t.handle_browser_exec(
                {"code": 'js("window.browsered=95");print(handoff_tab(45))'}, task_id=task
            )
        )
        key = ast.literal_eval(parked["output"])["handoff_id"]
        pkg._on_session_end(task_id=task)
        task = uuid.uuid4().hex
        res = json.loads(
            t.handle_browser_exec(
                {"code": f'print(resume_tab("{key}"));print(js("window.browsered"))'},
                task_id=task,
            )
        )
        assert res["output"].splitlines() == [first["output"].strip(), "95"]
        print("handoff OK")
        replay = json.loads(
            t.handle_browser_exec({"code": f'resume_tab("{key}")'}, task_id=task)
        )
        assert not replay.get("success")
        print("replay denied")
        save()
        assert call()["output"] == first["output"]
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
            reply = json.loads(t.handle_browser_exec({'code':code}, task_id=worker))
            assert reply.get('success'), str(reply)[-600:]
            return reply['output'].strip()
        def start(worker):
            return execute(worker, f"js('window.owner=\"{worker}\"');print(current_tab()['targetId'])")
        a,b = workers
        try:
            with ThreadPoolExecutor(2) as pool:
                left,right = pool.map(start, workers)
            assert left != right
            print('parallel targets',left[:6],right[:6])
            print(execute(a, """
import time
sid=switch_tab(current_tab())
start=time.perf_counter()
for _ in range(10): assert autoconsent()=='none'
print('empty probe ms',round((time.perf_counter()-start)*100,2))
js("document.body.innerHTML='<div id=onetrust-banner-sdk>Cookies<button id=onetrust-reject-all-handler>Reject all</button></div>';window.count=0;document.querySelector('button').onclick=e=>{window.count++;e.target.parentElement.remove()};true")
js("document.body.insertAdjacentHTML('beforeend','<input type=password>')")
assert autoconsent(reject=True)=='protected'
js("document.querySelector('input').remove()")
assert autoconsent()=='detected'  and js('window.count')==0
start=time.perf_counter()
assert autoconsent(reject=True)=='dismissed'
print('dismiss ms',round((time.perf_counter()-start)*1000,2))
assert autoconsent(reject=True)=='none' and js('window.count')==1
assert cdp('Runtime.evaluate',session_id=sid,expression='window.owner')['result']['value']==window_owner
""".replace('window_owner',repr(a))))

            assert execute(b, """
tab=current_tab()
sid=switch_tab(tab)
cdp('Target.detachFromTarget', sessionId=sid)
owner=js('window.owner')
assert current_tab()['targetId']==tab['targetId'] and switch_tab(tab)!=sid
print(owner)
""")==b
            print('same tab reattached, state retained')
            print(execute(a, """
new_tab()
close_tab()
try:
    js('window.unwanted=true')
except RuntimeError as err:
    assert 'command not replayed' in str(err), err
else:
    raise AssertionError('redirected command')
assert not js('!!window.unwanted')
print('lost tab: replay denied')
"""))
            print(execute(a, """
js("window.hits=0;document.body.innerHTML='<button onclick=hits++><svg width=20 height=20><path d=M1,1L1,12 /></svg></button>'")
ref=int(snapshot(visual=True)['controls'][0].split(']')[0][1:])
js("document.querySelector('path').setAttribute('d','M0 0 L12 12')")
try:
    click_ready(ref)
except RuntimeError as err:
    assert 'stale reference' in str(err), err
else:
    raise AssertionError('clicked changed icon')
assert js('window.hits') == 0
ref=int(snapshot(visual=True)['controls'][0].split(']')[0][1:])
click_ready(ref)
assert js('window.hits') == 1
print('changed icon rejected, fresh click OK')
"""))
            assert execute(a,"print(js('window.owner'))")==a
            from contextlib import ExitStack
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
                        third = pool.submit(execute,c,f"cdp('Page.navigate',url='{url}');wait_for_load();print(js('localStorage.store'))")
                        queued(2)
                        alternate=url.replace('127.0.0.1','localhost')
                        execute(other,f"goto_url('{alternate}');wait_for_load();assert wait_for_element('button');assert js('localStorage.store') is None")
                        assert execute(a,"print(js('localStorage.store'))")=='A'
                        assert not second.done() and not third.done()
                        fourth = pool.submit(execute,other,f"goto_url('{url}');wait_for_load();print(js('localStorage.store'))")
                        queued(3)
                        execute(a, f"""try:
    goto_url('{alternate}')
except RuntimeError as err:
    assert 'Circular site wait' in str(err), err
else:
    raise AssertionError('cycle admitted')
assert js('localStorage.store')=='A'""")
                        pkg._on_session_end(task_id=a)
                        assert second.result(timeout=15)=='A' and not third.done()
                        assert execute(b,"print(current_tab()['targetId'])")==right
                        pkg._on_session_end(task_id=b)
                        assert third.result(timeout=15)=='B'
                        pkg._on_session_end(task_id=c)
                        assert fourth.result(timeout=15)=='B'
                        print('automatic FIFO A -> B -> C -> D; independent host completed; cycle refused')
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
            released=json.loads(t.handle_browser_exec(
                {'code':"goto_url('about:blank#manual');print(leave_open())"},task_id=task))
            assert ast.literal_eval(released['output'])=={'left_open':manual},released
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
