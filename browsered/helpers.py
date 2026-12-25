"""Browser control via CDP."""
import base64, json, math, os, sys, time, urllib.request
from pathlib import Path

from . import _ipc as ipc
from . import paths

AGENT_WORKSPACE = paths.workspace_dir()
NAME = os.environ.get("BU_NAME", "default")
SOCK = ipc.sock_addr(NAME)
INTERNAL = ("chrome://", "chrome-untrusted://", "devtools://", "chrome-extension://", "about:")
IPC_CONNECT_TIMEOUT_SECONDS = 5.0
DEFAULT_IPC_RESPONSE_TIMEOUT_SECONDS = 5.0


def _env_seconds(name, default):
    try:
        value = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if 0 < value < math.inf else default


# Navigation and JavaScript can wait on a slow remote browser. Keep a short
# budget for other calls so a dead daemon still fails promptly.
SLOW_IPC_RESPONSE_TIMEOUT_SECONDS = _env_seconds("BH_IPC_TIMEOUT", 30.0)
# Chrome can defer input acknowledgements during concurrent foreground changes.
# Wait for the original response only; never dispatch the input a second time.
SLOW_CDP_METHODS = {
    "Page.navigate", "Page.reload", "Runtime.evaluate", "Runtime.callFunctionOn",
    "Input.dispatchKeyEvent", "Input.dispatchMouseEvent", "Input.insertText",
}
SCREENSHOT_IPC_RESPONSE_TIMEOUT_SECONDS = max(60.0, SLOW_IPC_RESPONSE_TIMEOUT_SECONDS)


class _IPCResponseTimeout(TimeoutError):
    pass


def _send(req, timeout=5.0, response_timeout=None):
    req = dict(req, caller=os.getpid())
    while True:
        result = _request_once(req, timeout, response_timeout)
        if not result.get('site_wait'):
            return result
        time.sleep(.2)  # FIFO ticket retained until admission or caller exit


def _request_once(req, timeout=5.0, response_timeout=None):
    if response_timeout is None:
        response_timeout = timeout
    c, token = ipc.connect(NAME, timeout=IPC_CONNECT_TIMEOUT_SECONDS)
    try:
        c.settimeout(response_timeout)
        try:
            r = ipc.request(c, token, req)
        except TimeoutError as e:
            label = req.get("method") or req.get("meta") or "request"
            raise _IPCResponseTimeout(
                f"{label} timed out after {response_timeout:g}s waiting for the daemon; "
                "the browser action may have completed — verify before retrying"
            ) from e
    finally:
        c.close()
    if "error" in r: raise RuntimeError(r["error"])
    return r


def cdp(method, session_id=None, _response_timeout=None, **params):
    """Raw CDP. cdp('Page.navigate', url='...'), cdp('DOM.getDocument', depth=-1)."""
    if isinstance(session_id, dict):
        if params.keys() & session_id.keys():
            raise TypeError("Duplicate CDP parameter in dictionary and keyword arguments")
        params = {**session_id, **params}
        session_id = None
    if _response_timeout is None:
        _response_timeout = SLOW_IPC_RESPONSE_TIMEOUT_SECONDS if method in SLOW_CDP_METHODS else DEFAULT_IPC_RESPONSE_TIMEOUT_SECONDS
    return _send({"method": method, "params": params, "session_id": session_id}, response_timeout=_response_timeout).get("result", {})


from functools import lru_cache as _lru_cache


@_lru_cache(maxsize=1)
def _cookie_domains():
    path = Path(__file__).with_name('cookie_index.json')
    return json.loads(path.read_text(encoding='utf8'))['domains']


def autoconsent(*, reject=False, acknowledge=False):
    """Probe by default. Acknowledging a notice requires separate permission."""
    from urllib.parse import urlsplit
    source = Path(__file__).with_name('autoconsent.js').read_text(encoding='utf-8')
    doc = cdp('Page.getFrameTree')['frameTree']['frame']
    frame = doc['id']
    host = urlsplit(doc['url']).hostname or ''
    parts = host.split('.')
    index = _cookie_domains()
    selectors = [selector for i in range(len(parts)-1)
                 for selector in index.get('.'.join(parts[i:]), ())]
    options = json.dumps([reject is True, acknowledge is True, host, selectors])
    world = cdp('Page.createIsolatedWorld', frameId=frame, worldName='browsered.consent')
    result = cdp('Runtime.evaluate', contextId=world['executionContextId'],
                 expression=f'({source})({options})',
                 awaitPromise=True, returnByValue=True)
    if 'exceptionDetails' in result:
        raise RuntimeError('Consent outcome unknown; inspect before proceeding')
    return result['result']['value']


def drain_events():  return _send({"meta": "drain_events"})["events"]


def _js_snippet(expression, limit=160):
    snippet = expression.strip().replace("\n", "\\n")
    return snippet[:limit - 3] + "..." if len(snippet) > limit else snippet


def _js_exception_description(result, details):
    desc = result.get("description")
    exc = details.get("exception") if details else None
    if not desc and isinstance(exc, dict):
        desc = exc.get("description")
        if desc is None and "value" in exc:
            desc = str(exc["value"])
        if desc is None:
            desc = exc.get("className")
    if not desc and details:
        desc = details.get("text")
    return desc or "JavaScript evaluation failed"


def _decode_unserializable_js_value(value):
    if value == "NaN":
        return math.nan
    if value == "Infinity":
        return math.inf
    if value == "-Infinity":
        return -math.inf
    if value == "-0":
        return -0.0
    if value.endswith("n"):
        return int(value[:-1])
    return value


def _runtime_value(response, expression):
    result = response.get("result", {})
    details = response.get("exceptionDetails")
    if details or result.get("subtype") == "error":
        desc = _js_exception_description(result, details)
        if details:
            line = details.get("lineNumber")
            col = details.get("columnNumber")
            loc = f" at line {line}, column {col}" if line is not None and col is not None else ""
        else:
            loc = ""
        raise RuntimeError(f"JavaScript evaluation failed{loc}: {desc}; expression: {_js_snippet(expression)}")
    if "value" in result:
        return result["value"]
    if "unserializableValue" in result:
        return _decode_unserializable_js_value(result["unserializableValue"])
    return None


def _runtime_evaluate(expression, session_id=None, await_promise=False):
    try:
        r = cdp("Runtime.evaluate", session_id=session_id, expression=expression, returnByValue=True, awaitPromise=await_promise)
    except TimeoutError as e:
        raise RuntimeError(f"Runtime.evaluate timed out; expression: {_js_snippet(expression)}") from e
    return _runtime_value(r, expression)


def _wrap_js_function(expression):
    return f"(function(){{{expression}}})()"


def _is_illegal_return_error(exc):
    return "Illegal return statement" in str(exc)


# --- navigation / page ---
def reserve_account(timeout=None):
    """Compatibility for existing scripts. Navigation already reserves the site."""
    end = None if timeout is None else time.monotonic() + timeout
    while not _send({'meta':'account'})['acquired']:
        if end is not None and time.monotonic() >= end:
            raise TimeoutError('Site busy')
        time.sleep(.2)
    return True


def goto_url(url, *, account=False):
    return cdp("Page.navigate", url=url)

def page_summary(selector='body', chars=900, limit=5, links=None):
    """Read visible text, controls and links together. Never read field values."""
    if not isinstance(chars, int) or not isinstance(limit, int) or min(chars, limit) < 0:
        raise ValueError('chars and limit must be non-negative integers')
    return js(r"""(([selector, chars, limit, links]) => {
      const root = document.querySelector(selector);
      const out = {url: location.href, title: document.title};
      if (!root || !root.getClientRects().length) return {...out, found:false};
      const take = (query, describe) => {
        const rows = [];
        for (const e of root.querySelectorAll(query)) {
          if (rows.length >= limit) break;
          if (e.checkVisibility({checkVisibilityCSS:true, checkOpacity:true})) rows.push(describe(e));
        }
        return rows;
      };
      const label = e => (e.getAttribute('aria-label') || e.placeholder || e.innerText || e.title || '').trim().slice(0,90);
      const control = e => [e.localName, e.type, e.id && '#'+e.id, e.name && 'name='+e.name, label(e)].filter(Boolean);
      out.fields = take('input:not([type=hidden]),textarea,select,[contenteditable=true]', control);
      out.buttons = take('button,[role=button]', control);
      if (links) out.links = take(links, e => [label(e), e.href]);
      out.text = (root.innerText || '').slice(0, chars);
      return out;
    })(""" + json.dumps([selector, chars, limit, links]) + ')')


def page_info():
    """{url, title, w, h, sx, sy, pw, ph} — viewport + scroll + page size.

    If a native dialog (alert/confirm/prompt/beforeunload) is open, returns
    {dialog: {type, message, ...}} instead — the page's JS thread is frozen
    until the dialog is handled (see interaction-skills/dialogs.md)."""
    dialog = _send({"meta": "pending_dialog"}).get("dialog")
    if dialog:
        return {"dialog": dialog}
    expression = "JSON.stringify({url:location.href,title:document.title,w:innerWidth,h:innerHeight,sx:scrollX,sy:scrollY,pw:document.documentElement.scrollWidth,ph:document.documentElement.scrollHeight})"
    return json.loads(_runtime_evaluate(expression))

# --- input ---
def _element(selector):
    return f'document.querySelector({json.dumps(selector)})'


def click_ready(selector, timeout=2):
    if js('document.hidden'):
        cdp('Page.bringToFront')
    result=_ready_point(selector,timeout)
    click_at_xy(result['x'], result['y'])
    return result


def _ready_point(selector, timeout):
    """Resolve a stable, unobstructed target without dispatching input."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('timeout must be positive and finite')
    result = js("""(async ([selector, ms]) => {
      const end = performance.now() + ms;
      let previous, box, reason = 'missing', scrolled;
      while (performance.now() < end) {
        const nodes = document.querySelectorAll(selector);
        if (nodes.length > 1) return {error:'ambiguous selector'};
        const e = nodes[0];
        let candidate;
        if (!e) reason = 'missing';
        else if (e.closest(':disabled,[aria-disabled=true],[inert]')) reason = 'disabled';
        else if (!e.checkVisibility({opacityProperty:true,visibilityProperty:true})) reason = 'hidden';
        else {
          const {left,top,right,bottom} = e.getBoundingClientRect();
          const l=Math.max(0,left), t=Math.max(0,top);
          const r=Math.min(innerWidth,right), b=Math.min(innerHeight,bottom);
          if (r<=l || b<=t) {
            reason = 'outside viewport or empty';
            if (scrolled !== e) {
              e.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'});
              scrolled = e;
            }
          } else {
            const x=(l+r)/2, y=(t+b)/2, hit=document.elementFromPoint(x,y);
            if (!hit || !e.contains(hit)) {
              reason='covered by '+(hit?.localName || 'unknown')+
                `; inspect_click(${x},${y}) first. For safe navigation only, verify hit ownership before click_at_xy.`;
            }
            else {
              candidate = [left,top,right,bottom,x,y].join(',');
              if (previous===e && box===candidate) {
                return {x,y};
              }
              reason = 'unstable';
            }
          }
        }
        previous=e; box=candidate;
        await new Promise(resolve => setTimeout(resolve, candidate ? 17 : 40));
      }
      return {error:reason};
    })(""" + json.dumps([selector, timeout * 1000]) + ')')
    if 'error' in result:
        raise RuntimeError('No click sent: ' + result['error'])
    return result


def inspect_click(x, y):
    """Mark a viewport CSS point on a fresh screenshot without sending input."""
    from PIL import Image, ImageDraw
    if not all(math.isfinite(v) for v in (x, y)):
        raise ValueError('Expected finite CSS coordinates')
    state = js("""(([x,y]) => {
      const hit = document.elementFromPoint(x,y);
      const control = hit?.closest('button,a,input,select,textarea,[role],label');
      const tag = e => e && e.localName + (e.id ? '#'+e.id : '');
      return {viewport:[innerWidth,innerHeight], hit:tag(hit), control:tag(control),
              disabled:control?.matches(':disabled,[aria-disabled=true]')};
    })(""" + json.dumps([x,y]) + ')')
    w, height = state['viewport']
    if not (0 <= x < w and 0 <= y < height):
        raise ValueError(f'Outside CSS viewport {w}x{height}')
    path = capture_screenshot(_image_path('point'), max_dim=1600)
    with Image.open(path) as image:
        px, py = int(x * image.width / w), int(y * image.height / height)
        draw = ImageDraw.Draw(image)
        for color, width in [('white', 5), ('red', 3)]:
            draw.ellipse((px-15, py-15, px+15, py+15), outline=color, width=width)
        image.save(path)
    print(path)
    return dict(state, point=[x,y])


def _image_path(kind, suffix='png'):
    from uuid import uuid4
    return str(AGENT_WORKSPACE / f'{kind}_{uuid4().hex}.{suffix}')


def click_at_xy(x, y, button="left", clicks=1):
    if os.environ.get("BH_DEBUG_CLICKS"):
        try:
            from PIL import Image, ImageDraw
            dpr = js("window.devicePixelRatio") or 1
            path = capture_screenshot(_image_path('debug_click'))
            img = Image.open(path)
            draw = ImageDraw.Draw(img)
            px, py = int(x * dpr), int(y * dpr)
            r = int(15 * dpr)
            draw.ellipse([px - r, py - r, px + r, py + r], outline="red", width=int(3 * dpr))
            draw.line([px - r - int(5 * dpr), py, px + r + int(5 * dpr), py], fill="red", width=int(2 * dpr))
            draw.line([px, py - r - int(5 * dpr), px, py + r + int(5 * dpr)], fill="red", width=int(2 * dpr))
            img.save(path)
            print(f"[debug_click] saved {path} (x={x}, y={y}, dpr={dpr})")
        except Exception as e:
            print(f"[debug_click] overlay failed: {e}")
    cdp("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button=button, clickCount=clicks)
    cdp("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button=button, clickCount=clicks)

def type_text(text):
    cdp("Input.insertText", text=text)

def fill_input(selector, text, clear_first=True, timeout=0.0):
    """Fill a framework-managed input (React controlled, Vue v-model, Ember tracked).

    type_text() uses Input.insertText which bypasses framework event listeners and leaves
    submit buttons disabled. This helper focuses the element, clears it, types via real
    key events, then fires synthetic input+change events so the framework sees the update.

    Raises RuntimeError if the element is not found. Pass timeout>0 to wait for
    late-rendered elements (e.g. after a route change) before typing.
    """
    if timeout > 0:
        if not wait_for_element(selector, timeout=timeout):
            raise RuntimeError(f"fill_input: element not found: {selector!r}")
    focused = js(
        f"(()=>{{const e={_element(selector)};"
        f"if(!e)return false;e.focus();return document.activeElement===e;}})()"
    )
    if not focused:
        raise RuntimeError(f"fill_input: element not found: {selector!r}")
    if clear_first:
        # Dispatch select-all directly — NOT via press_key, which always emits a
        # `char` event for single-char keys. With Ctrl/Cmd held, that `char`
        # makes Chrome treat the input as a printable "a" instead of firing the
        # select-all shortcut, leaving the field uncleared.
        mods = 4 if sys.platform == "darwin" else 2  # Cmd on macOS, Ctrl elsewhere
        select_all = {"key": "a", "code": "KeyA", "modifiers": mods,
                      "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65}
        cdp("Input.dispatchKeyEvent", type="rawKeyDown", **select_all)
        cdp("Input.dispatchKeyEvent", type="keyUp", **select_all)
        press_key("Backspace")
    for ch in text:
        press_key(ch)
    js(
        f"(()=>{{const e={_element(selector)};"
        f"if(!e)return;"
        f"e.dispatchEvent(new Event('input',{{bubbles:true}}));"
        f"e.dispatchEvent(new Event('change',{{bubbles:true}}));}})();"
    )

_KEYS = {  # key → (windowsVirtualKeyCode, code, text)
    "Enter": (13, "Enter", "\r"), "Tab": (9, "Tab", "\t"), "Backspace": (8, "Backspace", ""),
    "Escape": (27, "Escape", ""), "Delete": (46, "Delete", ""), " ": (32, "Space", " "),
    "ArrowLeft": (37, "ArrowLeft", ""), "ArrowUp": (38, "ArrowUp", ""),
    "ArrowRight": (39, "ArrowRight", ""), "ArrowDown": (40, "ArrowDown", ""),
    "Home": (36, "Home", ""), "End": (35, "End", ""),
    "PageUp": (33, "PageUp", ""), "PageDown": (34, "PageDown", ""),
}
def press_key(key, modifiers=0):
    """Modifiers bitfield: 1=Alt, 2=Ctrl, 4=Meta(Cmd), 8=Shift.
    Special keys (Enter, Tab, Arrow*, Backspace, etc.) carry their virtual key codes
    so listeners checking e.keyCode / e.key all fire."""
    vk, code, text = _KEYS.get(key, (ord(key[0]) if len(key) == 1 else 0, key, key if len(key) == 1 else ""))
    base = {"key": key, "code": code, "modifiers": modifiers, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    shortcut_modifiers = modifiers & (1 | 2 | 4)  # Alt/Ctrl/Meta turn single keys into shortcuts.
    printable_char = len(key) == 1 and bool(text) and not shortcut_modifiers
    cdp("Input.dispatchKeyEvent", type="keyDown", **base, **({} if printable_char or not text else {"text": text}))
    if printable_char:
        cdp("Input.dispatchKeyEvent", type="char", text=text, **{k: v for k, v in base.items() if k != "text"})
    cdp("Input.dispatchKeyEvent", type="keyUp", **base)

def scroll(x, y, dy=-300, dx=0):
    # Chrome may defer wheel input indefinitely on a background target.
    if js('document.hidden'):
        cdp('Page.bringToFront')
        if js('document.hidden'):
            raise RuntimeError('No scroll sent: task tab is still hidden')
    cdp("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=dx, deltaY=dy)


# --- visual ---
def capture_screenshot(path=None, full=False, max_dim=None):
    """Save a JPEG of the current viewport. Set max_dim=1800 on a 2× display to
    keep the file under the 2000px-per-side limit some image-aware LLMs enforce."""
    path = path or _image_path('shot', 'jpg')
    fmt = "png" if str(path).lower().endswith(".png") else "jpeg"
    params = {"format": fmt, "captureBeyondViewport": full}
    if fmt == "jpeg":
        params["quality"] = 85
    r = _send(
        {"method": "Page.captureScreenshot", "params": params, "session_id": None},
        response_timeout=SCREENSHOT_IPC_RESPONSE_TIMEOUT_SECONDS,
    ).get("result", {})
    open(path, "wb").write(base64.b64decode(r["data"]))
    if max_dim:
        from PIL import Image
        img = Image.open(path)
        if max(img.size) > max_dim:
            img.thumbnail((max_dim, max_dim))
            img.save(path)
    return path


# --- tabs ---
def _is_agent_startup_placeholder(title, url):
    url = str(url or "")
    return str(title or "").startswith("Starting agent ") and (
        url in ("", "about:blank") or url.startswith("about:blank#")
    )


def list_tabs(include_chrome=True):
    out = []
    for t in cdp("Target.getTargets")["targetInfos"]:
        if t["type"] != "page": continue
        url = t.get("url", "")
        if _is_agent_startup_placeholder(t.get("title", ""), url): continue
        if not include_chrome and url.startswith(INTERNAL): continue
        out.append({
            "targetId": t["targetId"],
            "target_id": t["targetId"],
            "title": t.get("title", ""),
            "url": url,
        })
    return out

def current_tab():
    r = _send({"meta": "current_tab"})
    return {
        "targetId": r["targetId"],
        "target_id": r["targetId"],
        "url": r["url"],
        "title": r["title"],
    }

def _target_id(target):
    """Accept a raw target id or a tab dict returned by the helpers."""
    return (target.get("targetId") or target.get("target_id")) if isinstance(target, dict) else target

def activate_tab(target):
    """Make a target the visible Chrome tab.

    This is intentionally separate from switch_tab(): attaching the agent to a
    target does not require taking over the user's visible Chrome tab.
    """
    target_id = _target_id(target)
    cdp("Target.activateTarget", targetId=target_id)
    return target_id

def leave_open():
    """Release the current Windows task tab to the user without a close timer. Last action."""
    return _send({"meta": "leave_open"}, timeout=15)


def handoff_tab(ttl_seconds=900):
    """Leave this owned tab for a person. Last action of the turn."""
    return _send({"meta": "handoff", "ttl": ttl_seconds}, timeout=15)


def remote_handoff():
    """Explicit Windows share for the trusted owner. Last action of the turn."""
    from . import windows_remote
    windows_remote.settings()
    parked = handoff_tab(900)
    try:
        return {**parked, **windows_remote.share(parked['handoff_id'])}
    except Exception as exc:
        return {**parked, 'error': str(exc)}


def revoke_remote(handoff_id):
    from . import windows_remote
    return windows_remote.revoke(handoff_id)


def resume_tab(handoff_id):
    """Claim a parked tab once, after manual access ends."""
    return _send({"meta": "resume_handoff", "key": handoff_id}, timeout=15)["target_id"]


def switch_tab(target, activate=False):
    """Attach the agent without changing Chrome's visible tab by default.

    Pass activate=True only when Chrome must visibly show the target. The horse
    marker still moves to the attached target so the user can find it.
    """
    # Accept either a raw targetId string or the dict returned by current_tab() / list_tabs(),
    # so `switch_tab(current_tab())` works without a manual ["targetId"] dance.
    target_id = _target_id(target)
    return _send({"meta": "switch_tab", "target_id": target_id, "activate": activate},
                 timeout=15)["session_id"]

def new_tab(url="about:blank"):
    # Always create blank, then goto: passing url to createTarget races with
    # attach, so the brief about:blank is "complete" by the time the caller
    # polls and wait_for_load() returns before navigation actually starts.
    if url != "about:blank":
        try:
            cur = current_tab()
            cur_url = cur.get("url") or ""
            # Reuse attached tab when it's blank
            if (
                cur_url in ("", "about:blank")
                or cur_url.startswith("about:blank#")
                or cur_url.startswith(("chrome://newtab", "chrome://new-tab-page", "edge://newtab", "about:newtab"))
            ):
                goto_url(url)
                return cur.get("targetId") or cur.get("target_id")
        except Exception:
            pass
    tid = cdp("Target.createTarget", url="about:blank", background=True)["targetId"]
    switch_tab(tid)
    if url != "about:blank":
        goto_url(url)
    return tid

def close_tab(target=None):
    """Close a tab. If `target` is omitted, closes the currently attached tab.
    Accepts a raw targetId string or a dict from list_tabs()/current_tab()."""
    target_id = _target_id(target)
    if target_id is None:
        target_id = current_tab()["targetId"]
    cdp("Target.closeTarget", targetId=target_id)


def ensure_real_tab():
    """Switch to a real user tab if current is chrome:// / internal / stale."""
    tabs = list_tabs(include_chrome=False)
    if not tabs:
        return None
    try:
        cur = current_tab()
        if cur["url"] and not cur["url"].startswith(INTERNAL):
            return cur
    except Exception:
        pass
    switch_tab(tabs[0]["targetId"])
    return tabs[0]

def iframe_target(url_substr):
    """First iframe target whose URL contains `url_substr`. Use with js(..., target_id=...)."""
    for t in cdp("Target.getTargets")["targetInfos"]:
        if t["type"] == "iframe" and url_substr in t.get("url", ""):
            return t["targetId"]
    return None


# --- utility ---
def wait(seconds=1.0):
    time.sleep(seconds)

def wait_for_load(timeout=15.0):
    """Wait through passive interstitials without reloading or interacting."""
    ready = r"""(() => {
      if (document.readyState !== 'complete') return false;
      const marker = /^(?:antibot challenge page|проверяем (?:ваш )?браузер|checking your browser)\s*[.!…]*/i;
      const title = document.title.replace(/^🐴\s*/, '').trim();
      const intro = document.body?.innerText.trim().slice(0, 180) || '';
      return !marker.test(title) && !marker.test(intro);
    })()"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if js(ready): return True
        except RuntimeError as exc:
            if not any(s in str(exc).lower() for s in ('execution context was destroyed', 'cannot find context')):
                raise
        time.sleep(0.3)
    return False

def wait_for_element(selector, timeout=10.0, visible=False):
    """Poll until querySelector(selector) exists in the DOM, or timeout.

    wait_for_load() misses SPAs — the document is 'complete' before the framework renders.
    Use this after actions that trigger async rendering (route changes, data fetches).
    Set visible=True to also require the element to be non-hidden and in-layout.
    Returns True if found, False on timeout.
    """
    if visible:
        check = (
            f"[...document.querySelectorAll({json.dumps(selector)})].some(e=>"
            "e.getClientRects().length && e.checkVisibility({opacityProperty:true,visibilityProperty:true}))"
        )
    else:
        check = f"!!document.querySelector({json.dumps(selector)})"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if js(check): return True
        except _IPCResponseTimeout:
            # This is a read-only DOM probe. A slow daemon reply does not
            # establish a site/network failure; keep the caller's wait budget.
            # Never replay navigation, clicks or writes here.
            pass
        time.sleep(0.3)
    return False

def wait_for_network_idle(timeout=10.0, idle_ms=500):
    """Wait until all in-flight requests finish and no Network.* events arrive for idle_ms ms.

    Useful after form submits, SPA route transitions, and any action that triggers
    XHR/fetch without a visible DOM change. Builds on drain_events() — no daemon changes.
    Returns True if idle window reached, False on timeout.

    Events are filtered to the active session — a previously-attached background
    tab (e.g. a polling/SSE page the agent switched away from) keeps emitting
    Network events into the daemon's global event buffer; without this filter
    they would poison the idle check on the current tab.
    """
    deadline = time.time() + timeout
    last_activity = time.time()
    inflight = set()
    active_session = _send({"meta": "session"}).get("session_id")
    while time.time() < deadline:
        for e in drain_events():
            if e.get("session_id") != active_session:
                continue
            method = e.get("method", "")
            params = e.get("params", {})
            if method == "Network.requestWillBeSent":
                inflight.add(params.get("requestId"))
                last_activity = time.time()
            elif method in ("Network.loadingFinished", "Network.loadingFailed"):
                inflight.discard(params.get("requestId"))
                last_activity = time.time()
            elif method.startswith("Network."):
                last_activity = time.time()
        if not inflight and (time.time() - last_activity) * 1000 >= idle_ms:
            return True
        time.sleep(0.1)
    return False

def js(expression, target_id=None):
    """Run JS in the attached tab (default) or inside an iframe target (via iframe_target()).

    Expressions are evaluated as-is first. If Chrome reports an illegal top-level
    `return`, the snippet is retried inside a function wrapper, so both
    `document.title` and `const x = 1; return x` work without mis-wrapping nested
    functions that contain their own returns.
    """
    sid = cdp("Target.attachToTarget", targetId=target_id, flatten=True)["sessionId"] if target_id else None
    try:
        return _runtime_evaluate(expression, session_id=sid, await_promise=True)
    except RuntimeError as e:
        if _is_illegal_return_error(e):
            return _runtime_evaluate(_wrap_js_function(expression), session_id=sid, await_promise=True)
        raise
    finally:
        if sid:
            cdp("Target.detachFromTarget", sessionId=sid)


_KC = {"Enter": 13, "Tab": 9, "Escape": 27, "Backspace": 8, " ": 32, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40}


def dispatch_key(selector, key="Enter", event="keypress"):
    """Dispatch a DOM KeyboardEvent on the matched element.

    Use this when a site reacts to synthetic DOM key events on an element more reliably
    than to raw CDP input events.
    """
    kc = _KC.get(key, ord(key) if len(key) == 1 else 0)
    js(
        f"(()=>{{const e=document.querySelector({json.dumps(selector)});if(e){{e.focus();e.dispatchEvent(new KeyboardEvent({json.dumps(event)},{{key:{json.dumps(key)},code:{json.dumps(key)},keyCode:{kc},which:{kc},bubbles:true}}));}}}})()"
    )

def wait_for_download_control(timeout=30):
    """Observe a visible download affordance without clicking or resubmitting."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('timeout must be positive and finite')
    deadline = time.monotonic() + timeout
    while True:
        ready = js(r"""Array.from(document.querySelectorAll('a,button,[role=button],[role=link]')).some(e=>
          !e.closest(':disabled,[aria-disabled=true],[inert]') &&
          e.checkVisibility({opacityProperty:true,visibilityProperty:true}) &&
          (e.hasAttribute('download') || /download|скачать|выгрузить/i.test(
            [e.innerText,e.title,e.getAttribute('aria-label')].join(' '))))""")
        remaining = deadline - time.monotonic()
        if ready or remaining <= 0:
            return {'download_control': bool(ready)}
        time.sleep(min(.25,remaining))


def download_file(selector, path, timeout=15):
    """Click a unique download control once and verify a new file in an empty folder."""
    target = Path(path)
    if not target.is_absolute() or target.exists() or not math.isfinite(timeout) or timeout<=0:
        raise ValueError('Expected a new absolute file path and positive timeout')
    target.parent.mkdir(parents=True, exist_ok=True)
    if any(target.parent.iterdir()):
        raise ValueError('Use an empty dedicated download directory')
    cdp('Page.setDownloadBehavior', behavior='allow', downloadPath=str(target.parent))
    try:
        click_ready(selector)
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            if target.is_file() and not list(target.parent.glob('*.crdownload')):
                return {'path':str(target),'bytes':target.stat().st_size}
            time.sleep(.1)
        raise TimeoutError('Download clicked; file not observed. Inspect before retrying.')
    finally:
        cdp('Page.setDownloadBehavior', behavior='default')


def drop_file(selector, path):
    """Send a local file to a visible HTML drop target using Chrome drag events."""
    file = Path(path)
    if not file.is_absolute() or not file.is_file():
        raise ValueError('Expected absolute path to a local file')
    point = js("""(s=>{
      const nodes=document.querySelectorAll(s);
      if(nodes.length!==1)return null;
      const e=nodes[0];e.scrollIntoView({block:'nearest',behavior:'instant'});
      const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
      return e.contains(document.elementFromPoint(x,y)) ? {x,y} : null;
    })("""+json.dumps(selector)+')')
    if not point:
        raise RuntimeError('Missing, ambiguous or covered drop target')
    data=dict(items=[], files=[str(file)], dragOperationsMask=1)
    for phase in ('dragEnter','dragOver','drop'):
        cdp('Input.dispatchDragEvent', type=phase, data=data, **point)


def upload_file(selector, path):
    """Set files on a file input via CDP DOM.setFileInputFiles. `path` is an absolute filepath (use tempfile.mkstemp if needed)."""
    doc = cdp("DOM.getDocument", depth=-1)
    nid = cdp("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector=selector)["nodeId"]
    if not nid: raise RuntimeError(f"no element for {selector}")
    cdp("DOM.setFileInputFiles", files=[path] if isinstance(path, str) else list(path), nodeId=nid)

def http_get(url, headers=None, timeout=20.0):
    """Direct HTTP only. Never forward requests to a third-party fetch service."""
    import gzip
    h = {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"}
    if headers: h.update(headers)
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        data = r.read()
        if r.headers.get("Content-Encoding") == "gzip": data = gzip.decompress(data)
        return data.decode()


# Imported at the bottom so recorder's own `from . import helpers` sees a
# fully-defined module. Exposes the recording helpers via `from .helpers import *`.
from .recorder import (
    start_recording as start_recording,
    stop_recording as stop_recording,
    recording_dir as recording_dir,
)
