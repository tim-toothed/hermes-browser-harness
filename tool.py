"""Managed Chrome startup, ownership and proxy lifecycle."""

from __future__ import annotations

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

from .chrome_preferences import apply_profile_preferences

logger = logging.getLogger(__name__)

_PLUGIN_DIR = Path(__file__).resolve().parent
_STATE_VERSION = "plugin-1.5.2-runtime-0.1.9-host"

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
