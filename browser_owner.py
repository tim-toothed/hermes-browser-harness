"""Verify the OS listener before allowing the managed Browsered to attach."""
import json
from pathlib import Path
from urllib.parse import urlparse
import sys


def _flag(argv, name, default=None):
    values = [arg.split("=", 1)[1] for arg in argv if arg.startswith(name + "=")]
    if len(values) > 1 or name in argv:
        raise ValueError(f"ambiguous Chrome flag: {name}")
    return values[0] if values else default


def _profile_root(launch, home, profile_id):
    root = Path(launch["user_data_dir"]).resolve()
    registry = home / "skills/browser-harness/browser-profiles.json"
    if sys.platform.startswith("linux") and (home / "data/browsered/browser-profiles.json").exists():
        registry = home / "data/browsered/browser-profiles.json"
    state = Path("/run/hermes-browser/selected-profile.json")
    selected = None
    if sys.platform.startswith("linux") and state.exists():
        selected = json.loads(state.read_text(encoding="utf-8"))
        if profile_id and profile_id != selected["profile_id"]:
            raise ValueError("different Linux profile selected")
        profile_id = selected["profile_id"]
    if profile_id:
        profiles = json.loads(registry.read_text(encoding="utf-8"))["profiles"]
        root = Path(profiles[profile_id]["user_data_dir"]).resolve()
        if selected and Path(selected["user_data_dir"]).resolve() != root:
            raise ValueError("profile registry disagrees with Linux selection")
    return root


def verify_owner(url, launch, home, profile_id=None):
    import psutil

    if not launch:
        raise ValueError("managed Chrome launch settings missing")
    addr = urlparse(url)
    hosts = {addr.hostname} if addr.hostname != "localhost" else {"::1", "127.0.0.1"}
    owners = {c.pid for c in psutil.net_connections(kind="tcp")
              if c.status == psutil.CONN_LISTEN and c.laddr.port == addr.port
              and c.laddr.ip in hosts | {"0.0.0.0", "::"}}
    if len(owners) != 1 or None in owners:
        raise ValueError("cannot identify a unique CDP listener")
    process = psutil.Process(owners.pop())
    exe = Path(launch["executable"]).resolve(strict=True)
    if sys.platform.startswith("linux") and exe.name in {"google-chrome", "google-chrome-stable"}:
        # Google's shell launcher execs the adjacent chrome binary.
        exe = exe.with_name("chrome")
    if not exe.samefile(process.exe()):
        raise ValueError("unexpected Chrome executable")
    args = process.cmdline()[1:]
    if _flag(args, "--remote-debugging-port") != str(addr.port):
        raise ValueError("Chrome debugging port mismatch")
    root = _profile_root(launch, home, profile_id)
    actual = _flag(args, "--user-data-dir")
    if not actual or not Path(actual).is_absolute() or not root.samefile(actual):
        raise ValueError("Chrome user-data-dir mismatch")
    profile = _flag(args, "--profile-directory")
    if profile is None and sys.platform.startswith("linux"):
        state = root / "Local State"
        local = json.loads(state.read_text(encoding="utf-8")) if state.exists() else {}
        profile = local.get("profile", {}).get("last_used") or "Default"
    if profile != launch["profile_directory"]:
        raise ValueError("Chrome profile-directory mismatch")
    if not process.is_running():
        raise ValueError("Chrome exited during owner check")
