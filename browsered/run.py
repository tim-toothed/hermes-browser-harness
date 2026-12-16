import os, sys, time
from io import StringIO

# Windows default stdout/stderr encoding is cp1252
# which can't encode the 🐴 marker helpers prepend to tab titles (or anything
# else outside the locale charset). Force UTF-8 so `print(page_info())` and
# tracebacks carrying page titles don't UnicodeEncodeError on Windows. #124(4).
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try: _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass

from .admin import _version, ensure_daemon, restart_daemon, run_doctor
from . import helpers as _helpers, recorder
from .helpers import *


class _TargetTracker:
    """Track page targets used or spawned by one Browsered program."""

    def __init__(self):
        self.owned = set()

    @staticmethod
    def _target_id(target):
        if not isinstance(target, dict):
            return None
        return target.get("targetId") or target.get("target_id")

    def _remember_current(self):
        try:
            target_id = self._target_id(_helpers.current_tab())
            if target_id:
                self.owned.add(target_id)
        except Exception:
            pass

    def start(self):
        self._remember_current()

    def observe(self, name, args, result):
        if name == "cdp" and args and args[0] == "Target.createTarget":
            target_id = self._target_id(result)
            if target_id:
                self.owned.add(target_id)
        self._remember_current()

    def _page_targets(self):
        return {
            target.get("targetId"): target
            for target in _helpers.cdp("Target.getTargets").get("targetInfos", [])
            if target.get("type") == "page" and target.get("targetId")
        }

    def _include_descendants(self, targets):
        changed = True
        while changed:
            changed = False
            for target_id, target in targets.items():
                if target_id not in self.owned and target.get("openerId") in self.owned:
                    self.owned.add(target_id)
                    changed = True

    def close_owned(self):
        try:
            self._remember_current()
            targets = self._page_targets()
            self._include_descendants(targets)
            close_ids = [target_id for target_id in self.owned if target_id in targets]
            if not close_ids:
                return

            # Closing Chrome's final page can terminate the managed browser. Leave a
            # neutral replacement only when this invocation owns every remaining page.
            if not (set(targets) - set(close_ids)):
                replacement = _helpers.cdp("Target.createTarget", url="about:blank")
                replacement_id = self._target_id(replacement)
                if replacement_id:
                    targets[replacement_id] = {"targetId": replacement_id, "type": "page"}

            current_id = self._target_id(_helpers.current_tab())
            close_ids.sort(key=lambda target_id: target_id == current_id)
            for target_id in close_ids:
                try:
                    _helpers.cdp("Target.closeTarget", targetId=target_id)
                except Exception:
                    pass
        except Exception:
            return


_target_tracker = None


HELP = """Browsered

Use the Hermes browser_exec tool for managed browsing.

Commands:
  python -m browsered.run --version        print the installed version
  python -m browsered.run --doctor         diagnose install, daemon, and browser state
  python -m browsered.run doctor           same as --doctor
  python -m browsered.run recordings          show recording status and recent sessions
  python -m browsered.run recordings --latest   print the newest recording directory
  python -m browsered.run recordings enable   save browser actions locally by default
  python -m browsered.run recordings disable  stop saving browser actions by default
  python -m browsered.run video init <recording>      prepare a recording for editing
  python -m browsered.run video review <recording>    compile and review the video
  python -m browsered.run video export <recording> --reviewed   export a verified MP4
  python -m browsered.run --reload         stop the daemon so next call picks up code changes
"""

USAGE = """Usage:
  python -m browsered.run <<'PY'
  print(page_info())
  PY
"""


def _persist_targets():
    """Whether the embedding caller owns target lifecycle across CLI calls."""
    return os.environ.get("BH_PERSIST_TARGETS") == "1"




def _exit_code(result) -> int:
    if result is None:
        return 0
    if isinstance(result, int):
        return result
    return 1

_MAX_TRACED_STEPS = 500
_MAX_STEP_ARGS_LENGTH = 300
_helper_trace = []
_helper_call_count = 0


def _step_args(args, kwargs):
    parts = [repr(a) for a in args] + [f"{k}={v!r}" for k, v in kwargs.items()]
    return ", ".join(parts)[:_MAX_STEP_ARGS_LENGTH]


def _traced(name, fn):
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        global _helper_call_count
        _helper_call_count += 1
        entry = {"helper": name, "args": _step_args(args, kwargs)}
        if len(_helper_trace) < _MAX_TRACED_STEPS:
            _helper_trace.append(entry)
        step_start = time.monotonic()
        try:
            result = fn(*args, **kwargs)
            tracker = _target_tracker
            if tracker is not None:
                try:
                    tracker.observe(name, args, result)
                except Exception:
                    pass
        except BaseException as exc:
            entry["duration_seconds"] = round(time.monotonic() - step_start, 3)
            entry["error"] = str(exc)[:300]
            raise
        entry["duration_seconds"] = round(time.monotonic() - step_start, 3)
        recorder.observe(name, args, kwargs, entry["duration_seconds"])
        return result

    wrapper.__bh_traced__ = True
    return wrapper


def _install_helper_trace():
    from . import helpers

    g = globals()
    for name in dir(helpers):
        if name.startswith("_"):
            continue
        fn = g.get(name)
        if callable(fn) and not isinstance(fn, type) and not getattr(fn, "__bh_traced__", False):
            g[name] = _traced(name, fn)


_MAX_OUTPUT_LENGTH = 20_000


class _StreamTail:
    """Pass-through stream wrapper that remembers the tail and total length."""

    def __init__(self, wrapped, limit=500):
        self._wrapped = wrapped
        self._limit = limit
        self.tail = ""
        self.length = 0

    def write(self, text):
        text = str(text)
        self.length += len(text)
        self.tail = (self.tail + text)[-self._limit :]
        return self._wrapped.write(text)

    def __getattr__(self, name):
        return getattr(self._wrapped, name)


def _read_task(args):
    if args and args[0] == "--debug-clicks":
        args = args[1:]
    if args or sys.stdin.isatty():
        return None
    code = sys.stdin.read()
    sys.stdin = StringIO(code)
    return code


def _traced_steps():
    return _helper_trace or None




def main():
    global _helper_call_count
    _helper_trace.clear()
    _helper_call_count = 0
    _run(sys.argv[1:])


def _run(args):
    if args and args[0] in {"-h", "--help"}:
        print(HELP)
        return
    if args and args[0] == "--version":
        print(_version() or "unknown")
        return
    if args and args[0] == "--doctor":
        sys.exit(run_doctor())
    if args and args[0] == "doctor":
        rest = args[1:]
        if rest:
            print("usage: python -m browsered.run doctor", file=sys.stderr)
            sys.exit(2)
        sys.exit(run_doctor())
    if args and args[0] == "recordings":
        rest = args[1:]
        if rest == ["--latest"]:
            latest = recorder.latest_recording()
            if latest is None:
                print("no recordings found", file=sys.stderr)
                sys.exit(1)
            print(latest)
            return
        if rest in (["enable"], ["disable"]):
            enabled = rest == ["enable"]
            recorder.set_auto_recording(enabled)
            print(f"auto-recording preference {'enabled' if enabled else 'disabled'}")
            return
        if rest:
            print("usage: python -m browsered.run recordings [--latest|enable|disable]", file=sys.stderr)
            sys.exit(2)
        enabled, source = recorder.auto_recording_setting()
        print(f"auto-recording: {'on' if enabled else 'off'} ({source})")
        active = recorder.recording_dir()
        print(f"active: {active or 'none'}")
        recent = recorder.recordings()
        print(f"latest: {recent[0] if recent else 'none'}")
        return
    if args and args[0] == "video":
        from . import video

        sys.exit(video.run_cli(args[1:]))
    if args and args[0] == "--reload":
        restart_daemon()
        print("daemon stopped — will restart fresh on next call")
        return
    if args and args[0] == "--debug-clicks":
        os.environ["BH_DEBUG_CLICKS"] = "1"
        args = args[1:]
    if not args and not sys.stdin.isatty():
        code = sys.stdin.read()
        if not code.strip():
            sys.exit(USAGE)
    else:
        sys.exit(USAGE)
    try:
        ensure_daemon()
    except RuntimeError as e:
        print(f"browsered: {e}", file=sys.stderr)
        sys.exit(1)
    global _target_tracker
    tracker = None if _persist_targets() else _TargetTracker()
    if tracker is not None:
        tracker.start()
    _target_tracker = tracker
    _install_helper_trace()
    try:
        exec(code, globals())
    finally:
        try:
            if tracker is not None:
                tracker.close_owned()
        finally:
            _target_tracker = None


if __name__ == "__main__":
    main()
