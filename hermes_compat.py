"""Host policy boundaries without equivalent public plugin APIs.

Keep these imports visible to Hermes validation. Do not duplicate policy or
infer the active model from static config (routing can change per turn).
"""
import logging

logger = logging.getLogger(__name__)


def blocked_url(urls):
    if not urls:
        return None
    try:
        from tools.browser_url_policy import evaluate_url_safety

        for url in urls:
            decision = evaluate_url_safety(url)
            if decision is not None:
                return decision.get("error") or "Blocked: unsafe URL"
    except Exception as exc:  # noqa: BLE001 - policy boundary fails closed
        logger.warning("Hermes URL policy unavailable: %s", type(exc).__name__)
        return "Blocked: Hermes URL policy unavailable; check host compatibility."
    return None


def accepts_screenshots():
    try:
        from tools.vision_tools import _should_use_native_vision_fast_path

        return _should_use_native_vision_fast_path() is True
    except Exception as exc:  # noqa: BLE001 - optional host feature
        logger.warning("Hermes vision routing unavailable: %s", type(exc).__name__)
        return False

def _bind(fn, **bindings):
    # Per-call globals: no shared environment mutation or process-wide patches.
    import types
    from types import FunctionType
    names = set(fn.__code__.co_names)
    for nested in fn.__code__.co_consts:
        if isinstance(nested, types.CodeType):
            names.update(nested.co_names)
    if not bindings.keys() <= names:
        raise RuntimeError('Unsupported Hermes browser adapter version')
    bound = FunctionType(fn.__code__, {**fn.__globals__, **bindings}, fn.__name__,
                         fn.__defaults__, fn.__closure__)
    bound.__kwdefaults__ = fn.__kwdefaults__
    return bound


def timeout(args):
    from tools import browser_use_cli as native
    return native._clamp_timeout(args.get('timeout_s', native._DEFAULT_TIMEOUT_S))


def dispatch(args, task, name, url, endpoint, deadline):
    import os
    from pathlib import Path

    from tools import browser_use_cli as native
    def route(env, session, task_id, local, sidecar, key):
        env.pop('BU_CDP_URL', None)
        env.update(BROWSERED_CONTROL=str(endpoint), BROWSERED_DEADLINE=str(deadline),
                   BH_IPC_TIMEOUT=os.environ.get('BH_IPC_TIMEOUT', '30'))
        env.update(BU_CDP_WS=url, BU_NAME=name, BU_AUTOSPAWN='0')
        env[native._PRIVATE_BROWSER_SENTINEL] = '1'
        return env, None, False, native._live_generation()

    def launch(cmd, code, env, timeout):
        if len(cmd) != 3 or cmd[1] != '-c' or 'browser_harness.run' not in cmd[2]:
            raise RuntimeError('Unsupported Hermes Harness launcher')
        adapter = Path(__file__).with_name('browsered') / 'native_ipc.py'
        prefix = f"import runpy; runpy.run_path({str(adapter)!r}, run_name='__main__')\n"
        launcher = cmd[2]
        if 'shot.install(browser_harness.helpers,' in launcher:
            prefix = prefix.replace('runpy.run_path', '_adapter = runpy.run_path')
            launcher = launcher.replace('shot.install(browser_harness.helpers,',
                                        '_install(browser_harness.helpers,')
            prefix += ("def _install(helpers, activate):\n"
                       "    shot.install(helpers, activate=activate)\n"
                       "    _adapter['install_capture'](helpers, shot, activate)\n")
        return native._run_cli_killing_process_group([*cmd[:2], prefix + launcher], code, env, timeout)

    run = _bind(native.browser_exec, _route_exec_current=route,
                _run_cli_killing_process_group=launch,
                _attach_vault_supervisor=lambda *_: None,
                _record_driven_tab=lambda *_: None)
    handler = _bind(native._handle_browser_exec, browser_exec=run)
    return handler(args, task_id=task)


def stop_harness(name, host):
    from tools import browser_use_cli as native
    env = native._base_subprocess_env()
    env['BU_NAME'] = name
    endpoint = host._task_daemon_endpoint(env, name)
    if endpoint.exists():
        host._task_daemon_request(endpoint, {'meta': 'shutdown'}, 5)
    if env.get('BH_TMP_DIR_SHARED') == env.get('BH_RUNTIME_DIR_SHARED') == '1':
        import time
        from pathlib import Path

        from .browsered.retention import prune

        # Native shutdown acknowledges before removing its endpoint and PID.
        until = time.monotonic() + 1
        while time.monotonic() < until and (endpoint.exists() or endpoint.with_suffix('.pid').exists()):
            time.sleep(.025)
        try:
            prune(Path(env['BH_TMP_DIR']), Path(env['BH_RUNTIME_DIR']))
        except OSError:
            pass
    with native._driven_daemons_lock:
        native._driven_daemons.pop(native.daemon_identity(env), None)
