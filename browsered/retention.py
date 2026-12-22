"""Keep only completed managed daemon logs, independently per backend."""
import os
import re


def prune(tmp, runtime, keep=20):
    candidates = []
    for path in tmp.glob('bu-task-*.log'):
        name = path.stem[3:]
        if not re.fullmatch(r'task-[0-9a-f]{32}', name):
            continue
        try:
            pid = runtime / (path.stem + '.pid')
            endpoint = runtime / (path.stem + ('.port' if os.name == 'nt' else '.sock'))
            if not pid.exists() and not endpoint.exists() and not path.is_symlink():
                candidates.append((path.stat().st_mtime_ns, path, pid, endpoint))
        except OSError:
            continue
    for stamp, path, pid, endpoint in sorted(candidates, reverse=True)[keep:]:
        try:
            if not pid.exists() and not endpoint.exists() and path.stat().st_mtime_ns == stamp:
                path.unlink()
        except OSError:
            continue  # Concurrent shutdown or a log still open on Windows.
