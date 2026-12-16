"""Short-lived, single-use custody of a managed Chrome tab between tasks."""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from urllib.request import urlopen

from . import _ipc as ipc


def location(key):
    if not re.fullmatch(r"[0-9a-f]{48}", key):
        raise ValueError("Invalid handoff ID")
    base = Path(os.environ["BH_HOME"]) / "handoffs"
    if sys.platform.startswith("linux") and os.geteuid() == 0:
        base = Path("/run/hermes-browser/handoffs")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    return base / key


def endpoint():
    return os.environ["BU_CDP_URL"].rstrip("/")


def park(target, ttl):
    if type(ttl) is not int or not 1 <= ttl <= 1800:
        raise ValueError("TTL must be 1..1800 seconds")
    key = secrets.token_hex(24)
    path = location(key)
    expires = time.time() + ttl
    try:
        with path.open("x") as out:
            json.dump(dict(target=target, endpoint=endpoint(), expires=expires,
                           home=os.environ["BH_HOME"]), out)
        subprocess.Popen([sys.executable, "-m", __name__, key, str(expires), target], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **ipc.spawn_kwargs())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {"handoff_id": key, "expires_at": expires}


def read(key):
    data = json.loads(location(key).read_text())
    if data["endpoint"] != endpoint() or data["home"] != os.environ["BH_HOME"]:
        raise ValueError("Wrong browser or profile")
    return data


def expire(key):
    try:
        data = dict(expires=float(sys.argv[2]), target=sys.argv[3])
        path = location(key)
        shared = path.with_suffix(".shared")
        # A revoke can move shared back to path between probes.
        while path.exists() or shared.exists() or path.exists():
            delay = data["expires"] - time.time()
            if delay <= 0:
                try:
                    path.unlink()  # Only the winner of the race with resume owns the tab.
                except FileNotFoundError:
                    try:
                        shared.unlink()
                    except FileNotFoundError:
                        path.unlink()  # Concurrent revoke may have returned custody.
                with urlopen(endpoint() + "/json/close/" + data["target"], timeout=5):
                    return
            time.sleep(min(delay, 2))
    except FileNotFoundError:
        return


if __name__ == "__main__":
    expire(sys.argv[1])
