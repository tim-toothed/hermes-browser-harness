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
        if os.environ.get('BH_SCRIPT_OWNER'):
            from .site_queue import alive
            if not alive(*json.loads(os.environ['BH_SCRIPT_OWNER'])):
                raise RuntimeError('Script owner exited; browser work cancelled')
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
def groups(selector='body', limit=5, chars=220, *, item=None):
    """Best repeated sibling set, or explicitly selected items. Replaces snapshot refs."""
    return _snapshot(selector, limit, chars, True, item)


class _CompactView(dict):
    """Keep actionable refs for code and SDK; omit verbose option lists in ordinary print()."""
    def __repr__(self):
        data = dict(self)
        if 'controls' in data:
            data['controls'] = [line.partition(' options=')[0]
                                for line in data['controls']]
        if data.get('newText') and 'observation' in data:
            data.pop('text', None)
            data.pop('controls', None)
        return repr(data)


def find(text, *, selector='body', exact=False, limit=8):
    """Visible control labels and text in the main document; no snapshot reset."""
    return _search(text, selector, exact, limit, False)['matches']


def exists(text, **kwargs):
    return bool(find(text, limit=1, **kwargs))


def wait_text(text, timeout=5, **kwargs):
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('timeout must be positive and finite')
    end = time.monotonic() + timeout
    while True:
        hits = find(text, **kwargs)
        if hits:
            return hits
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Text not visible: ' + text[:80])
        time.sleep(min(.15, remaining))


def click_text(text, *, selector='body', timeout=2):
    """Navigation only. Require a unique exact label before dispatch."""
    if not isinstance(text, str):
        raise ValueError('Expected text')
    return click(text, selector=selector, timeout=timeout)


def _search(text, selector, exact, limit, action):
    if not isinstance(text, str) or not text.strip() or type(limit) is not int or limit < 1:
        raise ValueError('Expected non-empty text and positive limit')
    return _snapshot(selector, limit, 0, False, None, search=[text, exact, action])


def snapshot(selector='body', limit=20, chars=600, *, visual=False, compact=True, diff=False):
    """Return visible text and numbered controls in the selected scope."""
    if visual:
        cdp('Page.bringToFront')
    result = _snapshot(selector, limit, chars, False, None, visual, diff=diff and not visual)
    if visual:
        ids = [int(line[1:line.index(']')]) for line in result['controls']]
        view = js("""(([ids,scope])=>{
          const refs=document[Symbol.for('browsered.snapshot')];
          const boxes=ids.map(id=>{
            const e=refs.get(id)?.();if(!e?.matches('button,[role=button],a'))return null;
            const r=e.getBoundingClientRect();
            if(!e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))return null;
            return [r.left,r.top,r.right,r.bottom];
          });
          const canvases=Array.from(document.querySelector(scope)?.querySelectorAll('canvas')||[])
            .filter(e=>e.checkVisibility()).slice(0,8).map(e=>{
              const {x,y,width,height}=e.getBoundingClientRect();return {x,y,width,height};
            });
          const zones=[];
          for(const e of document.querySelectorAll('body *')) {
            if(zones.length>=5)break;
            if(typeof e.ondrop!=='function' || !e.checkVisibility())continue;
            const css=e.id?'#'+CSS.escape(e.id):e.localName;
            zones.push({text:e.innerText?.slice(0,90),css:document.querySelectorAll(css).length===1?css:null});
          }
          return [innerWidth,innerHeight,boxes,canvases,zones];
        })(""" + json.dumps([ids,selector]) + ')')
        w, height, boxes, canvases, zones = view
        if zones:
            result['drop_targets'] = zones
        if canvases:
            result['canvas_css'] = canvases
        result['viewport_css'] = [w,height]
        points = []
        for i, box in enumerate(boxes):
            if box:
                points.append((ids[i],box))
        _numbered_image(w,height,points,refs=True)
    return _CompactView(result) if compact and not visual else result


def _snapshot(selector, limit, chars, grouped, item, visual=False, *, diff=False, search=None):
    """Main-document controls. Reuse IDs only for unchanged controls in consecutive same-scope views."""
    if not all(type(n) is int and n >= 0 for n in (limit, chars)):
        raise ValueError('limit and chars must be non-negative integers')
    return js(r"""(([scope,limit,chars,base,grouped,item,visual,diff,search]) => {
      const root=document.querySelector(scope), refs=new Map(), controls=[];
      const key=Symbol.for('browsered.snapshot');
      // Keep only the current view. Never transfer an ID to a replacement node.
      const previousRefs=document[key];
      const stable=root && !search && !grouped && !visual;
      const reuse=stable && previousRefs?.root===root && previousRefs.scope===scope &&
        previousRefs.url===location.href ? previousRefs.byNode : null;
      if(stable) Object.assign(refs,{root,scope,url:location.href,byNode:new WeakMap()});
      if(!search) document[key]=refs;
      if(!root && !search) delete document[Symbol.for('browsered.lastView')];
      const out={url:location.href,title:document.title,controls};
      if (!root) return search ? {matches:[]} : {...out,found:false};
      const query='a[href],button,input:not([type=hidden]),textarea,select,summary,[contenteditable=true],[role=button],[role=link],[role=searchbox],[role=textbox],[role=checkbox],[role=tab],[role=combobox],[role=menuitem],[role=option],[role=radio],[role=switch]';
      const visible=e=>e.checkVisibility({opacityProperty:true,visibilityProperty:true}) && e.getClientRects().length;
      // A pointer inherited by descendants is one affordance, not a row of buttons.
      function controlsInScope(acceptName=null) {
        const nodes=[], extras=[];
        const prior=document[Symbol.for('browsered.beforeClick')];
        for(const e of root.querySelectorAll(query+',div,span,li,label,[onclick],[aria-haspopup],[tabindex]')) {
          // Filter by accessible name before layout, ancestry and cursor checks.
          if(acceptName && !acceptName(controlName(e),e)) continue;
          if(e.matches('label') && e.control?.matches('input[type=radio],input[type=checkbox]') &&
             e.innerText?.trim() && !e.control.getBoundingClientRect().width && !e.closest('[data-private]') && !e.querySelector('button,a[href]')) {
            extras.push(e);continue;
          }
          if(e.matches(query)) {
            if(e.matches('input[type=radio],input[type=checkbox]') && !e.getBoundingClientRect().width && e.labels?.length) continue;
            nodes.push(e);continue;
          }
          if(e.closest(query+',label,[data-private],[inert]') || e.querySelector(query)) continue;
          if(!e.matches('[onclick],[aria-haspopup],[tabindex="0"]') &&
             (getComputedStyle(e).cursor!=='pointer' || getComputedStyle(e.parentElement).cursor==='pointer')) continue;
          if(!visible(e) || !(e.innerText?.trim() || e.getAttribute('aria-label') || e.title)) continue;
          if(e.innerText?.length>240) continue;
          extras.push(e);
        }
        const all=[...nodes,...extras];
        if(prior) all.sort((a,b)=>Number(b.matches('label,[role=menuitem],[role=option]'))-Number(a.matches('label,[role=menuitem],[role=option]')));
        return prior ? all.filter(e=>!prior.has(e)).concat(all.filter(e=>prior.has(e))) : all;
      }
      function controlName(e) {
          const labelled=(e.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>document.getElementById(id)?.innerText).join(' ').trim();
          return labelled || e.getAttribute('aria-label') || e.labels?.[0]?.innerText || e.placeholder ||
            (e.matches('button,a,summary,[role],[aria-haspopup],div,span,li,label') && e.innerText?.replace(/\s+/g,' ').trim()) || e.title || e.name || '';
      }
      function describeControl(e) {
          const role=e.getAttribute('role') || (e.matches('a')?'link':e.matches('input,textarea')?e.type:e.localName);
          const name=controlName(e);
          const context=e.closest('form,tr,li,[role=row]')?.innerText?.trim().split('\n')[0] || '';
          const icon = visual && e.matches('button,a,[role=button],[role=link]')
            ? [e.innerHTML, getComputedStyle(e).backgroundImage,
               ...Array.from(e.querySelectorAll('img'), img=>img.currentSrc)] : null;
          return [role,name,context,e.href,e.form?.action,e.name,e.id,icon];
      }
      function register(e,row=null) {
        const describe=()=>describeControl(e);
        const data=describe();
        const rowText=row?.innerText;
        const fingerprint=JSON.stringify(data);

        const [role,name,context]=data;
        let state='';
        if(e.matches('label') && e.control) state=e.control.checked?' checked':' unchecked';
        if(e.matches('input[type=radio],input[type=checkbox]')) {
          state=e.checked?' checked':' unchecked';
          if(e.type==='radio' && !e.closest('[data-private]') && /^[0-9_-]{1,40}$/.test(e.value)) state+=' value='+e.value;
        }
        for(const attr of ['expanded','checked','selected']) {
          const v=e.getAttribute('aria-'+attr);
          if(v==='true'||v==='false') state+=' '+attr+'='+v;
        }
        const container=e.closest('form,tr,li,[role=row]');
        const prior=reuse?.get(e);
        const identity=stable && JSON.stringify([fingerprint,state,e.disabled,e.getAttribute('aria-disabled'),
          e.getAttribute('data-id'),container?.getAttribute('data-id'),container?.innerText,
          e.matches('input[type=radio],input[type=checkbox]') ? e.value : null]);
        let id=base+refs.size;
        if(prior && prior.identity===identity && prior.container===container && prior.parent===e.parentElement) id=prior.id;
        else if(stable) while(refs.has(id) || previousRefs?.has(id)) id++;
        if(stable) refs.byNode.set(e,{id,identity,container,parent:e.parentElement});
        refs.set(id,()=>e.isConnected && e.ownerDocument===document && (!row || (row.contains(e) && row.innerText===rowText)) && fingerprint===JSON.stringify(describe()) ? e : null);
        return `[${id}] ${role} ${name.slice(0,90)}${state}`+(!row && context && context!==name?' | '+context.slice(0,60):'')+
          (e.closest(':disabled,[aria-disabled=true],[inert]')?' (disabled)':'');
      }
      if (search) {
        const [text,exact,action]=search, matches=[], targets=[];
        if(document.querySelectorAll(scope).length!==1) throw Error('Ambiguous search scope');
        const norm=s=>s.replace(/\s+/g,' ').trim().toLowerCase(), needle=norm(text);
        // A tab badge may be a separate numeric leaf. Never strip numbers from names.
        const match=(s,e)=>!exact ? norm(s).includes(needle) : norm(s)===needle ||
          (action && e.matches('[role=tab]') && e.lastElementChild &&
           /^\d+\+?$/.test(e.lastElementChild.innerText?.trim()) &&
           norm(s)===needle+' '+e.lastElementChild.innerText.trim());
        const candidates=(filter)=>{
          const nodes=controlsInScope(filter);
          if(root.matches(query)) nodes.unshift(root);
          return nodes;
        };
        const nearby=[];
        for(const e of candidates(s=>norm(s).includes(needle))) {
          if(!visible(e)) continue;
          const label=controlName(e);
          if(!match(label,e)) {
            if(action && exact && nearby.length<limit && norm(label).includes(needle)) nearby.push(e);
            continue;
          }
          const line=register(e);
          const region=e.closest('dialog,[role=dialog],[role=menu],[role=listbox],header,nav,footer');
          const context=region ? ' in '+(region.getAttribute('role') || region.localName) : '';
          const position=action ? ' y='+Math.round(e.getBoundingClientRect().top) : '';
          matches.push(action ? line+context+position : line.slice(line.indexOf('] ')+2));
          targets.push(e);
          if(matches.length>=limit) break;
        }
        if(action && !targets.length && nearby.length) {
          const suggestions=nearby.map(e=>register(e)+' y='+Math.round(e.getBoundingClientRect().top));
          document[key]=refs;
          return {matches,suggestions};
        }
        if(action && targets.length>1) {
          // Expose the exact candidates without dispatching or guessing a winner.
          document[key]=refs;
          return {matches};
        }
        if(action && targets.length===1) {
          const resolve=refs.get(base);
          refs.set(base,(geometryOnly=false)=>{
            const target=resolve();
            if(!target || !root.contains(target) || document.querySelectorAll(scope).length!==1) return null;
            // Geometry probes never dispatch. Check uniqueness on the final sample.
            if(geometryOnly) return target;
            const current=candidates(match);
            if(!current.includes(target)) return null;
            for(const other of current) {
              if(other!==target && visible(other) && match(controlName(other),other)) return null;
            }
            return target;
          });
          document[key]=refs;
          return {matches,ref:base};
        }
        if (!action && matches.length<limit && visible(root)) {
          const labels=new Set(targets.map(e=>norm(describeControl(e)[1])));
          for(const line of root.innerText.split('\n')) {
            if(!match(line) || labels.has(norm(line))) continue;
            const start=Math.max(0,norm(line).indexOf(needle)-40);
            matches.push('text '+line.trim().slice(start,start+150));
            if(matches.length>=limit) break;
          }
        }
        return {matches};
      }
      if (grouped) {
        const semantic='article,tr,li,form,[role=row],[role=listitem],[role=article]';
        function detect() {
          const sets=new Map();
          for (const e of root.querySelectorAll(semantic+',div,section,a[href]')) {
            if (e.closest('nav,footer,[role=navigation]') && scope==='body') continue;
            const parent=e.parentElement;
            if (parent.childElementCount<2) continue;
            if (!sets.has(parent)) sets.set(parent,new Map());
            const buckets=sets.get(parent);
            const key=[e.localName,e.getAttribute('role'),e.matches(semantic)?'':e.firstElementChild?.localName].join(':');
            if (!buckets.has(key)) buckets.set(key,[]);
            buckets.get(key).push(e);
          }
          let best=[], high=0;
          for (const buckets of sets.values()) for (const rows of buckets.values()) {
            if (rows.length<2) continue;
            const sample=rows.slice(0,8).filter(e=>visible(e) && e.innerText?.trim());
            if (sample.length<2) continue;
            // Repeated identical badges often belong to a banner carousel.
            if (new Set(sample.map(e=>e.innerText.trim())).size===1) continue;
            const score=sample.reduce((sum,e)=>sum+Math.min(e.innerText.length,120)/30+
              4*Number(e.matches(semantic))+3*Number(!!e.querySelector('a[href],button,input'))+
              2*Number(!!e.querySelector('img,h2,h3,[role=heading]'))+
              2*Number(!!e.closest('main,[role=main]')),0)/sample.length+Math.min(3,sample.length/3);
            if (score>high) {high=score;best=rows;}
          }
          return best;
        }
        const items=[];
        for (const row of item ? root.querySelectorAll(item) : detect()) {
          if (!visible(row) || !row.innerText?.trim()) continue;
          if (items.length>=limit) return {url:location.href,items,more:true};
          const title=row.querySelector('h1,h2,h3,h4,[role=heading],th')?.innerText ||
            row.getAttribute('aria-label') || row.innerText.trim().split('\n')[0];
          const links=[], actions=[];
          for (const a of [row,...row.querySelectorAll('a[href]')]) {
            if (a.matches('a[href]') && visible(a) && /^https?:$/.test(a.protocol) && !links.includes(a.href)) links.push(a.href);
            if (links.length===3) break;
          }
          for (const e of [row,...row.querySelectorAll(query)]) {
            if (e.matches(query) && visible(e)) actions.push(register(e,row));
            if (actions.length===5) break;
          }
          items.push({title:title.slice(0,100),text:row.innerText.trim().slice(0,chars),links,actions});
        }
        return {url:location.href,items};
      }
      for (const e of controlsInScope()) {
        if (!visible(e)) continue;
        if (controls.length>=limit) {out.more=true; break;}
        let line=register(e);
        if(e.matches('select') && !e.closest('[data-private]')) {
          const labels=Array.from(e.options).slice(0,10).map(o=>o.label.slice(0,45));
          line+=' options='+JSON.stringify(labels)+(e.options.length>10?' …':'');
        }
        if(e.isContentEditable) line+=' (contenteditable)';
        if(visual && e.matches('select') && !e.closest('[data-private]')) line+=' selected='+JSON.stringify(Array.from(e.selectedOptions).slice(0,5).map(o=>o.label.slice(0,45)));
        controls.push(line);
      }
      out.text=(root.innerText||'').slice(0,chars);
      const cache=Symbol.for('browsered.lastView');
      const scopeKey=JSON.stringify([scope,limit,chars,location.href,document.title,!!out.more]);
      const rows=controls.map(line=>line.slice(line.indexOf('] ')+2));
      const previous=document[cache];
      document[cache]={scopeKey,rows,text:out.text};
      if(diff && previous?.scopeKey===scopeKey) {
        const subtract=(a,b)=>{
          const rest=b.slice();
          return a.filter(line=>{
            const i=rest.indexOf(line);
            if(i<0) return true;
            rest.splice(i,1);
            return false;
          });
        };
        const added=subtract(rows,previous.rows), removed=subtract(previous.rows,rows);
        const lines=out.text.split('\n'), old=previous.text.split('\n');
        const plus=subtract(lines,old), minus=subtract(old,lines);
        const reordered=(a,b)=>JSON.stringify(a)!==JSON.stringify(b);
        if(added.length+removed.length<=Math.max(rows.length,previous.rows.length) &&
           plus.length+minus.length<=Math.max(lines.length,old.length) &&
           (added.length || removed.length || !reordered(rows,previous.rows)) &&
           (plus.length || minus.length || out.text===previous.text)) {
          const delta={diff:true};
          if(added.length) delta.added=added;
          if(removed.length) delta.removed=removed;
          if(plus.length) delta.textAdded=plus;
          if(minus.length) delta.textRemoved=minus;
          return delta;
        }
      }
      return out;
    })(""" + json.dumps([selector, limit, chars, int.from_bytes(os.urandom(3 if visual else 5),'big'), grouped, item, visual, diff, search]) + ')')


def _element(selector):
    if type(selector) is int:
        return f"document[Symbol.for('browsered.snapshot')]?.get({selector})?.()"
    return f'document.querySelector({json.dumps(selector)})'


def select_option(ref, label):
    """Select a unique enabled option by its visible label; verify after change handlers."""
    if type(ref) is not int or not isinstance(label, str):
        raise ValueError('Expected numeric snapshot reference and option label')
    result = js("""(async label=>{
        const e="""+_element(ref)+""";
        if(!e?.matches('select:not([multiple])') || !e.checkVisibility() ||
           e.closest(':disabled,[inert],[aria-disabled=true]'))return false;
        const matches=Array.from(e.options).filter(o=>o.label.trim()===label);
        if(matches.length!==1 || matches[0].matches(':disabled'))return false;
        const option=matches[0];
        if(!option.selected){
            e.selectedIndex=option.index;
            for(const type of ['input','change'])e.dispatchEvent(new Event(type,{bubbles:true}));
            await new Promise(resolve=>setTimeout(resolve,0));
        }
        return e.isConnected && e.selectedOptions[0]===option && option.label.trim()===label;
    })("""+json.dumps(label)+')')
    if not result:
        raise RuntimeError('Option unavailable or selection changed; inspect current form before continuing')
    return label


def fill(ref, text):
    """Fill one referenced text control and verify locally without returning its value."""
    if isinstance(ref,str) and ref.isascii() and ref.isdecimal():
        ref = int(ref)
    if type(ref) is not int:
        raise ValueError('Expected numeric snapshot reference')
    if not js(f"""(()=>{{const e={_element(ref)};
        return !!e && (e.isContentEditable || (e.matches('input,textarea') && !e.readOnly &&
          ['text','textarea','email','search','url','tel','number','password'].includes(e.type))) &&
          !e.closest(':disabled,[inert],[aria-disabled=true]') && e.checkVisibility();
    }})()"""):
        raise RuntimeError('Stale or non-editable reference; refresh snapshot')
    emulate = not js('document.hasFocus()')
    if emulate:
        cdp('Emulation.setFocusEmulationEnabled', enabled=True)
    try:
        rich = js(f"{_element(ref)}?.isContentEditable")
        if rich:
            if not js(f"""(()=>{{const e={_element(ref)};
                if(!e?.isContentEditable)return false;
                e.focus();if(document.activeElement!==e)return false;
                getSelection().selectAllChildren(e);
                return document.activeElement===e;
            }})()"""):
                raise RuntimeError('Editor focus failed; inspect before typing')
            type_text(text)
        else:
            fill_input(ref, text)
    finally:
        if emulate:
            cdp('Emulation.setFocusEmulationEnabled', enabled=False)
    prop = 'innerText' if rich else 'value'
    if not js(f"{_element(ref)}?.{prop} === {json.dumps(text)}"):
        raise RuntimeError('Field changed or value mismatch; inspect before submitting')


def submit_once(target, *, operation='submit', wait_for=None, timeout=3):
    """One guarded click per logical operation in this task. Never infer server success."""
    import hashlib
    if not isinstance(operation,str) or not operation.strip():
        raise ValueError('Expected a stable, non-secret operation name')
    if not math.isfinite(timeout) or timeout<=0:
        raise ValueError('Expected a positive timeout')
    if NAME=='default' or not os.environ.get('BH_AGENT_WORKSPACE'):
        raise RuntimeError('Guarded submission needs a task workspace')
    digest=hashlib.sha256(json.dumps([NAME,operation.strip()]).encode()).hexdigest()
    marker=Path(os.environ['BH_AGENT_WORKSPACE']) / ('.submit-'+digest)
    def blocked():
        return dict(dispatch='blocked', outcome='unknown', guidance='Do not resend. Check history or receipt read-only.')
    if marker.exists():
        return blocked()
    if js('document.hidden'):
        cdp('Page.bringToFront')
    before=_content_state(None,wait_for)
    if isinstance(target,str) and target.isascii() and target.isdecimal():
        target=int(target)
    if isinstance(target,(tuple,list)):
        if len(target)!=2 or not all(type(v) in (float,int) and math.isfinite(v) for v in target):
            raise ValueError('Expected CSS coordinates (x,y)')
        x,y=target
        if not js(f'!!document.elementFromPoint({x},{y})'):
            raise RuntimeError('No click sent: outside viewport')
    else:
        pos=_ready_point(target,timeout)
        x,y=pos['x'],pos['y']
    # Exclusive creation is the commit boundary. Keep even on IPC failure or process death.
    try:
        with marker.open('xb'):
            pass
    except FileExistsError:
        return blocked()
    phase='unknown'
    try:
        click_at_xy(x,y)
        phase='sent'
        observation=_observe_action(None,wait_for,before,timeout)
        return dict(dispatch=phase, observation=observation, outcome='verify', page=snapshot())
    except Exception as exc:
        raise RuntimeError(f'Dispatch {phase}; outcome unknown. Do not resend. Check history or receipt read-only.') from exc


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
        const byRef = typeof selector === 'number';
        const resolve = byRef && document[Symbol.for('browsered.snapshot')]?.get(selector);
        const nodes = byRef ? [resolve?.(true)] : document.querySelectorAll(selector);
        if (byRef && !nodes[0]) return {error:'stale reference; refresh snapshot'};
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
                if (byRef && resolve()!==e) return {error:'stale reference; refresh snapshot'};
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


def _content_state(selector, expected, before=None, ms=0):
    return js(r"""(([selector,expected,before,ms]) => {
      const visible=e=>e && e.checkVisibility({opacityProperty:true,visibilityProperty:true}) && e.getClientRects().length;
      function read() {
        const root=selector ? document.querySelector(selector) :
          [...document.querySelectorAll('main,[role=main]')].find(visible) || document.body;
        if (expected) document.querySelector(expected); // validate before dispatch
        if (!visible(root)) return null;
        const text=(root.innerText||'').trim();
        const links=Array.from(root.querySelectorAll('a[href]')).slice(0,30).filter(visible).map(a=>a.href);
        // Keep the baseline inside Chrome; return only a compact change detector.
        const choices=selector==='body' ? Array.from(root.querySelectorAll('input[type=radio],input[type=checkbox],[aria-expanded]'), e=>[e.checked,e.getAttribute('aria-expanded')]) : null;
        const data=JSON.stringify([text,links,choices]);
        let hash=2166136261;
        for (let i=0;i<data.length;i++) hash=Math.imul(hash^data.charCodeAt(i),16777619);
        return {text,signature:[data.length,hash].join(':')};
      }
      if (!ms) return read()?.signature || '';
      return new Promise(resolve=>{
        let frame;
        function done(value) {observer.disconnect();cancelAnimationFrame(frame);clearTimeout(timer);resolve(value);}
        function check() {
          frame=0;
          if (document.readyState==='loading') return;
          const root=selector ? document.querySelector(selector) :
            [...document.querySelectorAll('main,[role=main]')].find(visible) || document.body;
          if (!visible(root) || root.closest('[aria-busy=true]')) return;
          if (expected) {
            if ([...document.querySelectorAll(expected)].some(visible)) done('matched');
            return;
          }
          if ([...root.querySelectorAll('[aria-busy=true],[role=progressbar]')].some(visible)) return;
          const state=read();
          if (!state || !state.text || /^(loading|загрузка)[. …]*$/i.test(state.text)) return;
          if (state.signature!==before) done('changed');
        }
        const observer=new MutationObserver(()=>{if (!frame) frame=requestAnimationFrame(check)});
        observer.observe(document,{subtree:true,childList:true,attributes:true,characterData:true});
        const timer=setTimeout(()=>{check();done('timeout')},ms);
        check();
      });
    })(""" + json.dumps([selector, expected, before, ms]) + ')')


def _after_action(action, scope, wait_for, timeout):
    if not math.isfinite(timeout) or timeout<=0:
        raise ValueError('timeout must be positive and finite')
    before = _content_state(scope, wait_for)
    action()  # Never repeat on navigation or timeout.
    return _observe_action(scope,wait_for,before,timeout)


def _observe_action(scope,wait_for,before,timeout):
    deadline = time.monotonic() + timeout
    while (remaining := deadline-time.monotonic()) > 0:
        try:
            status = _content_state(scope, wait_for, before, min(3000,max(1,int(remaining*1000))))
            if status in ('changed','matched'):
                return status
        except RuntimeError as exc:
            if not any(msg in str(exc).lower() for msg in ('context was destroyed','cannot find context','navigated','promise was collected')):
                raise
    return 'timeout'


def submit_search(*, selector=None, wait_for=None, timeout=8, limit=5, item=None):
    """Send Enter once in a focused search field; never return stale rows on timeout."""
    if not js("document.activeElement?.matches('input:is([type=search],[type=text],:not([type]),[role=searchbox]),[role=searchbox]')"):
        raise RuntimeError('Focus a search field first')
    status = _after_action(lambda: press_key('Enter'), selector, wait_for, timeout)
    if status=='timeout':
        return dict(observation=status, items=[], url=js('location.href'))
    return dict(groups(selector or 'body',limit,item=item), observation=status)


def hover(ref, *, wait_for=None, timeout=1, selector='body', limit=20, chars=600):
    """Move without pressing a button; observe newly revealed controls."""
    return _interact(ref, wait_for, timeout, selector, limit, chars, True)


def click(ref, *, wait_for=None, timeout=3, selector='body', limit=20, chars=600):
    """Click once, then observe. A changed document/text is not proof of success."""
    return _interact(ref, wait_for, timeout, selector, limit, chars, False)


def _interact(ref, wait_for, timeout, selector, limit, chars, hovering):
    if isinstance(ref, str) and ref.isascii() and ref.isdecimal() and len(ref) <= 16:
        # Only current references take precedence over numeric labels.
        if str(int(ref)) == ref and js(f"document[Symbol.for('browsered.snapshot')]?.has({int(ref)}) === true"):
            ref = int(ref)
    if isinstance(ref, str):
        hit = _search(ref, selector, True, 5, True)
        if 'ref' not in hit:
            hint = f" Partial labels: {hit['suggestions']}." if hit.get('suggestions') else ''
            if hit['matches'] or hint:
                hint += ' Inspect context; use the ID only if clear.'
            raise RuntimeError(f"No click sent: expected one control; matches={hit['matches']}{hint}")
        ref = hit['ref']
    if type(ref) is not int:
        raise ValueError('Expected numeric snapshot reference')
    if not all(type(n) is int and n >= 0 for n in (limit, chars)):
        raise ValueError('limit and chars must be non-negative integers')
    # Track controls revealed by the action, including previously hidden menu items.
    js(r"""(()=>{const prior=document[Symbol.for('browsered.beforeClick')]=new WeakSet(
        Array.from(document.querySelectorAll('button,a,input,select,textarea,[role],[contenteditable],summary,div,span,li,label,[onclick],[aria-haspopup],[tabindex]'))
        .filter(e=>e.checkVisibility({opacityProperty:true,visibilityProperty:true})));
        prior.lines=new Set(document.body.innerText.split('\n').map(s=>s.trim()));})()""")
    def dispatch():
        if not hovering:
            return click_ready(ref, timeout=timeout)
        if js('document.hidden'):
            cdp('Page.bringToFront')
        point = _ready_point(ref,timeout)
        cdp('Input.dispatchMouseEvent',type='mouseMoved',x=point['x'],y=point['y'])
    try:
        status = _after_action(dispatch, selector, wait_for, timeout)
        if hovering and not wait_for:
            js("""new Promise(resolve=>{
              const start=performance.now();
              function ready(){
                const prior=document[Symbol.for('browsered.beforeClick')];
                if(!prior || performance.now()-start>650 || Array.from(document.querySelectorAll('label,[role=menu],[role=listbox],[role=menuitem],[role=option],a[href],button,[role=button],[aria-haspopup]')).some(e=>!prior.has(e)&&e.checkVisibility({opacityProperty:true,visibilityProperty:true})&&e.getClientRects().length)) return resolve(true);
                requestAnimationFrame(ready);
              }
              setTimeout(()=>resolve(false),700);ready();
            })""")
        result = snapshot(selector, limit, chars)
        ids = [int(line[1:line.index(']')]) for line in result['controls']]
        added = js(r"""(ids=>{
            const before=document[Symbol.for('browsered.beforeClick')];
            delete document[Symbol.for('browsered.beforeClick')];
            const refs=document[Symbol.for('browsered.snapshot')];
            if(!before) return {ids:[]};
            const fresh=document.body.innerText.split('\n').map(s=>s.trim()).filter(s=>s&&!before.lines.has(s));
            return {ids:ids.filter(id=>{const e=refs.get(id)?.();return e && !before.has(e)}),
                    text:fresh.length<=16 ? fresh.join('\n').slice(0,600) : ''};
        })("""+json.dumps(ids)+')')
        if status=='changed' and selector=='body' and added.get('text') and chars:
            result['newText']=added['text'][:chars]
        if added['ids']:
            result = {'revealed': [line for line, ident in zip(result['controls'],ids) if ident in added['ids']], **result}
        return _CompactView(result, observation=status)
    except Exception as exc:
        if str(exc).startswith('No click sent: stale reference'):
            fresh = snapshot(selector, min(limit, 8), 0)
            raise RuntimeError(f"No click sent: stale reference. Current controls: {fresh['controls']}") from exc
        raise RuntimeError(f'Inspect before retrying: {exc}') from exc
    finally:
        try:
            js("void delete document[Symbol.for('browsered.beforeClick')]")
        except Exception:
            pass


def visual_controls(selector='button,[role=button]', limit=24):
    """Number visible buttons on a screenshot. Coordinates are CSS pixels."""
    points = js("""(([selector,limit])=>{
      const points=[];
      for(const e of document.querySelectorAll(selector)) {
        if(points.length>=limit) break;
        const r=e.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
        if(e.checkVisibility({opacityProperty:true,visibilityProperty:true}) && e.contains(document.elementFromPoint(x,y)))
          points.push([Math.round(x),Math.round(y),r.top,r.left]);
      }
      return [innerWidth,innerHeight,points];
    })("""+json.dumps([selector,limit])+')')
    w,height,buttons=points
    _numbered_image(w,height,buttons)
    return {i:pos[:2] for i,pos in enumerate(buttons,1)}


def _numbered_image(w,height,buttons,refs=False):
    from PIL import Image, ImageDraw, ImageFont
    path=capture_screenshot(_image_path('buttons'),max_dim=1600)
    with Image.open(path) as image:
        draw=ImageDraw.Draw(image)
        font=ImageFont.load_default(size=17)
        if refs and buttons:
            # Keep icons unobscured. Put enlarged, labelled crops beside the viewport.
            cells = buttons[:24]
            rows = min(len(cells),max(1,image.height//128))
            canvas = Image.new('RGB',(image.width+((len(cells)+rows-1)//rows)*136,max(128,image.height)),'#182034')
            canvas.paste(image)
            draw = ImageDraw.Draw(canvas)
            for i,(ref,box) in enumerate(cells):
                x,y = image.width+(i//rows)*136,(i%rows)*128
                rect = tuple(round(v*(image.width/w if k%2==0 else image.height/height)) for k,v in enumerate(box))
                crop = image.crop((max(0,rect[0]),max(0,rect[1]),min(image.width,rect[2]),min(image.height,rect[3])))
                if min(crop.size)<1: continue
                scale = min(124/crop.width,94/crop.height)
                crop = crop.resize((max(1,round(crop.width*scale)),max(1,round(crop.height*scale))))
                canvas.paste(crop,(x+(136-crop.width)//2,y+5))
                draw.text((x+12,y+100),str(ref),font=font,fill='#ffe347')
            canvas.save(path)
            print(path)
            return
        for i,(_,_,top,left) in enumerate(buttons,1):
            x=max(0,min(image.width-28,int(left*image.width/w)))
            y=max(0,int(top*image.height/height)-23)
            draw.rectangle((x,y,x+27,y+21),fill='#ffe347')
            draw.text((x+3,y),str(i),font=font,fill='black')
        image.save(path)
    print(path)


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
        # checkVisibility walks the ancestor chain and respects display:none /
        # visibility:hidden / opacity:0 on parents, which a getComputedStyle
        # check on the element alone misses (it returns the descendant's own
        # style, not the inherited "is this rendered" state). Falls back to
        # the per-element CSS check on older Chrome that lacks checkVisibility.
        check = (
            f"(()=>{{const e=document.querySelector({json.dumps(selector)});"
            f"if(!e)return false;"
            f"if(typeof e.checkVisibility==='function')"
            f"return e.checkVisibility({{checkOpacity:true,checkVisibilityCSS:true}});"
            f"const s=getComputedStyle(e);"
            f"return s.display!=='none'&&s.visibility!=='hidden'&&s.opacity!=='0'}})()"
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
            return dict(snapshot(), download_control=bool(ready))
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
