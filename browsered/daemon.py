"""CDP WS holder + IPC relay (Unix socket on POSIX, TCP loopback on Windows). One daemon per BU_NAME."""
import asyncio, json, os, sys, time, urllib.error, urllib.request
from urllib.parse import urlparse
from collections import deque

from . import _ipc as ipc
from . import handoff
from cdp_use.client import CDPClient

NAME = os.environ.get("BU_NAME", "default")
SOCK = ipc.sock_addr(NAME)
LOG = str(ipc.log_path(NAME))
PID = str(ipc.pid_path(NAME))
BUF = 500
INTERNAL = ("chrome://", "chrome-untrusted://", "devtools://", "chrome-extension://", "about:")


def log(msg):
    open(LOG, "a", encoding="utf-8", errors="replace").write(f"{msg}\n")


async def _silent(coro):
    try:
        await coro
    except Exception:
        pass


BROWSER_KIND = "cdp"


def get_ws_url():
    url = os.environ.get("BU_CDP_URL", "").rstrip("/")
    parsed = urlparse(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.port or
            parsed.hostname not in {"127.0.0.1", "localhost", "::1"}):
        raise RuntimeError("Managed loopback CDP endpoint required")
    with urllib.request.urlopen(url + "/json/version", timeout=5) as response:
        ws = json.load(response)["webSocketDebuggerUrl"]
    dest = urlparse(ws)
    if dest.scheme not in {"ws", "wss"} or (dest.hostname, dest.port) != (parsed.hostname, parsed.port):
        raise RuntimeError("CDP WebSocket does not belong to configured endpoint")
    if ws != os.environ.get("BH_VERIFIED_WS"):
        raise RuntimeError("Managed Chrome changed after verification")
    return ws


def is_real_page(t):
    return t["type"] == "page" and not t.get("url", "").startswith(INTERNAL)


class Daemon:
    def __init__(self):
        self.cdp = None
        self.session = None
        self.target_id = None
        self.dedicated_target_id = None
        self.owned_target_ids = set()
        self.parked = set()
        self._dedicated_target_lock = asyncio.Lock()
        self._session_state_lock = asyncio.Lock()
        self._session_replacements = {}
        self.frames = {}
        from .site_queue import SiteQueue
        self.sites = SiteQueue(ipc._RUNTIME)
        self.events = deque(maxlen=BUF)
        self.dialog = None
        self.stop = None  # asyncio.Event, set inside start()

    async def attach_first_page(self, replaces_session=None, enable_domains=True):
        """Attach to a real page (or any page). Sets self.session. Returns attached target or None."""
        targets = (await self.cdp.send_raw("Target.getTargets"))["targetInfos"]
        pages_by_id = {t["targetId"]: t for t in targets if t["type"] == "page"}
        # A stale CDP session does not necessarily mean its tab disappeared.
        # Reattach to the current tab first, then the daemon's dedicated tab.
        page = pages_by_id.get(self.target_id) or pages_by_id.get(self.dedicated_target_id)
        if page is None:
            # Two stale IPC requests can recover concurrently. Recheck
            # inside a narrow lock so they share one replacement tab.
            async with self._dedicated_target_lock:
                refreshed = (await self.cdp.send_raw("Target.getTargets"))["targetInfos"]
                pages_by_id = {t["targetId"]: t for t in refreshed if t["type"] == "page"}
                page = pages_by_id.get(self.target_id) or pages_by_id.get(self.dedicated_target_id)
                if page is None:
                    tid = (await self.cdp.send_raw(
                        "Target.createTarget", {"url": "about:blank", "background": True}
                    ))["targetId"]
                    self.dedicated_target_id = tid
                    self.owned_target_ids.add(tid)
                    log(f"named daemon {NAME}: created dedicated tab ({tid})")
                    page = {"targetId": tid, "url": "about:blank", "type": "page"}
        tid = page["targetId"]
        self.session = (await self.cdp.send_raw(
            "Target.attachToTarget", {"targetId": tid, "flatten": True}
        ))["sessionId"]
        # A fallback page is ready for inspection, never for replaying the old command.
        if tid == self.target_id:
            self._record_session_replacement(replaces_session, self.session)
        self.target_id = tid
        self.page_url = page.get('url', '')
        log(f"attached {tid} ({page.get('url','')[:80]}) session={self.session}")
        if enable_domains:
            await self._enable_default_domains(self.session)
        return page

    async def _enable_default_domains(self, session_id):
        """Enable Page/DOM/Runtime/Network on a CDP session.

        Used by both initial attach and switch_tab (called after switch_tab/
        new_tab). Without this, helpers that depend on Network.* events —
        notably wait_for_network_idle() — silently stop receiving events
        after a tab switch, because each fresh CDP session starts with all
        domains disabled.

        Runs the four enables in parallel via gather so the worst-case time is
        bounded by a single CDP round trip rather than four sequential ones —
        important on the switch_tab path, where the helper's IPC socket has
        a 5s read timeout.
        """
        async def enable_one(d):
            try:
                await asyncio.wait_for(
                    self.cdp.send_raw(f"{d}.enable", session_id=session_id),
                    timeout=4,
                )
            except Exception as e:
                log(f"enable {d} on {session_id}: {e}")
        if session_id not in self.frames:
            await self._guard_documents(session_id)
        await asyncio.gather(*(enable_one(d) for d in ("Page", "DOM", "Runtime", "Network")))

    async def _document_gate(self, params, sid):
        # Never replay a navigation already dispatched. Refuse a busy destination
        # before sending the redirected request, without leaving a FIFO ticket.
        command = 'Fetch.continueRequest'
        args = {'requestId': params['requestId']}
        try:
            if self.frames.get(sid) == params.get('frameId'):
                url = params['request']['url']
                if not self.sites.admit(url, os.getpid(), enqueue=False):
                    command = 'Fetch.failRequest'
        except Exception as exc:
            log(f'Document admission failed: {type(exc).__name__}')
            command = 'Fetch.failRequest'
        if command == 'Fetch.failRequest':
            args['errorReason'] = 'BlockedByClient'
        await self.cdp.send_raw(command, args, session_id=sid)

    async def _guard_documents(self, sid):
        tree = await self.cdp.send_raw('Page.getFrameTree', session_id=sid)
        frame = tree['frameTree']['frame']['id']
        self.frames[sid] = frame
        await self.cdp.send_raw('Fetch.enable', {'patterns': [
            {'resourceType': 'Document', 'requestStage': 'Request'}]}, session_id=sid)

    def _record_session_replacement(self, stale_session, replacement_session):
        """Remember which recovered session still controls the same tab."""
        if not stale_session or not replacement_session or stale_session == replacement_session:
            return
        # Preserve chains so requests delayed across multiple recoveries still
        # land on their original tab, never whichever tab is current now.
        for source, replacement in list(self._session_replacements.items()):
            if replacement == stale_session:
                self._session_replacements[source] = replacement_session
        self._session_replacements[stale_session] = replacement_session
        while len(self._session_replacements) > 32:
            self._session_replacements.pop(next(iter(self._session_replacements)))

    async def start(self):
        self.stop = asyncio.Event()
        url = get_ws_url()
        self.cdp = CDPClient(url)
        await self.cdp.start()
        orig = self.cdp._event_registry.handle_event
        mark_js = "if(!document.title.startsWith('\U0001F434'))document.title='\U0001F434 '+document.title"
        async def tap(method, params, session_id=None):
            if method == 'Fetch.requestPaused' and session_id in self.frames:
                asyncio.create_task(_silent(self._document_gate(params, session_id)))
                return
            if method == 'Target.detachedFromTarget':
                self.frames.pop(params.get('sessionId'), None)
            if self.parked:
                return await orig(method, params, session_id)
            self.events.append({"method": method, "params": params, "session_id": session_id})
            if method == 'Page.frameNavigated' and session_id == self.session and not params['frame'].get('parentId'):
                self.page_url = params['frame']['url']
            if method == "Page.javascriptDialogOpening":
                self.dialog = params
            elif method == "Page.javascriptDialogClosed":
                self.dialog = None
            elif method in ("Page.loadEventFired", "Page.domContentEventFired"):
                asyncio.create_task(_silent(asyncio.wait_for(self.cdp.send_raw("Runtime.evaluate", {"expression": mark_js}, session_id=self.session), timeout=2)))
            return await orig(method, params, session_id)
        self.cdp._event_registry.handle_event = tap
        await self.attach_first_page()

    async def handle(self, req):
        # Token guard for Windows TCP loopback: any local process can otherwise
        # connect and issue CDP commands. expected_token() is None on POSIX so
        # this check is a no-op there (AF_UNIX + chmod 600 is the boundary).
        expected = ipc.expected_token()
        if expected is not None and req.get("token") != expected:
            return {"error": "unauthorized"}
        meta = req.get("meta")
        # Liveness probe — lets clients confirm the listener is actually this
        # daemon and not an unrelated process that reused our port post-crash.
        # `pid` lets restart_daemon() verify the live daemon's identity before
        # signaling — protects against SIGTERM-by-stale-pid-file after PID reuse.
        if meta == "ping":        return {"pong": True, "pid": os.getpid(), "browser_kind": BROWSER_KIND}
        if meta == "check_browser":
            if req.get("endpoint") != os.environ.get("BH_VERIFIED_WS"):
                return {"mismatch": True}
            if not self.parked:
                await self.cdp.send_raw("Browser.getVersion")
            return {"ready": True}
        if meta == "shutdown":
            self.stop.set()
            return {"ok": True}
        if self.parked:
            raise RuntimeError("Manual handoff active; finish this turn")
        if meta == 'account':
            if not self.page_url.startswith(('http:', 'https:')):
                raise ValueError('Navigate to the site first')
            return {'acquired': self.sites.admit(self.page_url, req['caller'])}
        if meta in ("handoff", "leave_open"):
            return await self._handoff(meta, req)
        if meta in ("resume_handoff", "switch_tab"):
            return await self._select_tab(meta, req)
        if meta == "drain_events":
            out = list(self.events); self.events.clear()
            return {"events": out}
        if meta == "session":     return {"session_id": self.session}
        if meta == "current_tab":
            # Resolve the attached page's target info server-side. Helpers can't
            # send Target.getTargetInfo themselves: daemon strips session_id for
            # any Target.* method (browser-level call), and without a targetId
            # Chrome silently returns the *browser* target.
            if not self.target_id:
                return {"error": "not_attached"}
            try:
                info = (await self.cdp.send_raw("Target.getTargetInfo", {"targetId": self.target_id}))["targetInfo"]
            except Exception:
                return {"error": "cdp_disconnected"}
            return {"targetId": info.get("targetId"), "url": info.get("url", ""), "title": info.get("title", "")}
        if meta == "connection_status":
            if not self.target_id:
                return {"error": "not_attached"}
            try:
                info = (await self.cdp.send_raw("Target.getTargetInfo", {"targetId": self.target_id}))["targetInfo"]
            except Exception:
                return {"error": "cdp_disconnected"}
            page = None
            if is_real_page(info):
                page = {
                    "targetId": info.get("targetId"),
                    "title": info.get("title") or "(untitled)",
                    "url": info.get("url") or "",
                }
            return {"target_id": self.target_id, "session_id": self.session, "page": page}
        if meta == "pending_dialog": return {"dialog": self.dialog}

        return await self._dispatch(req)

    async def _handoff(self, meta, req):
        if meta == "leave_open" and sys.platform != "win32":
            raise ValueError("Local tab release requires Windows")
        async with self._session_state_lock:
            tid = self.target_id
            if NAME == "default" or tid not in self.owned_target_ids:
                raise ValueError("Only a task-owned tab can be handed off")
            await self.cdp.send_raw("Target.activateTarget", {"targetId": tid})
            if sys.platform == "win32":
                window = await self.cdp.send_raw("Browser.getWindowForTarget", {"targetId": tid})
                if window["bounds"].get("windowState") == "minimized":
                    await self.cdp.send_raw("Browser.setWindowBounds", {
                        "windowId": window["windowId"], "bounds": {"windowState": "normal"}})
            await self.cdp.send_raw("Page.bringToFront", session_id=self.session)
            await self.cdp.send_raw("Target.detachFromTarget", {"sessionId": self.session})
            try:
                if meta == "leave_open":
                    # Human custody: no expiry worker, resume token or automated close.
                    result = {"left_open": tid}
                else:
                    result = handoff.park(tid, req["ttl"])
            except Exception:
                await self.attach_first_page(replaces_session=self.session)
                raise
            self.parked.add(tid)
            self.owned_target_ids.remove(tid)
            self.session = self.target_id = self.dialog = None
            self.events.clear()
            return result

    async def _select_tab(self, meta, req):
        async with self._session_state_lock:
            if self.parked:
                raise RuntimeError("Manual handoff active")
            resume = meta == "resume_handoff"
            if resume:
                key = req["key"]
                data = handoff.read(key)
                tid = data["target"]
                if time.time() >= data["expires"]:
                    raise ValueError("Handoff expired")
            else:
                tid = req["target_id"]
            info = await self.cdp.send_raw('Target.getTargetInfo', {'targetId': tid})
            if not self.sites.admit(info['targetInfo']['url'], req.get('caller', os.getpid())):
                return {'site_wait': True}
            if not resume:
                if req.get("activate"):
                    await self.cdp.send_raw("Target.activateTarget", {"targetId": tid})
                if tid == self.target_id and self.session:
                    return {"session_id": self.session, "target_id": tid}
            old = self.session
            new = (await self.cdp.send_raw("Target.attachToTarget", {
                "targetId": tid, "flatten": True}))["sessionId"]
            try:
                await self._guard_documents(new)
                info = await self.cdp.send_raw('Target.getTargetInfo', {'targetId': tid})
                if not self.sites.admit(info['targetInfo']['url'], req.get('caller', os.getpid())):
                    await self.cdp.send_raw('Target.detachFromTarget', {'sessionId': new})
                    return {'site_wait': True}
                if resume:
                    if time.time() >= data["expires"]:
                        raise ValueError("Handoff expired")
                    handoff.location(key).unlink()  # single winner vs expiry/revoke
                    self.owned_target_ids.add(tid)
            except Exception:
                await _silent(self.cdp.send_raw("Target.detachFromTarget", {"sessionId": new}))
                raise
            self.session, self.target_id = new, tid
            self.page_url = info['targetInfo']['url']
            self.dialog = None
            async def retire():
                if old:
                    await _silent(asyncio.wait_for(self.cdp.send_raw("Runtime.evaluate", {
                        "expression": "if(document.title.startsWith('🐴 '))document.title=document.title.slice(3)"}, session_id=old), timeout=1))
                    await _silent(self.cdp.send_raw("Target.detachFromTarget", {"sessionId": old}))
            await asyncio.gather(retire(), self._enable_default_domains(new))
            await _silent(asyncio.wait_for(self.cdp.send_raw("Runtime.evaluate", {
                "expression": "if(!document.title.startsWith('🐴'))document.title='🐴 '+document.title"}, session_id=new), timeout=2))
            return {"session_id": new, "target_id": tid}

    async def _dispatch(self, req):
        method = req["method"]
        params = req.get("params") or {}
        # Only return site_wait BEFORE dispatch. Never replay a command sent to Chrome.
        sid = None if method.startswith("Target.") else (req.get("session_id") or self.session)
        caller = req.get('caller', os.getpid())
        if method in ('Target.attachToTarget', 'Target.activateTarget'):
            info = await self.cdp.send_raw('Target.getTargetInfo', {'targetId': params['targetId']})
            current = info['targetInfo']['url']
        elif req.get('session_id') and sid and not method.startswith('Browser.'):
            info = await self.cdp.send_raw('Target.getTargetInfo', session_id=sid)
            current = info['targetInfo']['url']
        elif sid and not method.startswith('Browser.'):
            current = self.page_url
        else:
            current = ''
        if current and not self.sites.admit(current, caller):
            return {'site_wait': True}
        if method in ('Page.navigate', 'Target.createTarget') and params.get('url'):
            if not self.sites.admit(params['url'], caller):
                return {'site_wait': True}
        try:
            result = await self.cdp.send_raw(method, params, session_id=sid)
            if method == 'Target.attachToTarget' and info['targetInfo']['type'] == 'page':
                attached = result['sessionId']
                try:
                    await self._guard_documents(attached)
                except Exception:
                    await _silent(self.cdp.send_raw('Target.detachFromTarget', {'sessionId': attached}))
                    raise
            if method == "Target.createTarget" and result.get("targetId"):
                self.owned_target_ids.add(result["targetId"])
            elif method == "Target.closeTarget" and params.get("targetId"):
                self.owned_target_ids.discard(params["targetId"])
            return {"result": result}
        except Exception as e:
            msg = str(e)
            if "Session with given id not found" in msg and sid:
                # Explicit session callers asked for that exact session; do not
                # silently redirect them to the daemon's current tab.
                if req.get("session_id"):
                    return {"error": msg}
                recovered_here = False
                async with self._session_state_lock:
                    replacement_session = self._session_replacements.get(sid)
                    if self.parked:
                        return {"error": "Manual handoff active"}
                    if replacement_session is None and sid == self.session:
                        log(f"stale session {sid}, re-attaching")
                        if not await self.attach_first_page(
                            replaces_session=sid, enable_domains=False
                        ):
                            return {"error": msg}
                        replacement_session = self._session_replacements.get(sid)
                        recovered_here = True
                        attached = self.session
                if recovered_here:
                    await self._enable_default_domains(attached)
                    if not replacement_session:
                        return {"error": "Original tab lost; command not replayed. Inspect current_tab() and page_info() before continuing; verify pending writes read-only."}
                # Retry only on a session known to replace this exact stale
                # session. self.session may instead have changed because the
                # user deliberately switched tabs while this request waited.
                if replacement_session:
                    try:
                        return {"result": await self.cdp.send_raw(
                            method, params, session_id=replacement_session
                        )}
                    except Exception as retry_error:
                        return {"error": str(retry_error)}
            return {"error": msg}

    async def close_owned_targets(self):
        """Close only tabs created by this named task daemon and their popups."""
        if not self.owned_target_ids:
            return
        owned = set(self.owned_target_ids)
        try:
            infos = (await self.cdp.send_raw("Target.getTargets"))["targetInfos"]
            changed = True
            while changed:
                changed = False
                for info in infos:
                    tid = info.get("targetId")
                    if tid not in self.parked and tid not in owned and info.get("openerId") in owned:
                        owned.add(tid)
                        changed = True
            if sys.platform == 'win32':
                pages = {i['targetId'] for i in infos if i.get('type') == 'page'
                         and not i.get('subtype') and not i.get('url','').startswith('chrome-extension://')}
                if pages and pages <= owned:
                    # Create directly on the browser connection, outside task ownership.
                    replacement = await self.cdp.send_raw('Target.createTarget', {'url':'about:blank'})
                    if not replacement.get('targetId'):
                        raise RuntimeError('No replacement page')
        except Exception as e:
            log(f"owned-target discovery failed: {e}")
            if sys.platform == 'win32':
                return
        for tid in owned:
            try:
                await self.cdp.send_raw("Target.closeTarget", {"targetId": tid})
                log(f"closed task-owned target {tid}")
            except Exception as e:
                log(f"owned-target close failed ({tid}): {e}")
        self.owned_target_ids.clear()


async def _watch_script(stop, owner):
    from .site_queue import alive
    while alive(*owner):
        await asyncio.sleep(.5)
    stop.set()


async def serve(d):
    async def handler(reader, writer):
        try:
            line = await reader.readline()
            if not line: return
            if d.stop.is_set():
                raise RuntimeError("Task is shutting down")
            resp = await d.handle(json.loads(line))
            writer.write((json.dumps(resp, default=str) + "\n").encode())
            await writer.drain()
        except Exception as e:
            log(f"conn: {e}")
            try:
                writer.write((json.dumps({"error": str(e)}) + "\n").encode())
                await writer.drain()
            except Exception:
                pass
        finally:
            writer.close()

    serve_task = asyncio.create_task(ipc.serve(NAME, handler))
    stop_task = asyncio.create_task(d.stop.wait())
    owner = os.environ.get('BH_SCRIPT_OWNER')
    watcher = asyncio.create_task(_watch_script(d.stop, json.loads(owner))) if owner else None
    await asyncio.sleep(0.05)  # let serve() bind so sock_addr() resolves to the live endpoint
    log(f"listening on {ipc.sock_addr(NAME)} (name={NAME}, browser=local)")
    try:
        await asyncio.wait({serve_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
        if serve_task.done(): await serve_task  # surfaces a serve crash
    finally:
        if watcher:
            watcher.cancel()
        d.stop.set()
        try:
            await d.close_owned_targets()
        finally:
            try:
                d.sites.release()
            finally:
                # Endpoint disappearance acknowledges completed cleanup to the SDK.
                for task in (serve_task, stop_task):
                    task.cancel()
                await asyncio.gather(serve_task, stop_task, return_exceptions=True)
                ipc.cleanup_endpoint(NAME)


async def main():
    d = Daemon()
    try:
        await d.start()
    except Exception:
        await d.close_owned_targets()
        raise
    await serve(d)


def already_running():
    # Ping handshake (not a bare connect) so a stale .port file + port reuse
    # after a daemon crash doesn't make us mistake an unrelated listener for ours.
    return ipc.ping(NAME, timeout=1.0)


if __name__ == "__main__":
    if already_running():
        print(f"daemon already running on {SOCK}", file=sys.stderr)
        sys.exit(0)
    open(LOG, "w").close()
    open(PID, "w").write(str(os.getpid()))
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        log(f"fatal: {e}")
        sys.exit(1)
    finally:
        try: os.unlink(PID)
        except FileNotFoundError: pass
        try:
            ipc.prune_task_logs()
        except OSError:
            pass
