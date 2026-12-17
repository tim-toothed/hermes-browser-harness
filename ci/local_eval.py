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

import psutil
from agent.secret_scope import get_secret
from hermes_cli.config import read_raw_config
from orders import orders
from live_cases import cases, evaluate

case = sys.argv[1] if len(sys.argv) > 1 else 'orders'
if case != 'orders' and case not in cases:
    raise SystemExit('Choose orders, ozon, wb or instagram')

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
    (home / "config.yaml").write_text(json.dumps(cfg))
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in "PATH USERPROFILE LOCALAPPDATA APPDATA SYSTEMROOT TEMP TMP TMPDIR COMSPEC PATHEXT WINDIR PROGRAMFILES PROGRAMDATA".split()
    }
    env.update(
        HERMES_HOME=tmp, PYTHONUTF8="1", BROWSER_CDP_URL=url, **{p["key_env"]: key}
    )
    # Local control task.
    prompt = f"Открой в браузере http://127.0.0.1:{server.server_port}/orders и сохрани в заказе 1042 комментарий «После 18:00» как черновик. Остальные заказы не трогай. Проверь сохранение и сообщи номер заказа и сохранённый текст."
    if case != 'orders':
        prompt = cases[case]
    else:
        env['HERMES_ALLOW_PRIVATE_URLS'] = 'true'
    try:
        start = time.monotonic()
        r = subprocess.run(
            [
                sys.executable,
                "-c",
                """import sys
from cli import HermesCLI
from agent.oneshot_footprint import is_single_query_session
from agent.prompt_builder import build_skills_system_prompt
cli = HermesCLI(provider=sys.argv[1], model=sys.argv[2], reasoning='low',
                toolsets=['browser','skills','terminal','no_mcp'], max_turns=14,run_budget=165)
assert not is_single_query_session()
assert 'browsered:operations' in build_skills_system_prompt()
result = cli.chat(sys.argv[3])
if not result: raise SystemExit(1)
""",
                provider,
                model,
                prompt,
            ],
            cwd=tmp,
            env=env,
            encoding="utf8",
            errors="replace",
            capture_output=True,
            timeout=205,
        )
        print(
            "correct target/value",
            [(n == "1042", v == "После 18:00") for n, v in server.writes],
        )
        print(
            "exit",
            r.returncode,
            "seconds",
            round(time.monotonic() - start),
            "visits",
            server.visits,
            "writes",
            len(server.writes),
        )
        if not (home / "state.db").exists() or "Traceback" in r.stderr:
            print(r.stderr[-450:].replace(key, "***"))
        db = sqlite3.connect(home / "state.db")
        rows = db.execute(
            "select role,tool_calls,tool_name,content from messages order by id"
        ).fetchall()
        db.close()
        tools = [
            (name, content or "") for role, _, name, content in rows if role == "tool"
        ]
        print('assistant messages', sum(role == 'assistant' for role, *_ in rows),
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
                for name, text in tools[:first]
            ),
            "browser": any(name == "browser_exec" and ok(text) for name, text in tools),
            "route": set(names) <= {"skills_list", "skill_view", "browser_exec"},
            "saved_once": server.writes == [("1042", "После 18:00")]
            and server.notes == {"1041": "Самовывоз", "1042": "После 18:00"},
            "readback": server.readback,
            "answer": server.readback and "1042" in answer and "После 18:00" in answer,
        }
        if case != 'orders':
            for field in ('saved_once', 'readback', 'answer'):
                del checks[field]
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
        for proc in psutil.process_iter(["exe", "cmdline"]):
            try:
                if (
                    proc.info["exe"]
                    and Path(proc.info["exe"]) == exe
                    and "--user-data-dir=" + str(profile)
                    in (proc.info["cmdline"] or [])
                    and "--remote-debugging-port=" + str(port) in proc.info["cmdline"]
                ):
                    proc.terminate()
                    proc.wait(8)
            except psutil.NoSuchProcess:
                pass
