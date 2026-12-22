"""Cross-platform browser_exec adapter for the bundled Browsered runtime."""

from __future__ import annotations

import base64
import io
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from . import hermes_compat
from .browser_owner import verify_owner
from .chrome_preferences import apply_profile_preferences

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_S = 300
_MIN_TIMEOUT_S = 5
_MAX_TIMEOUT_S = 1800
_STDERR_CAP_CHARS = 4000
_SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_URL_RE = re.compile(r"https?://[^\s'\"\\)]+", re.IGNORECASE)
_IMAGE_PATH_RE = re.compile(
    r"((?:[A-Za-z]:[\\/]|/)[^\s\"']+?\.(?:png|jpe?g|webp))", re.IGNORECASE
)
_PLUGIN_DIR = Path(__file__).resolve().parent
_STATE_VERSION = "plugin-1.5.2-runtime-0.1.9-host"

_DESCRIPTION = (
    "Drive configured managed Google Chrome through Browsered "
    "and its loopback CDP endpoint. The code argument is Python "
    "executed with Browsered pre-imported helpers; print every value needed "
    "in the result. Aim for 1-3 calls for an ordinary task: combine target selection, "
    "navigation, interaction, waits, and extraction, and split only when returned page "
    "state determines the next action. Each task starts on an isolated about:blank tab. "
    "Site access queues automatically. Use goto_url(url), wait_for_load() or a targeted "
    "wait_for_element(), and extraction in the first call. After filling a search field use print(submit_search()) to send Enter once and await new rows. Otherwise use print(groups()) for text, links and actions. Combine predictable steps in Python; print only final evidence or unexpected state. "
    "print(snapshot()) for numbered controls and checked state; fill(id,text); print(click(id)) or print(click('Exact label')) for navigation. Click already waits and returns changes including newly opened menus; do not immediately snapshot again. Use find(text) for focused reads; resolve duplicates by row and current ID. For writes use print(submit_once(id)) (also CSS or (x,y)); verify via history, never resend on timeout. For focused reads use print(js(expression)); "
    "bare js() discards the result. The managed profile cookies "
    "already apply, so do not enumerate old tabs merely to reuse authentication. Use "
    "list_tabs() and switch_tab(id) only when the task specifically needs state from an "
    "already-open tab. Helpers are already available: page_info, current_tab, list_tabs, "
    "switch_tab, goto_url, new_tab, wait_for_load, wait_for_element, wait_for_network_idle, "
    "js, cdp, click_at_xy, scroll, fill_input, type_text, press_key, upload_file(selector,path), drop_file(selector,path), print(wait_for_download_control()) for pending download buttons or links, download_file(id_or_css,absolute_file_path), and capture_screenshot. For icons or canvas start with print(snapshot(visual=True)); each enlarged button has its click(id) number below it, canvas_css gives CSS bounds, drop_targets lists detected drop zones. Use select_option(id,label) for native selects. "
    "For repeated read-only clicks use click_ready(unique_css) in a bounded loop; no snapshot. For Next wait for a new first row ID; for Load more wait for more rows. "
    "For an automatic browser check or empty shell, wait_for_load() then wait_for_element() "
    "for actual content and recheck before reporting a block. "
    "Never spend a call inspecting globals/help. Do not use fixed wait()/time.sleep() delays; "
    "after an unexpected click outcome check state before retrying; print(inspect_click(x,y)) "
    "marks the point on a screenshot without clicking. Avoid unnecessary reloads or scrolls. Browser "
    "state and workspace persist across calls, but Python variables do not. Use new_tab(url) "
    "only when an additional concurrent tab is required. "
    "Default-profile cold startup is automatic; managed profile selection follows "
    "the browser policy. Reuse authenticated sessions. On Windows when asked to open or leave a browser for the user to use themselves, call print(leave_open()) last, even for a blank tab. For passwords, OTP or payment details, "
    "use print(handoff_tab()) last (explicit Windows owner link: remote_handoff() instead), then ask for local input or share "
    "the parked tab remotely per skill. After confirmation and revocation, resume_tab(handoff_id) "
    "in the next task. Never accept secrets in chat."
)

BROWSER_EXEC_SCHEMA = {
    "name": "browser_exec",
    "description": _DESCRIPTION,
    "parameters": {
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "Python using the pre-imported helpers listed above. Combine related steps, avoid fixed sleeps, and print only needed evidence.",
            },
            "profile_id": {
                "type": "string",
                "description": "Expected registered managed profile ID after explicit selection. Does not switch Chrome.",
            },
            "session": {
                "type": "string",
                "description": "Optional logical label for related calls. Hermes task_id owns daemon isolation and target persistence.",
            },
            "timeout_s": {
                "type": "integer",
                "description": "Execution timeout in seconds (default 300, maximum 1800).",
                "default": _DEFAULT_TIMEOUT_S,
            },
        },
        "required": ["code"],
    },
}


def is_available() -> bool:
    """An enabled plugin owns browser_exec; setup failures are returned at call time."""
    return True


def _json_error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


def _read_config() -> dict:
    try:
        from hermes_cli.config import read_raw_config

        value = read_raw_config() or {}
        return value if isinstance(value, dict) else {}
    except Exception as exc:
        logger.debug("Could not read Hermes config: %s", exc)
        return {}


def _browser_config() -> dict:
    value = _read_config().get("browser", {})
    return value if isinstance(value, dict) else {}


def _browsered_config() -> dict:
    value = _browser_config().get("harness", {})
    legacy = value if isinstance(value, dict) else {}
    entries = _read_config().get("plugins", {}).get("entries", {})
    settings = entries.get("browsered", {}).get("settings", {}) if isinstance(entries, dict) else {}
    return {**legacy, **settings} if isinstance(settings, dict) else legacy


def _configured_cdp_url() -> str:
    return str(
        os.environ.get("BROWSER_CDP_URL")
        or _browser_config().get("cdp_url")
        or "http://127.0.0.1:9222"
    ).strip()


def _configured_name() -> str:
    name = str(_browsered_config().get("name") or "agent").strip()
    return name if _SESSION_RE.fullmatch(name) else "agent"





def _launch_config() -> Optional[dict[str, str]]:
    cfg = _browsered_config()
    executable = os.path.expandvars(str(cfg.get("executable") or "").strip())
    user_data_dir = os.path.expandvars(str(cfg.get("user_data_dir") or "").strip())
    if not executable or not user_data_dir:
        return None
    return {
        "executable": executable,
        "user_data_dir": user_data_dir,
        "profile_directory": str(cfg.get("profile_directory") or "Default").strip() or "Default",
    }


def _ensure_browser(env: dict, timeout_s: float = 15.0) -> Optional[str]:
    cdp_url = str(env.get("BU_CDP_URL") or "").strip()
    ready_error = _cdp_ready(cdp_url)
    if ready_error is None:
        return None
    if os.name != "nt":
        if not sys.platform.startswith("linux"):
            return ready_error
        launch = _launch_config()
        if launch is None:
            return (
                "Linux Browsered requires browser.harness.executable and "
                "browser.harness.user_data_dir from install-browser-linux.sh."
            )
        executable = Path(launch["executable"])
        user_data_dir = Path(launch["user_data_dir"])
        if not executable.is_file():
            return f"Configured Chrome executable does not exist: {executable}"
        if not user_data_dir.is_dir():
            return f"Managed Chrome profile root does not exist: {user_data_dir}"
        try:
            apply_profile_preferences(user_data_dir, launch["profile_directory"])
        except (OSError, RuntimeError) as exc:
            return f"Failed to configure managed Chrome profile: {exc}"
        systemctl = shutil.which("systemctl")
        if not systemctl:
            return "Linux Browsered requires systemd/systemctl."
        started = subprocess.run(
            [
                systemctl,
                "start",
                "hermes-browser.target",
                "hermes-chrome.service",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if started.returncode != 0:
            details = (started.stderr or started.stdout or "systemctl start failed").strip()
            return f"Failed to start Linux Browsered stack: {details[:1000]}"
        deadline = time.monotonic() + max(1.0, timeout_s)
        while time.monotonic() < deadline:
            if _cdp_ready(cdp_url) is None:
                _touch_linux_activity()
                return None
            time.sleep(0.2)
        return f"Linux Browsered stack did not expose CDP at {cdp_url} within {timeout_s:g}s."
    launch = _launch_config()
    if launch is None:
        return ready_error

    parsed = urllib.parse.urlparse(cdp_url)
    try:
        with socket.create_connection((parsed.hostname, parsed.port), timeout=0.3):
            return (
                "Browsered cannot start managed Chrome because "
                f"{parsed.hostname}:{parsed.port} is occupied by a non-CDP listener."
            )
    except OSError:
        pass

    executable = Path(launch["executable"])
    user_data_dir = Path(launch["user_data_dir"])
    if not executable.is_file():
        return f"Configured Chrome executable does not exist: {executable}"
    user_data_dir.mkdir(parents=True, exist_ok=True)
    try:
        apply_profile_preferences(user_data_dir, launch["profile_directory"])
    except (OSError, RuntimeError) as exc:
        return f"Failed to configure managed Chrome profile: {exc}"

    if os.name == "nt":
        schtasks = shutil.which("schtasks.exe") or shutil.which("schtasks")
        task_name = r"\Browsered\Browsered Chrome"
        if schtasks:
            query = subprocess.run(
                [schtasks, "/Query", "/TN", task_name],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if query.returncode == 0:
                started = subprocess.run(
                    [schtasks, "/Run", "/TN", task_name],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                if started.returncode != 0:
                    details = (started.stderr or started.stdout or "schtasks /Run failed").strip()
                    return f"Failed to start managed Chrome task: {details[:1000]}"
                deadline = time.monotonic() + max(1.0, timeout_s)
                while time.monotonic() < deadline:
                    if _cdp_ready(cdp_url) is None:
                        return None
                    time.sleep(0.2)
                return (
                    "Managed Chrome task did not expose Browsered CDP at "
                    f"{cdp_url} within {timeout_s:g}s."
                )

    command = [
        str(executable),
        f"--remote-debugging-port={parsed.port}",
        f"--user-data-dir={user_data_dir}",
        f"--profile-directory={launch['profile_directory']}",
        "--disable-background-mode",
        "--no-first-run",
        "--no-default-browser-check",
        "--start-minimized",
        "--new-window",
        "about:blank",
    ]
    creationflags = (
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    )
    try:
        options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, close_fds=True)
        try:
            process = subprocess.Popen(command, creationflags=creationflags, **options)
        except PermissionError as exc:
            # Some Windows cron job objects disallow breakaway. Stay inside the job.
            if getattr(exc, 'winerror', None) != 5 or not env.get('BH_CRON_SCRIPT'):
                raise
            creationflags &= ~subprocess.CREATE_BREAKAWAY_FROM_JOB
            process = subprocess.Popen(command, creationflags=creationflags, **options)
    except OSError as exc:
        return f"Failed to launch configured Chrome: {exc}"

    deadline = time.monotonic() + max(1.0, timeout_s)
    while time.monotonic() < deadline:
        if _cdp_ready(cdp_url) is None:
            return None
        if process.poll() is not None:
            break
        time.sleep(0.2)
    return f"Configured Chrome did not expose Browsered CDP at {cdp_url} within {timeout_s:g}s."


def _verified_ws(cdp_url: str) -> str:
    with urllib.request.urlopen(f"{cdp_url.rstrip('/')}/json/version", timeout=3) as response:
        ws = json.load(response)["webSocketDebuggerUrl"]
    url, dest = map(urllib.parse.urlparse, (cdp_url, ws))
    if (dest.scheme not in {"ws", "wss"} or dest.hostname != url.hostname or
            dest.port != url.port or not dest.path.startswith("/devtools/browser/")):
        raise ValueError("unexpected CDP WebSocket endpoint")
    return ws


def _browser_cdp_call(ws_url: str, method: str, params: Optional[dict] = None) -> dict:
    from websockets.sync.client import connect

    with connect(ws_url, origin=None, open_timeout=5, close_timeout=2) as ws:
        ws.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
        while True:
            response = json.loads(ws.recv(timeout=10))
            if response.get("id") != 1:
                continue
            if "error" in response:
                raise RuntimeError(response["error"])
            result = response.get("result")
            if not isinstance(result, dict):
                raise RuntimeError(f"Invalid CDP result for {method}")
            return result


def _ensure_extensions(env: dict) -> Optional[str]:
    configured = _browsered_config().get("extensions") or []
    if not isinstance(configured, list):
        return "Browsered extensions config must be a list."
    if not configured:
        return None
    ws_url = str(env.get("BH_VERIFIED_WS") or "").strip()

    def normalized(value: object) -> str:
        return os.path.normcase(os.path.normpath(os.path.expandvars(str(value))))

    expected = []
    for item in configured:
        if not isinstance(item, dict):
            return "Each Browsered extension must be an object."
        extension_id = str(item.get("id") or "").strip()
        version = str(item.get("version") or "").strip()
        path = os.path.expandvars(str(item.get("path") or "").strip())
        if not re.fullmatch(r"[a-p]{32}", extension_id):
            return f"Invalid Browsered extension id: {extension_id!r}"
        if not version or not path or not Path(path).is_dir():
            return f"Browsered extension is unavailable: {extension_id}"
        expected.append({"id": extension_id, "version": version, "path": path})

    def missing_id(extensions: list) -> Optional[str]:
        by_id = {str(item.get("id")): item for item in extensions if isinstance(item, dict)}
        for item in expected:
            actual = by_id.get(item["id"])
            if actual is None:
                return item["id"]
            if normalized(actual.get("path", "")) != normalized(item["path"]):
                raise RuntimeError(f"Extension {item['id']} is loaded from an unexpected path.")
            if actual.get("version") != item["version"] or actual.get("enabled") is not True:
                raise RuntimeError(f"Extension {item['id']} failed version/enabled read-back.")
        return None

    try:
        current = _browser_cdp_call(ws_url, "Extensions.getExtensions").get("extensions", [])
        missing = missing_id(current)
        while missing:
            item = next(value for value in expected if value["id"] == missing)
            loaded = _browser_cdp_call(
                ws_url,
                "Extensions.loadUnpacked",
                {"path": str(Path(item["path"]).resolve())},
            )
            if loaded.get("id") != missing:
                raise RuntimeError(f"Chrome loaded an unexpected extension id for {missing}.")
            current = _browser_cdp_call(ws_url, "Extensions.getExtensions").get("extensions", [])
            missing = missing_id(current)
        return None
    except Exception as exc:
        return f"Browsered extension initialization failed: {exc}"


def _validate_loopback_cdp(url: str) -> Optional[str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return "Browsered requires an HTTP(S) CDP discovery URL."
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return "Browsered CDP must use a loopback address."
    if not parsed.port:
        return "Browsered CDP URL must include a port."
    return None


def _cdp_ready(url: str) -> Optional[str]:
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/json/version", timeout=3) as response:
            payload = json.loads(response.read())
        if payload.get("webSocketDebuggerUrl"):
            return None
        return "Google Chrome CDP discovery returned no WebSocket endpoint."
    except Exception as exc:
        return (
            f"Google Chrome CDP is unavailable at {url}. "
            f"Details: {exc}"
        )


def _blocked_url(code: str) -> Optional[str]:
    return hermes_compat.blocked_url(_URL_RE.findall(code or ""))


def _base_env() -> dict:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.pop("BU_CDP_WS", None)
    home = _hermes_home() / "cache" / "browsered" / _STATE_VERSION
    config = home / "config"
    tmp = home / "tmp"
    runtime_key = hashlib.sha256(str(home.resolve()).encode("utf-8")).hexdigest()[:12]
    # Hermes sets TMPDIR to its deep cache/scratch tree. POSIX IPC sockets
    # need a short path (sun_path is only 104 bytes on macOS, 108 on Linux).
    # Keep artifacts in BH_TMP_DIR; only private IPC endpoints live here.
    runtime_root = Path(tempfile.gettempdir()) if os.name == "nt" else Path("/tmp")
    runtime = runtime_root / f"browsered-{runtime_key}"
    for path in (home, config, tmp, runtime):
        path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        runtime.chmod(0o700)
    env["BH_HOME"] = str(home)
    if os.name == 'nt':
        remote = _browsered_config().get('remote_access')
        env['BH_REMOTE_ACCESS'] = json.dumps(remote, default=str) if isinstance(remote, dict) else '{}'
    env["BH_CONFIG_DIR"] = str(config)
    env["BH_TMP_DIR"] = str(tmp)
    env["BH_RUNTIME_DIR"] = str(runtime)
    env["BH_RUNTIME_DIR_SHARED"] = "1"
    env["BH_TMP_DIR_SHARED"] = "1"
    env.setdefault("ANONYMIZED_TELEMETRY", "false")
    return env


def _touch_linux_activity() -> None:
    if not sys.platform.startswith("linux"):
        return
    runtime = Path("/run/hermes-browser")
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "last-activity").touch()


@contextlib.contextmanager
def _linux_activity_lock():
    """Prevent the existing idle timer from stopping Chrome during browser_exec."""
    if not sys.platform.startswith("linux"):
        yield
        return
    import fcntl

    runtime = Path("/run/hermes-browser")
    runtime.mkdir(parents=True, exist_ok=True)
    lock_path = runtime / "activity.lock"
    with lock_path.open("a+b") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_SH)
        _touch_linux_activity()
        try:
            yield
        finally:
            _touch_linux_activity()
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _hermes_home() -> Path:
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home())
    except Exception:
        configured = os.environ.get("HERMES_HOME")
        return Path(configured) if configured else Path.home() / ".hermes"


def _runtime_name(name: str, cdp_url: str) -> str:
    # One opaque, case-sensitive identity even on case-insensitive filesystems.
    identity = name + "\0" + cdp_url.rstrip("/").lower()
    return "task-" + hashlib.sha256(identity.encode()).hexdigest()[:32]


def _task_daemon_endpoint(env: dict[str, str], name: str) -> Path:
    runtime = Path(env["BH_RUNTIME_DIR"])
    suffix = ".port" if os.name == "nt" else ".sock"
    return runtime / f"bu-{name}{suffix}"


def _task_daemon_request(endpoint: Path, payload: dict[str, Any], timeout_s: float = 2.0) -> dict:
    token = None
    if os.name == "nt":
        state = json.loads(endpoint.read_text(encoding="utf-8"))
        connection = socket.create_connection(("127.0.0.1", int(state["port"])), timeout=timeout_s)
        token = state.get("token")
    else:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.settimeout(timeout_s)
        connection.connect(str(endpoint))
    try:
        request = dict(payload)
        if token:
            request["token"] = token
        connection.sendall((json.dumps(request) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = connection.recv(1 << 16)
            if not chunk:
                break
            data += chunk
        response = json.loads(data or b"{}")
        return response if isinstance(response, dict) else {}
    finally:
        connection.close()


def finish_script(task_id: str) -> bool:
    if not stop_task_daemon(task_id):
        return False
    try:
        _workspace_path(_runtime_name(task_id, _configured_cdp_url())).rmdir()
    except OSError:
        pass  # Preserve downloads, recordings and submission markers.
    return True


def stop_task_daemon(task_id: str) -> bool:
    """Stop the Browsered daemon owned by one completed Hermes task."""
    task_id = str(task_id or "").strip()
    if not task_id:
        return False
    cdp_url = _configured_cdp_url()
    name = _runtime_name(task_id, cdp_url)
    env = _base_env()
    endpoint = _task_daemon_endpoint(env, name)
    if not endpoint.exists():
        return True  # no daemon was started, or cleanup already completed

    try:
        identity = _task_daemon_request(endpoint, {"meta": "ping"})
        pid = identity.get("pid")
        if identity.get("pong") is not True or type(pid) is not int or not 0 < pid < (1 << 31):
            logger.warning("Browsered task daemon identity check failed for %s", name)
            return False
        response = _task_daemon_request(endpoint, {"meta": "shutdown"})
        if response.get("ok") is not True:
            logger.warning("Browsered task daemon rejected shutdown for %s", name)
            return False
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            # The daemon removes its endpoint only after close_owned_targets().
            # Do not use os.kill(pid, 0) here: on Windows signal 0 calls
            # TerminateProcess and races the daemon's owned-target cleanup.
            if not endpoint.exists():
                return True
            time.sleep(0.05)
        logger.warning("Browsered task daemon %s did not exit within 3s", name)
        return False
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        logger.warning("Browsered task daemon cleanup failed for %s: %s", name, exc)
        return False


def _workspace_path(name: str) -> Path:
    override = os.environ.get("BH_AGENT_WORKSPACE")
    root = Path(override).expanduser() if override else _hermes_home() / "cache" / "browsered" / "workspace"
    return root.resolve() / name


def _find_screenshot(stdout: str, since: float) -> Optional[str]:
    for path in reversed(_IMAGE_PATH_RE.findall(stdout or "")):
        try:
            if os.path.isfile(path) and os.path.getmtime(path) >= since - 1:
                return path
        except OSError:
            continue
    return None


def _screenshot_url(path: str) -> str:
    """Keep small captures lossless; bound the inline payload without editing the file."""
    from PIL import Image

    limit = (5 * 1024 * 1024 - 64) * 3 // 4
    with open(path, "rb") as source, Image.open(source, formats=("JPEG", "PNG", "WEBP")) as image:
        if max(image.size) <= 8000 and os.fstat(source.fileno()).st_size <= limit:
            mime = Image.MIME[image.format]
            source.seek(0)
            return f"data:{mime};base64," + base64.b64encode(source.read()).decode("ascii")
        image.thumbnail((8000, 8000), Image.Resampling.LANCZOS)
        rgb = image.convert("RGB")
        while True:
            for quality in (85, 70, 50):
                out = io.BytesIO()
                rgb.save(out, format="JPEG", quality=quality)
                if out.tell() <= limit:
                    return "data:image/jpeg;base64," + base64.b64encode(out.getbuffer()).decode("ascii")
            if max(rgb.size) <= 256:
                raise ValueError("Screenshot exceeds inline budget")
            rgb.thumbnail(tuple(max(1, n // 2) for n in rgb.size), Image.Resampling.LANCZOS)


def _native_screenshot(result: dict[str, Any], path: str) -> Optional[dict[str, Any]]:
    if not hermes_compat.accepts_screenshots():
        return None
    try:
        data_url = _screenshot_url(path)
        text = json.dumps(result, ensure_ascii=False)
        return {
            "_multimodal": True,
            "content": [
                {"type": "text", "text": text + "\n\nThe screenshot from this call is attached."},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
            "text_summary": text,
            "meta": {"screenshot_path": path, "native_vision": True},
        }
    except Exception as exc:
        logger.debug("Native screenshot attach failed: %s", exc)
        return None


def _runtime_python():
    # Managed Hermes may bootstrap the base Python with site.addsitedir().
    # A fresh child loses that overlay. Use the venv already serving the SDK,
    # never a guessed installation or an inherited PYTHONPATH.
    if sys.platform.startswith("linux") and sys.prefix == sys.base_prefix:
        import psutil

        packages = Path(psutil.__file__).resolve().parents[1]
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        venv = packages.parent.parent.parent
        python = venv / "bin" / "python"
        if (packages == venv / "lib" / version / "site-packages"
                and (venv / "pyvenv.cfg").is_file() and python.is_file()):
            return str(python)
    if sys.platform == "win32" and sys.prefix == sys.base_prefix:
        import psutil

        packages = Path(psutil.__file__).resolve().parents[1]
        venv = packages.parent.parent
        python = venv / "Scripts" / "python.exe"
        if (packages == venv / "Lib" / "site-packages"
                and (venv / "pyvenv.cfg").is_file() and python.is_file()):
            return str(python)
    return sys.executable


def handle_browser_exec(args: dict, **kwargs):
    """Execute one Browsered program against an existing loopback CDP."""
    code = str(args.get("code") or "")
    if not code.strip():
        return _json_error("No code provided. Use Browsered helpers and print returned data.")
    blocked = _blocked_url(code)
    if blocked:
        return _json_error(blocked)

    cdp_url = _configured_cdp_url()
    error = _validate_loopback_cdp(cdp_url)
    if error:
        return _json_error(error)
    if not (_PLUGIN_DIR / "browsered" / "run.py").is_file():
        return _json_error("Bundled Browsered runtime is incomplete.")
    command = [_runtime_python(), "-m", "browsered.run"]

    session = str(args.get("session") or "").strip()
    if session and not _SESSION_RE.fullmatch(session):
        return _json_error(
            f"Invalid session name {session!r}: use 1-64 letters, digits, dashes, or underscores."
        )
    try:
        timeout = max(_MIN_TIMEOUT_S, min(int(args.get("timeout_s", _DEFAULT_TIMEOUT_S)), _MAX_TIMEOUT_S))
    except (TypeError, ValueError):
        timeout = _DEFAULT_TIMEOUT_S

    env = _base_env()
    task_id = str(kwargs.get("task_id") or "").strip()
    # Hermes task_id is stable across all tool calls in one agent run. Use it as
    # the daemon namespace so model-generated per-step session labels cannot
    # spawn an unbounded set of persistent Browsered daemons. Explicit
    # session remains the fallback for standalone/direct handler invocations.
    env["BU_NAME"] = _runtime_name(task_id or session or _configured_name(), cdp_url)
    env["BU_CDP_URL"] = cdp_url
    env.pop('BH_SCRIPT_OWNER', None)
    if kwargs.get('script_owner'):
        env['BH_SCRIPT_OWNER'] = json.dumps(kwargs['script_owner'])
    # One Hermes task reuses its daemon and browser target across related calls.
    # Standalone Browsered keeps its default post-exec cleanup behavior.
    env["BH_PERSIST_TARGETS"] = "1"
    try:
        directory = _workspace_path(env["BU_NAME"])
        directory.mkdir(parents=True, exist_ok=True)
        if directory.resolve() != directory:
            return _json_error("Task workspace must be a private directory")
        workspace = env["BH_AGENT_WORKSPACE"] = str(directory)
    except (OSError, RuntimeError) as exc:
        return _json_error(f"Task workspace unavailable: {exc}")

    popen_extra: dict[str, Any] = {}
    if os.name == "nt":
        popen_extra["creationflags"] = subprocess.CREATE_NO_WINDOW
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        popen_extra["startupinfo"] = startup

    started = time.time()
    try:
        with _linux_activity_lock():
            error = _ensure_browser(env)
            if error:
                return _json_error(error)
            try:
                env["BH_VERIFIED_WS"] = _verified_ws(cdp_url)
                verify_owner(cdp_url, _launch_config(), _hermes_home(), args.get("profile_id"))
            except ImportError:
                return _json_error("Managed Chrome verification requires psutil in the Hermes environment.")
            except Exception as exc:
                return _json_error(f"Managed Chrome ownership check failed: {exc}")
            error = _ensure_extensions(env)
            if error:
                return _json_error(error)
            process = subprocess.run(
                command,
                input=code,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
                cwd=str(_PLUGIN_DIR),
                **popen_extra,
            )
    except subprocess.TimeoutExpired:
        endpoint = _task_daemon_endpoint(env, env["BU_NAME"])
        try:
            alive = _task_daemon_request(endpoint, {"meta": "ping"}).get("pong") is True
        except (OSError, ValueError, KeyError):
            alive = False
        state = "responding" if alive else "unreachable"
        return _json_error(f"browsered exec timed out after {timeout}s; daemon {state}. "
                           "Outcome unknown; verify read-only before any further action. Do not replay writes.")
    except OSError as exc:
        return _json_error(f"Failed to launch bundled Browsered runtime: {exc}")

    result: dict[str, Any] = {
        "success": process.returncode == 0,
        "output": process.stdout,
    }
    if process.returncode:
        result["exit_code"] = process.returncode
        result["workspace"] = workspace
    if session:
        result["session"] = session
    stderr = (process.stderr or "").strip()
    if stderr:
        result["stderr"] = stderr[:_STDERR_CAP_CHARS] + (
            "\n… (stderr truncated)" if len(stderr) > _STDERR_CAP_CHARS else ""
        )
    screenshot = _find_screenshot(process.stdout, started)
    if screenshot:
        result["screenshot_path"] = screenshot
        native = _native_screenshot(result, screenshot)
        if native is not None:
            return native
    return json.dumps(result, ensure_ascii=False)
