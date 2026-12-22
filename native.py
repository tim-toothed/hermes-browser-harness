"""Task-scoped routing for the installed Hermes browser_exec."""
import json
import os
import subprocess
import threading
import time

from . import tool as host
from .browser_owner import verify_owner

_lock = threading.RLock()


def _prepare(task, profile_id=None, *, scheduled=False):
    import psutil
    url = host._configured_cdp_url()
    error = host._validate_loopback_cdp(url)
    if error:
        raise ValueError(error)
    name = host._runtime_name(task, url)
    env = host._base_env()
    env.update(BU_NAME=name, BU_CDP_URL=url,
               BH_SCRIPT_OWNER=json.dumps([os.getpid(), psutil.Process().create_time()]))
    if scheduled:
        env['BH_CRON_SCRIPT'] = '1'
    error = host._ensure_browser(env)
    if error:
        raise RuntimeError(error)
    env['BH_VERIFIED_WS'] = host._verified_ws(url)
    try:
        verify_owner(url, host._launch_config(), host._hermes_home(), profile_id)
    except (KeyError, OSError, ValueError) as exc:
        if profile_id:
            raise ValueError('Cannot verify requested Chrome profile; check registry and active profile') from exc
        raise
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


def _first_navigation(code):
    import ast
    try:
        tree = ast.parse(code)
    except (SyntaxError, TypeError):
        return ''
    for stmt in tree.body:
        call = getattr(stmt, 'value', None)
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
            continue
        if call.func.id not in ('goto_url', 'new_tab'):
            continue
        value = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == 'url'), None)
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return value.value
        break
    return ''


def execute(args, task):
    from tools.registry import tool_error
    if not task or args.get('local'):
        return tool_error('Managed Chrome requires a task and the managed profile')
    try:
        with host._linux_activity_lock():
            args = dict(args)
            name, endpoint, url = _prepare(task, args.pop('profile_id', None))

            from .hermes_compat import dispatch, timeout
            budget = timeout(args)
            deadline = time.monotonic() + budget
            first = _first_navigation(args.get('code', ''))
            request = {'meta': 'admit', 'url': first, 'caller': os.getpid(), 'deadline': deadline}
            try:
                while True:
                    reply = host._task_daemon_request(endpoint, request)
                    if 'ready' not in reply:
                        return tool_error(reply.get('error', 'Site admission unavailable'))
                    if reply['ready']:
                        break
                    if time.monotonic() >= deadline:
                        return tool_error('Site queue timed out before execution')
                    time.sleep(.1)
                import math
                remaining = math.ceil(deadline - time.monotonic())
                if remaining < 1:
                    return tool_error('Site queue timed out before execution')
                return dispatch({**args, 'timeout_s': remaining}, task, name, url, endpoint, deadline)
            finally:
                try:
                    host._task_daemon_request(endpoint, {'meta': 'finish', 'url': first})
                except (OSError, ValueError):
                    host.logger.warning('Site queue cleanup unavailable for %s', name)
    except Exception as exc:  # noqa: BLE001 - host tool boundary
        return tool_error('Managed Chrome: ' + type(exc).__name__ + ': ' + str(exc).split('ws://')[0][:180])


def cleanup(task):
    if not task:
        return False
    name = host._runtime_name(task, host._configured_cdp_url())
    from .hermes_compat import stop_harness
    try:
        # Release owned tabs before Harness closes its last Chrome target.
        done = host.stop_task_daemon(task)
    finally:
        stop_harness(name, host)
    return done


def access(args, task):
    if not task:
        return json.dumps({'error': 'Task required'})
    import re
    import sys
    action = args.get('action')
    if action not in ('park', 'share', 'revoke', 'resume', 'leave_open'):
        return json.dumps({'error': 'Unknown access action'})
    if action in ('resume', 'revoke') and not re.fullmatch('[0-9a-f]{48}', str(args.get('handoff_id'))):
        return json.dumps({'error': 'Valid handoff_id required'})
    if sys.platform.startswith('linux') and action == 'revoke':
        return json.dumps(_broker_revoke(args.get('share_id')))
    meta = {'park': 'handoff', 'share': 'share', 'revoke': 'revoke',
            'resume': 'resume_handoff', 'leave_open': 'leave_open'}[action]
    _, endpoint, _ = _prepare(task, args.get('profile_id'))
    linux_share = action == 'share' and sys.platform.startswith('linux')
    result = host._task_daemon_request(endpoint, {
        'meta': 'handoff' if linux_share else meta, 'key': args.get('handoff_id'), 'ttl': 900}, 30)
    if linux_share and 'handoff_id' in result:
        result.update(_broker_share(result['handoff_id']))
    return json.dumps(result)


def _broker_post(path, payload):
    from http.client import HTTPConnection, HTTPException
    conn = HTTPConnection('127.0.0.1', 8790, timeout=15)
    try:
        conn.request('POST', '/v1/shares' + path, json.dumps(payload), {'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status in (200, 201):
            return json.loads(response.read())
    except (OSError, ValueError, HTTPException):
        return {}
    finally:
        conn.close()
    return {}


def _broker_share(key):
    reply = _broker_post('', {'kind': 'remote_access', 'handoff_id': key, 'ttl_seconds': 600})
    if all(reply.get(k) for k in ('public_url', 'share_id', 'otp', 'expires_at')):
        return {'url': reply['public_url'], 'share_id': reply['share_id'],
                'otp': reply['otp'], 'expires_at': reply['expires_at']}
    return {'error': 'Viewer unavailable; check broker before resuming the parked tab'}


def _broker_revoke(share_id):
    import re
    if not isinstance(share_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{24}', share_id):
        return {'error': 'Linux share_id required'}
    if _broker_post('/' + share_id + '/revoke', {}).get('revoked') is True:
        return {'status': 'revoked'}
    return {'error': 'Broker did not confirm revocation'}
