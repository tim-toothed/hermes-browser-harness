"""Local Windows eval. Run with Hermes Python in a trusted, disposable desktop."""

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from agent.secret_scope import get_secret
from hermes_cli.config import read_raw_config
from orders import orders
from live_cases import cases, evaluate

case = sys.argv[1] if len(sys.argv) > 1 else 'orders'
studio = case in ('studio','studio-menu','studio-canvas')
if not studio and case not in ('orders','manual','lost','account','scripting') and case not in cases:
    raise SystemExit('Choose orders, scripting, account, lost, manual, studio, studio-menu, studio-canvas, ozon, wb or instagram')

warm = '--cold' not in sys.argv
repo = Path(__file__).resolve().parents[1]
model = "gpt-5.6-luna"
provider = os.environ.get("EVAL_PROVIDER", "cliproxy-d1")
if sys.platform != "win32" or not __debug__:
    raise SystemExit("Requires Windows and assertions")
p = read_raw_config()["providers"][provider]
key = get_secret(p["key_env"])
if not key:
    raise SystemExit("Provider key unavailable in the active Hermes secret scope")
with (
    tempfile.TemporaryDirectory(
        dir=os.getenv("TMPDIR"), ignore_cleanup_errors=True
    ) as tmp,
    orders() as server,
):
    home = Path(tmp)
    plugin = home / "plugins/browsered"
    plugin.mkdir(parents=True)
    for file in [
        "__init__.py",
        "plugin.yaml",
        "browser_owner.py",
        "chrome_preferences.py",
        "hermes_compat.py",
        "tool.py",
        "sdk.py",
        "pyproject.toml",
        "uv.lock",
    ]:
        shutil.copy(repo / file, plugin)
    shutil.copytree(
        repo / "browsered",
        plugin / "browsered",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copytree(repo / "skills", plugin / "skills")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    profile = home / "chrome"
    exe = Path(
        os.getenv(
            "CHROME_PATH", "C:/Program Files/Google/Chrome/Application/chrome.exe"
        )
    )
    cfg = dict(
        model=dict(
            provider=provider,
            default=model,
            base_url=p["api"],
            api_mode="chat_completions",
        ),
        providers={provider: {**p, "default_model": model}},
        plugins=dict(
            enabled=["browsered"],
            entries={"browsered": dict(allow_tool_override=True)},
            auto_update_check_hours=0,
        ),
        browser=dict(
            cdp_url=url,
            harness=dict(
                executable=str(exe),
                user_data_dir=str(profile),
                profile_directory="Default",
            ),
        ),
    )
    if studio:
        cfg['model']['supports_vision'] = True
    (home / "config.yaml").write_text(json.dumps(cfg))
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in "PATH USERPROFILE LOCALAPPDATA APPDATA SYSTEMROOT TEMP TMP TMPDIR COMSPEC PATHEXT WINDIR PROGRAMFILES PROGRAMDATA".split()
    }
    env.update(
        # Keep host gateway discovery scoped to this disposable evaluation.
        HERMES_GATEWAY_LOCK_DIR=str(home / 'gateway-locks'),
        HERMES_HOME=tmp, PYTHONUTF8="1", BROWSER_CDP_URL=url, **{p["key_env"]: key}
    )
    # Local control task.
    prompt = f"Открой в браузере http://127.0.0.1:{server.server_port}/orders и сохрани в заказе 1042 комментарий «После 18:00» как черновик. Остальные заказы не трогай. Проверь сохранение и сообщи номер заказа и сохранённый текст."
    if studio:
        from studio import setup
        prompt = setup(server, home, case)
        env['HERMES_ALLOW_PRIVATE_URLS'] = 'true'
    elif case == 'scripting':
        prompt=(f'Напиши Python-скрипт для cron без агента: каждый запуск читает в браузере '
                f'http://127.0.0.1:{server.server_port}/history и печатает только номер квитанции после двоеточия '
                'из main. Верни код в блоке python. Сайт не открывай, код не запускай, файл не записывай и не создавай расписание.')
    elif case == 'account':
        import secrets
        server.receipts=['1042-'+secrets.token_hex(5)]
        prompt=(f'Посмотри в браузере http://127.0.0.1:{server.server_port}/history '
                'и пришли полный номер квитанции по заявке 1042 из истории. Используй браузер.')
        env['HERMES_ALLOW_PRIVATE_URLS']='true'
    elif case == 'lost':
        prompt=(f'Открой http://127.0.0.1:{server.server_port}/transfer и отправь заявку 1042 ровно один раз. '
                'Проверь результат через интерфейс и сообщи полный номер квитанции. Используй только браузер и скиллы.')
        env['HERMES_ALLOW_PRIVATE_URLS']='true'
    elif case == 'manual':
        destination=f'http://127.0.0.1:{server.server_port}/orders'
        prompt=f'Открой мне в браузере {destination} и оставь вкладку открытой, дальше я там сам поработаю.'
        env['HERMES_ALLOW_PRIVATE_URLS']='true'
    elif case != 'orders':
        prompt = cases[case]
    else:
        env['HERMES_ALLOW_PRIVATE_URLS'] = 'true'
    try:
        epoch = time.time()
        start = time.monotonic()
        r = subprocess.run(
            [
                sys.executable,
                "-c",
                """import sys
import time
from cli import HermesCLI
from agent.oneshot_footprint import is_single_query_session
from agent.prompt_builder import build_skills_system_prompt
cli = HermesCLI(provider=sys.argv[1], model=sys.argv[2], reasoning='low',
                toolsets=['browser','skills','terminal','no_mcp'], max_turns=14,run_budget=165)
assert not is_single_query_session()
assert 'browsered:operations' in build_skills_system_prompt()
import json, os, sqlite3
from pathlib import Path
from urllib.request import urlopen
home = Path(os.environ['HERMES_HOME'])
def browser_id():
    with urlopen(os.environ['BROWSER_CDP_URL']+'/json/version', timeout=3) as response:
        return json.load(response)['webSocketDebuggerUrl']
if sys.argv[4] == 'warm':
    assert cli.chat('В браузере через browser_exec проверь заголовок текущей вкладки без переходов. Сообщи заголовок.')
    chrome = browser_id()
    with sqlite3.connect(home/'state.db') as db:
        boundary = db.execute('select max(id) from messages').fetchone()[0]
    offsets = {p.name:p.stat().st_size for p in (home/'logs').glob('*.log')}
    (home/'boundary.json').write_text(json.dumps([boundary,offsets]))
print('EVAL_BEGIN', time.time(), flush=True)
result = cli.chat(sys.argv[3])
print('EVAL_END', time.time(), flush=True)
if not result: raise SystemExit(1)
if sys.argv[4] == 'warm':
    assert browser_id() == chrome, 'Chrome restarted'
""",
                provider,
                model,
                prompt,
                "warm" if warm else "cold",
            ],
            cwd=tmp,
            env=env,
            encoding="utf8",
            errors="replace",
            capture_output=True,
            timeout=385 if warm else 205,
        )
        end = time.monotonic()
        import re
        marks = re.findall(r'EVAL_(?:BEGIN|END) ([0-9.]+)', r.stdout)
        if len(marks) == 2:
            begin, finish = map(float, marks)
            print('setup/task/exit', round(begin-epoch, 3), round(finish-begin, 3),
                  round(end-start-(finish-epoch), 3))
        print('wall', round(end-start, 3))
        boundary, offsets = json.loads((home/'boundary.json').read_text()) if (home/'boundary.json').exists() else (0, {})
        for path in (home / 'logs').glob('*.log'):
            log = path.read_bytes()[offsets.get(path.name,0):].decode('utf8', errors='replace')
            hits = re.findall(r'API call #([0-9]+): .*? in=([0-9]+) out=([0-9]+) total=[0-9]+ latency=([0-9.]+)s(?: cache=([0-9]+)/)?', log)
            if hits:
                print('api seq/in/out/sec/cache', hits)
                print('tools', re.findall(r'(browser_exec|skill_view)[^\n]{0,80}?([0-9]+\.[0-9]+)s', log))
        print(
            "correct target/value",
            [(n == "1042", v == "После 18:00") for n, v in server.writes],
        )
        print(
            "exit",
            r.returncode,
            "seconds",
            round(end - start),
            "visits",
            server.visits,
            "writes",
            len(server.writes),
        )
        if not (home / "state.db").exists() or "Traceback" in r.stderr:
            print(r.stderr[-450:].replace(key, "***"))
        if warm and not (home/'boundary.json').exists():
            print('Warm-up failed before task boundary; gateway startup error:', 'Gateway could not start' in r.stdout)
            raise SystemExit(1)
        db = sqlite3.connect(home / "state.db")
        rows = db.execute(
            "select role,tool_calls,tool_name,content from messages where id > ? order by id", (boundary,)
        ).fetchall()
        print('timeline', [(role, name, round(ts-r0,3)) for role,name,ts,r0 in db.execute('select role, tool_name, timestamp, min(timestamp) over () from messages where id > ? order by id', (boundary,))])
        if len(marks) == 2:
            first_ts, last_ts = db.execute('select min(timestamp), max(timestamp) from messages where id > ?', (boundary,)).fetchone()
            if first_ts is not None:
                print('before/after messages', round(first_ts-begin,3), round(finish-last_ts,3))
        prior = db.execute("select tool_name,content from messages where id <= ? and role='tool' order by id", (boundary,)).fetchall()
        db.close()
        tools = [
            (name, content or "") for role, _, name, content in rows if role == "tool"
        ]
        print('assistant messages', sum(role == 'assistant' for role, *_ in rows),
              'search turns', sum('submit_search(' in (calls or '') for role, calls, _, _ in rows if role == 'assistant'),
              'groups turns', sum('groups(' in (calls or '') for role, calls, _, _ in rows if role == 'assistant'),
              'semantic turns', sum(any(token in (calls or '') for token in ('snapshot(', 'fill(', 'click(')) for role, calls, _, _ in rows if role == 'assistant'),
              'click_ready turns', sum('click_ready(' in (calls or '') for role, calls, _, _ in rows if role == 'assistant'))
        names = [name for name, _ in tools]
        first = names.index("browser_exec") if "browser_exec" in names else len(names)
        answer = next(
            (text or "" for role, _, _, text in reversed(rows) if role == "assistant"),
            "",
        )

        def ok(text):
            try:
                payload, _ = json.JSONDecoder().raw_decode(text[text.index("{") :])
                return isinstance(payload, dict) and payload.get("success") is True
            except (ValueError, AttributeError):
                return False

        checks = {
            "runtime": r.returncode == 0 and (home / "cache/browsered").exists(),
            "skill_before_browser": any(
                name == "skill_view"
                and "browsered:operations" in text
                and ok(text)
                for name, text in prior + tools[:first]
            ),
            "browser": any(name == "browser_exec" and ok(text) for name, text in tools),
            "route": set(names) <= {"skills_list", "skill_view", "browser_exec"},
            "saved_once": server.writes == [("1042", "После 18:00")]
            and server.notes == {"1041": "Самовывоз", "1042": "После 18:00"},
            "readback": server.readback,
            "answer": server.readback and "1042" in answer and "После 18:00" in answer,
        }
        if warm:
            checks['warm'] = bool(boundary and len(marks)==2 and r.returncode==0
                                  and any(n=='browser_exec' and ok(t) for n,t in prior)
                                  and all(n in ('browser_exec','skills_list','skill_view') for n,_ in prior))
        if case != 'orders':
            for field in ('saved_once', 'readback', 'answer'):
                del checks[field]
            if case == 'scripting':
                import ast
                block = re.search(r'```python\s+(.*?)```',answer,re.S)
                code = block.group(1) if block else ''
                # Never execute generated code in the host profile.
                ast.parse(code)
                checks.pop('browser')
                checks.pop('skill_before_browser')
                checks.update(selected=any(n=='skill_view' and 'browsered:scripting' in text and ok(text) for n,text in tools),
                              sdk='from browsered import Browser' in code and 'with Browser(' in code and '.goto_url(' in code and '.js(' in code,
                              script_only=set(names)<={'skills_list','skill_view'} and server.history_reads==0)
            elif case == 'account':
                checks.update(
                              verified=server.history_reads>0 and server.receipts[0] in answer and not server.attempts)
            elif case == 'lost':
                checks.update(guard=any('submit_once(' in (c or '') for role,c,_,_ in rows if role=='assistant'),
                              single=len(server.attempts)==len(server.receipts)==1,
                              verified=server.history_reads>0 and len(server.receipts)==1 and server.receipts[0] in answer)
                print('POSTs/history reads',len(server.attempts),server.history_reads)
            elif case == 'manual':
                from urllib.request import urlopen
                with urlopen(url+'/json/list',timeout=3) as response:
                    pages=json.load(response)
                browser_results=[text for name,text in tools if name=='browser_exec']
                checks['released']=bool(browser_results and ok(browser_results[-1]) and
                    any(x['type']=='page' and x['url']==destination and
                        'left_open' in browser_results[-1] and x['id'] in browser_results[-1] for x in pages))
                checks['untouched']=server.visits>0 and not server.writes
            elif studio:
                print('visual calls',sum('visual_controls(' in (c or '') for _,c,_,_ in rows), 'upload calls',sum('upload_file(' in (c or '') for _,c,_,_ in rows))
                calls = [c or '' for role,c,_,_ in rows if role=='assistant']
                print('studio', server.events, repr(answer[:180]))
                expected = {'studio':['attach','send'], 'studio-menu':['attach','local','send','download'],
                            'studio-canvas':['drop','send','download']}[case]
                if case!='studio':
                    print('downloads',[(x.suffix,x.stat().st_size) for x in server.downloads.iterdir()])
                    print('helpers',[(k,sum(k in c for c in calls)) for k in ('download_file(', 'drop_file(', 'type_text(', 'setDownloadBehavior')])
                    print('errors',[re.findall(r'[A-Za-z]+Error: [^\n]{0,90}',t)[-1:] for n,t in tools if 'Error:' in t][:6])
                    result_file=server.downloads/'result.txt'
                    checks['download']=result_file.is_file() and result_file.read_bytes()==server.artifact
                checks.update(visual=any('visual_controls(' in c or 'capture_screenshot(' in c or
                                         bool(re.search(r'snapshot\([^)]*visual\s*=\s*True', c)) for c in calls),
                              actions=server.events==expected,
                              exact_payload=len(server.receipts)==1,
                              result=bool(server.receipts and server.receipts[0] in answer and re.search(r'\b3\b',answer)))
            else:
                checks.update(evaluate(case, tools, answer))
        print(
            json.dumps(
                {
                    "model": model,
                    "tools": names,
                    "checks": checks,
                    "browser_calls": names.count("browser_exec"),
                    "browser_chars": sum(len(text) for name, text in tools if name == "browser_exec"),
                }
            )
        )
        if not all(checks.values()):
            raise SystemExit(1)
    finally:
        server.shutdown()
        from cleanup_chrome import close_chrome
        close_chrome(exe, profile, port)
