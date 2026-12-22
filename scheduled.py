"""One native Harness session per standalone Hermes cron process."""
import os
import sys
import uuid
from contextlib import contextmanager

from . import native
from . import tool as host


@contextmanager
def harness(*, profile_id=None, queue_timeout_s=900):
    """Yield the installed helpers directly. The scheduler owns the process deadline."""
    if type(queue_timeout_s) is not int or queue_timeout_s < 1:
        raise ValueError('queue_timeout_s must be a positive integer')
    if any(key in sys.modules for key in ('browser_harness.helpers', 'browser_harness._ipc',
                                          'browser_harness.admin')):
        raise RuntimeError('Use one harness context per standalone script, before importing Harness')
    from tools import browser_use_cli, browser_use_shot

    from .browsered import native_ipc

    task = 'cron-' + uuid.uuid4().hex
    with host._linux_activity_lock():
        previous = {}
        try:
            name, endpoint, url = native._prepare(task, profile_id, scheduled=True)
            workspace = host._workspace_path(name)
            workspace.mkdir(parents=True, exist_ok=True)
            env = browser_use_cli._base_subprocess_env()
            settings = {k: v for k, v in env.items() if k.startswith(('BH_RUNTIME_DIR', 'BH_TMP_DIR'))}
            settings.update(BU_NAME=name, BU_CDP_WS=url, BU_AUTOSPAWN='0',
                            BH_AGENT_WORKSPACE=str(workspace), BROWSERED_CONTROL=str(endpoint))
            previous = {k: os.environ.get(k) for k in (*settings, 'BU_CDP_URL')}
            os.environ.pop('BU_CDP_URL', None)
            os.environ.update(settings)
            reply = host._task_daemon_request(endpoint, {'meta': 'script', 'wait': queue_timeout_s})
            if not reply.get('ready'):
                raise RuntimeError('Browsered script admission unavailable')
            from browser_harness import admin, helpers

            child = {'BU_CDP_WS': url, 'BU_NAME': name}
            if sys.prefix == sys.base_prefix:
                from pathlib import Path

                child['PYTHONPATH'] = str(Path(helpers.__file__).resolve().parents[1])
            admin.ensure_daemon(env=child)
            native_ipc.DEADLINE = float('inf')
            native_ipc.install()
            browser_use_shot.install(helpers)
            native_ipc.install_capture(helpers, browser_use_shot, browser_use_shot.ACTIVATE_NEVER)
            yield helpers
        finally:
            failed = sys.exc_info()[0] is not None
            # Restore before cleanup: Hermes namespaces the daemon paths on every lookup.
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            if not native.cleanup(task) and not failed:
                raise RuntimeError('Browser cleanup incomplete; check result before retrying')
