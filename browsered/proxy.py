"""One loopback CDP endpoint per Hermes task. Chrome ownership stays in Browsered."""
import asyncio
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import closing
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

from websockets.asyncio.server import serve as listen

from cdp_use.client import CDPClient

from . import daemon as base


@cache
def _cookie_rules():
    root = Path(__file__).parent
    return ((root / 'autoconsent.js').read_text(encoding='utf-8'),
            json.loads((root / 'cookie_index.json').read_text(encoding='utf-8'))['domains'])


class Proxy(base.Daemon):
    async def start(self):
        self.stop = asyncio.Event()
        self.cdp = CDPClient(base.get_ws_url())
        await self.cdp.start()
        self.browser_key = hashlib.sha256(self.sites.browser.encode()).hexdigest()
        await self._recover_scripts()
        self.path = '/devtools/browser/' + secrets.token_hex(32)
        self.peers = {}
        self.initial = None
        self.deadline = 0.0
        self.script_wait = None
        self.admission = asyncio.Lock()
        original = self.cdp._event_registry.handle_event

        async def event(method, params, session_id=None):
            if method == 'Fetch.requestPaused' and session_id in self.frames:
                asyncio.create_task(base._silent(self._document_gate(params, session_id)))
                return
            if not self.parked and session_id:
                for peer, sessions in tuple(self.peers.items()):
                    if session_id in sessions:
                        await base._silent(peer.send(json.dumps({'method': method, 'params': params, 'sessionId': session_id})))
            if method == 'Page.loadEventFired' and session_id in self.frames and not self.parked:
                asyncio.create_task(base._silent(self._cookie_banner(session_id)))
            if method == 'Target.detachedFromTarget':
                sid = params.get('sessionId')
                self.frames.pop(sid, None)
                for sessions in self.peers.values():
                    sessions.pop(sid, None)
            await original(method, params, session_id)

        self.cdp._event_registry.handle_event = event

    def _record_tabs(self, ids):
        with closing(sqlite3.connect(self.sites.path, timeout=2)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS script_tabs ('
                       'browser TEXT, pid INTEGER, birth REAL, target TEXT, PRIMARY KEY(browser,target))')
            db.executemany('INSERT OR IGNORE INTO script_tabs VALUES (?,?,?,?)',
                           [(self.browser_key, self.sites.pid, self.sites.birth, tid) for tid in ids])

    async def _recover_scripts(self):
        # A scheduler tree kill destroys the proxy too. Recover only recorded tabs
        # in this same Chrome lifetime, never by URL, title or tab position.
        from .site_queue import alive
        if not self.sites.path.exists():
            return
        with closing(sqlite3.connect(self.sites.path, timeout=2)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='script_tabs'").fetchone():
                return
            rows = db.execute('SELECT browser,pid,birth,target FROM script_tabs WHERE browser=?',
                              (self.browser_key,)).fetchall()
            dead = [row for row in rows if not alive(row[1], row[2])]
            if not dead:
                return
            orphan = base.Daemon()
            orphan.cdp = self.cdp
            orphan.owned_target_ids = {row[3] for row in dead}
            await orphan.close_owned_targets()
            infos = (await self.cdp.send_raw('Target.getTargets'))['targetInfos']
            present = {info['targetId'] for info in infos}
            with db:
                db.executemany('DELETE FROM script_tabs WHERE browser=? AND pid=? AND birth=? AND target=?',
                               [row for row in dead if row[3] not in present])

    async def close_owned_targets(self):
        await super().close_owned_targets()
        if self.script_wait is not None and self.sites.path.exists():
            with closing(sqlite3.connect(self.sites.path, timeout=2)) as db, db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='script_tabs'").fetchone():
                    db.execute('DELETE FROM script_tabs WHERE browser=? AND pid=? AND birth=?',
                               (self.browser_key, self.sites.pid, self.sites.birth))

    async def handle(self, req):
        if req.get('meta') == 'proxy':
            check = await super().handle({**req, 'meta': 'check_browser'})
            if check.get('ready'):
                return {'ws': self.url}
            return check
        meta = req.get('meta')
        expected = base.ipc.expected_token()
        if expected is not None and req.get('token') != expected:
            raise ValueError('Unauthorized')
        if meta == 'script':
            if self.parked or self.peers or self.script_wait is not None:
                raise ValueError('Script requires a fresh task')
            self.script_wait = req['wait']
            self.deadline = float('inf')  # Cron owns the wall clock limit.
            return {'ready': True}
        if meta == 'waiting':
            return {'waiting': self.admission.locked() and base.time.monotonic() < self.deadline}
        if meta == 'finish':
            self.deadline = 0.0
            self.sites.cancel(req.get('url', ''))
            return {'ok': True}
        if meta == 'admit':
            if self.parked:
                return {'error': 'Tab under human control'}
            self.deadline = req['deadline']
            return {'ready': self.sites.admit(req['url'], req['caller'])}
        if meta in ('share', 'revoke'):
            from . import windows_remote
            if meta == 'revoke':
                return {'status': await asyncio.to_thread(windows_remote.revoke, req['key'])}
            windows_remote.settings()
            parked = await self.handle({**req, 'meta': 'handoff'})
            try:
                share = await asyncio.to_thread(windows_remote.share, parked['handoff_id'])
            except (RuntimeError, OSError, ValueError, KeyError):
                return {**parked, 'error': 'Viewer unavailable; tab parked for local access'}
            return {**parked, **share}
        if meta in ('handoff', 'leave_open'):
            if self.script_wait is not None:
                raise ValueError('Scheduled scripts cannot transfer tabs')
            result = await super().handle(req)
            for peer in tuple(self.peers):
                await peer.close()
            return result
        if meta == 'resume_handoff' and not self.owned_target_ids:
            try:
                result = await super().handle(req)
            except (FileNotFoundError, TypeError, ValueError):
                return {'error': 'Handoff unavailable, shared or expired'}
            if 'target_id' in result:
                self.initial = result['target_id']
                await self.cdp.send_raw('Target.detachFromTarget', {'sessionId': self.session})
                self.session = None
                return {'target_id': self.initial}
            return result
        if meta not in ('ping', 'shutdown', 'check_browser'):
            raise ValueError('Unsupported control or active task')
        return await super().handle(req)

    async def _cookie_banner(self, sid):
        # A single isolated, main-frame pass per load; never wait on the agent path.
        send = self.cdp.send_raw
        tree = await send('Page.getFrameTree', session_id=sid)
        frame = tree['frameTree']['frame']
        url = urlsplit(frame['url'])
        if url.scheme not in ('http', 'https') or not url.hostname or frame['id'] != self.frames.get(sid):
            return
        source, rules = await asyncio.to_thread(_cookie_rules)
        parts = url.hostname.split('.')
        selectors = [s for i in range(len(parts) - 1) for s in rules.get('.'.join(parts[i:]), ())]
        world = await send('Page.createIsolatedWorld', {
            'frameId': frame['id'], 'worldName': 'browsered.consent'}, session_id=sid)
        if self.parked or self.stop.is_set() or sid not in self.frames or base.time.monotonic() >= self.deadline:
            return
        options = json.dumps([True, True, url.hostname, selectors])
        await send('Runtime.evaluate', {
            'contextId': world['executionContextId'],
            'expression': f'({source})({options})', 'awaitPromise': True,
            'returnByValue': True}, session_id=sid)

    async def _wait_site(self, url):
        # The CLI keeps the original response socket open during site contention.
        if self.sites.admit(url, os.getpid(), enqueue=False):
            return True
        end = self.deadline
        async with self.admission:
            start = base.time.monotonic()
            if self.script_wait is not None:
                end = start + self.script_wait
            try:
                while not self.stop.is_set() and not self.parked and base.time.monotonic() < min(end, self.deadline):
                    if self.sites.admit(url, os.getpid()):
                        return True
                    await asyncio.sleep(.1)
                return False
            finally:
                if self.script_wait is not None:
                    self.script_wait = max(0, self.script_wait - (base.time.monotonic() - start))
                self.sites.cancel(url)

    async def _document_gate(self, params, sid):
        # Continue the original paused request once; never replay JS or a click.
        if self.frames.get(sid) == params.get('frameId'):
            try:
                granted = await self._wait_site(params['request']['url'])
            except (ValueError, RuntimeError, sqlite3.Error, OSError):
                granted = False
            if granted:
                return await super()._document_gate(params, sid)
            return await self.cdp.send_raw('Fetch.failRequest', {
                'requestId': params['requestId'], 'errorReason': 'BlockedByClient'}, session_id=sid)
        return await super()._document_gate(params, sid)

    async def targets(self):
        infos = (await self.cdp.send_raw('Target.getTargets'))['targetInfos']
        owned = self.owned_target_ids
        while True:
            before = len(owned)
            owned.update(i['targetId'] for i in infos if i.get('openerId') in owned
                         and i['type'] == 'page' and i['targetId'] not in self.parked)
            if len(owned) == before:
                return [i for i in infos if i['targetId'] in owned]

    async def command(self, msg, sessions):
        method = msg['method']
        params = msg.get('params') or {}
        sid = msg.get('sessionId')
        tid = params.get('targetId')
        if self.parked or self.stop.is_set():
            raise ValueError('Task unavailable')
        if sid and sid not in sessions:
            raise ValueError('Unknown session')
        if tid and tid not in self.owned_target_ids:
            raise ValueError('Target outside task')
        if method == 'Target.getTargets':
            return {'targetInfos': await self.targets()}
        if method == 'Target.createTarget':
            if self.initial and params.get('url') == 'about:blank':
                target, self.initial = self.initial, None
                return {'targetId': target}
            params = {'url': params['url'], 'background': True}
        elif method == 'Target.detachFromTarget':
            if params.get('sessionId') not in sessions:
                raise ValueError('Unknown session')
        elif method in ('Target.attachToTarget', 'Target.activateTarget', 'Target.closeTarget', 'Target.getTargetInfo'):
            if not tid:
                raise ValueError('Explicit target required')
        elif method == 'Browser.getWindowForTarget' and tid:
            pass
        elif method != 'Browser.getVersion' and (not sid or method.split('.')[0] not in {
                'Page', 'Runtime', 'DOM', 'DOMSnapshot', 'Input', 'Network', 'Emulation',
                'Accessibility', 'CSS', 'Log', 'Performance', 'Overlay', 'Debugger', 'IO'}):
            raise ValueError('Unsupported task command')
        if method in ('Page.navigate', 'Target.createTarget', 'Target.attachToTarget', 'Target.activateTarget'):
            url = params.get('url') if not tid else (await self.cdp.send_raw(
                'Target.getTargetInfo', {'targetId': tid}))['targetInfo']['url']
            if not await self._wait_site(url):
                raise ValueError('Site busy; navigation was not sent')
        if method == 'Target.attachToTarget':
            params = {'targetId': tid, 'flatten': True}
        target = sessions.get(sid)
        try:
            result = await self.cdp.send_raw(method, params, session_id=sid)
        except Exception as exc:
            # Native Harness treats this exact CDP error as permission to replay
            # on its fallback tab. Allow recovery only while the original exists.
            if not target or 'Session with given id not found' not in str(exc):
                raise
            if not any(t['targetId'] == target for t in await self.targets()):
                raise ValueError('Original tab closed; command not replayed') from None
            raise
        if method == 'Target.createTarget':
            self.owned_target_ids.add(result['targetId'])
            if self.script_wait is not None:
                self._record_tabs([result['targetId']])
        elif method == 'Target.attachToTarget':
            attached = result['sessionId']
            try:
                await self._guard_documents(attached)
            except Exception:
                await self.cdp.send_raw('Target.detachFromTarget', {'sessionId': attached})
                raise
            sessions[attached] = tid
            self.session, self.target_id = attached, tid
        elif method == 'Target.detachFromTarget':
            sessions.pop(params['sessionId'], None)
        elif method == 'Target.closeTarget' and result.get('success'):
            self.owned_target_ids.discard(tid)
        elif sid:
            self.session, self.target_id = sid, sessions.get(sid)
        return result

    async def relay(self, peer):
        if peer.request.path != self.path:
            await peer.close(1008)
            return
        sessions = self.peers[peer] = {}
        try:
            async for raw in peer:
                msg = json.loads(raw)
                response = {'id': msg['id']}
                if 'sessionId' in msg:
                    response['sessionId'] = msg['sessionId']
                try:
                    response['result'] = await self.command(msg, sessions)
                except Exception as exc:  # noqa: BLE001 - isolate CDP command errors
                    response['error'] = {'code': -32000, 'message': str(exc)}
                await peer.send(json.dumps(response))
        finally:
            self.peers.pop(peer, None)
            for sid in tuple(sessions):
                await base._silent(self.cdp.send_raw('Target.detachFromTarget', {'sessionId': sid}))


async def main():
    proxy = Proxy()
    await proxy.start()
    async with listen(proxy.relay, '127.0.0.1', 0, origins=[None], max_size=32 << 20) as server:
        proxy.url = f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}{proxy.path}'
        await base.serve(proxy)


if __name__ == '__main__':
    try:
        asyncio.run(main())
    finally:
        try:
            base.ipc.prune_task_logs()
        except OSError:
            pass
