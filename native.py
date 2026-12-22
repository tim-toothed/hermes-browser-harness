"""Task-scoped routing for the installed Hermes browser_exec."""
import json
import os
import subprocess
import threading
import time
from types import FunctionType

from . import tool as host

_lock = threading.RLock()


def _prepare(task):
    import psutil
    url = host._configured_cdp_url()
    error = host._validate_loopback_cdp(url)
    if error:
        raise ValueError(error)
    name = host._runtime_name(task, url)
    env = host._base_env()
    env.update(BU_NAME=name, BU_CDP_URL=url,
               BH_SCRIPT_OWNER=json.dumps([os.getpid(), psutil.Process().create_time()]))
    error = host._ensure_browser(env)
    if error:
        raise RuntimeError(error)
    env['BH_VERIFIED_WS'] = host._verified_ws(url)
    host.verify_owner(url, host._launch_config(), host._hermes_home(), None)
    error = host._ensure_extensions(env)
    if error:
        raise RuntimeError(error)
    endpoint = host._task_daemon_endpoint(env, name)
    with _lock:
        if not endpoint.exists():
            flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            child = subprocess.Popen([host._runtime_python(), '-m', 'browsered.proxy'],
                                     cwd=host._PLUGIN_DIR, env=env, creationflags=flags,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + 15
            while not endpoint.exists():
                if child.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('Browsered proxy startup failed')
                time.sleep(.05)
        state = host._task_daemon_request(endpoint, {'meta': 'proxy', 'endpoint': env['BH_VERIFIED_WS']})
        if not state.get('ws', '').startswith('ws://127.0.0.1:'):
            raise RuntimeError('Managed proxy unavailable')
        return name, endpoint, state['ws']


def _bind(fn, **bindings):
    # Per-call globals: no shared environment mutation or process-wide patches.
    import types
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


def execute(args, task):
    from tools import browser_use_cli as native
    from tools.registry import tool_error
    if not task or args.get('local'):
        return tool_error('Managed Chrome requires a task and the managed profile')
    try:
        with host._linux_activity_lock():
            name, endpoint, url = _prepare(task)

            # Queue an explicit first navigation before the harness starts its
            # short IPC timer. Never evaluate code or retry an executed block.
            import ast
            try:
                tree = ast.parse(args.get('code', ''))
            except SyntaxError:
                tree = ast.Module(body=[], type_ignores=[])
            for stmt in tree.body:
                call = getattr(stmt, 'value', None)
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                    continue
                if call.func.id not in ('goto_url', 'new_tab'):
                    continue
                if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
                    deadline = time.monotonic() + native._clamp_timeout(args.get('timeout_s', native._DEFAULT_TIMEOUT_S))
                    request = {'meta': 'admit', 'url': call.args[0].value, 'caller': os.getpid()}
                    while True:
                        reply = host._task_daemon_request(endpoint, request)
                        if 'ready' not in reply:
                            return tool_error('Site admission unavailable')
                        remaining = int(deadline - time.monotonic())
                        if remaining < 1:
                            return tool_error('Site queue timed out before execution')
                        if reply['ready']:
                            args = {**args, 'timeout_s': remaining}
                            break
                        time.sleep(.15)
                break

            def route(env, session, task_id, local, sidecar, key):
                env.pop('BU_CDP_URL', None)
                env.update(BU_CDP_WS=url, BU_NAME=name, BU_AUTOSPAWN='0')
                env[native._PRIVATE_BROWSER_SENTINEL] = '1'
                return env, None, False, native._live_generation()

            run = _bind(native.browser_exec, _route_exec_current=route,
                        _attach_vault_supervisor=lambda *_: None,
                        _record_driven_tab=lambda *_: None)
            handler = _bind(native._handle_browser_exec, browser_exec=run)
            return handler(args, task_id=task)
    except Exception as exc:
        return tool_error('Managed Chrome: ' + type(exc).__name__ + ': ' + str(exc).split('ws://')[0][:180])


def cleanup(task):
    if not task:
        return False
    from tools import browser_use_cli as native
    name = host._runtime_name(task, host._configured_cdp_url())
    env = native._base_subprocess_env()
    try:
        if env.get('BH_RUNTIME_DIR'):
            endpoint = host._task_daemon_endpoint(env, name)
            if endpoint.exists():
                host._task_daemon_request(endpoint, {'meta': 'shutdown'}, 5)
    finally:
        done = host.stop_task_daemon(task)
    return done


def access(args, task):
    if not task:
        return json.dumps({'error': 'Task required'})
    action = args['action']
    meta = {'park': 'handoff', 'share': 'share', 'revoke': 'revoke',
            'resume': 'resume_handoff', 'leave_open': 'leave_open'}[action]
    _, endpoint, _ = _prepare(task)
    return json.dumps(host._task_daemon_request(endpoint, {
        'meta': meta, 'key': args.get('handoff_id'), 'ttl': 900}, 30))
