"""CDP WS holder + IPC relay (Unix socket on POSIX, TCP loopback on Windows). One daemon per BU_NAME."""
import asyncio, json, os, sys, time, urllib.error, urllib.request
from urllib.parse import urlparse

from . import _ipc as ipc
from . import handoff


NAME = os.environ.get("BU_NAME", "default")
LOG = str(ipc.log_path(NAME))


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


class Daemon:
    def __init__(self):
        self.cdp = None
        self.session = None
        self.target_id = None
        self.owned_target_ids = set()
        self.parked = set()
        self._session_state_lock = asyncio.Lock()
        self.frames = {}
        from .site_queue import SiteQueue
        self.sites = SiteQueue(ipc._RUNTIME)
        self.stop = None  # asyncio.Event, set inside start()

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
        if meta in ("handoff", "leave_open"):
            return await self._handoff(meta, req)
        if meta == 'resume_handoff':
            return await self._resume(req)
        raise ValueError('Unsupported proxy control')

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
                self.session = (await self.cdp.send_raw('Target.attachToTarget', {
                    'targetId': tid, 'flatten': True}))['sessionId']
                await self._guard_documents(self.session)
                raise
            self.parked.add(tid)
            self.owned_target_ids.remove(tid)
            self.session = self.target_id = None
            return result

    async def _resume(self, req):
        async with self._session_state_lock:
            if self.parked:
                raise RuntimeError("Manual handoff active")
            key = req["key"]
            data = handoff.read(key)
            tid = data["target"]
            if time.time() >= data["expires"]:
                raise ValueError("Handoff expired")
            info = await self.cdp.send_raw('Target.getTargetInfo', {'targetId': tid})
            if not self.sites.admit(info['targetInfo']['url'], req.get('caller', os.getpid())):
                return {'site_wait': True}
            new = (await self.cdp.send_raw("Target.attachToTarget", {
                "targetId": tid, "flatten": True}))["sessionId"]
            try:
                await self._guard_documents(new)
                info = await self.cdp.send_raw('Target.getTargetInfo', {'targetId': tid})
                if not self.sites.admit(info['targetInfo']['url'], req.get('caller', os.getpid())):
                    await self.cdp.send_raw('Target.detachFromTarget', {'sessionId': new})
                    return {'site_wait': True}
                if time.time() >= data["expires"]:
                    raise ValueError("Handoff expired")
                handoff.location(key).unlink()  # single winner vs expiry/revoke
                self.owned_target_ids.add(tid)
            except Exception:
                await _silent(self.cdp.send_raw("Target.detachFromTarget", {"sessionId": new}))
                raise
            self.session, self.target_id = new, tid
            return {"session_id": new, "target_id": tid}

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
                # Endpoint disappearance acknowledges completed cleanup to the caller.
                for task in (serve_task, stop_task):
                    task.cancel()
                await asyncio.gather(serve_task, stop_task, return_exceptions=True)
                ipc.cleanup_endpoint(NAME)
