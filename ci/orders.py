from html import escape
from time import sleep
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs


class Orders(BaseHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        except ConnectionResetError:
            pass

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == '/studio' and hasattr(self.server, 'buttons'):
            from studio import page
            return page(self)
        if self.path == '/spa':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(b"""<header>News</header><input type=search><main><ul><li>Old A</li><li>Old B</li></ul></main>
<script>
const main=document.querySelector('main');
document.querySelector('input').onkeydown=async e=>{
 if(e.key!=='Enter')return;
 history.pushState({},'', '/results');
 document.querySelector('header').textContent='Updated';
 if(!e.target.value)return;
 main.setAttribute('aria-busy','true');
 const result=await (await fetch('/api/shop')).json();
 main.innerHTML='<ul><li>Result '+result[0]+'</li><li>Result B</li></ul>';
 main.setAttribute('aria-busy','false');
};
</script>""")
            return
        if self.path in ("/shop", "/shop-empty", "/shop-error"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"""<h1>North Store</h1><main aria-busy=true>Loading...</main>
<script>
const panel=document.querySelector('main');
fetch('/api'+location.pathname).then(async response=>{
 if (!response.ok) throw Error('HTTP '+response.status);
 const rows=await response.json();
 panel.innerHTML=rows.length?'<table><tr><td>'+rows[0]+'</td></tr></table>':'<p id="empty">No orders</p>';
}).catch(e=>{panel.innerHTML='<p role="alert">'+e.message+'</p>'})
.finally(()=>panel.setAttribute('aria-busy','false'));
</script>""")
            return
        if self.path in ("/api/shop", "/api/shop-empty", "/api/shop-error"):
            sleep(1.5)  # Deliberately slow fixture backend, not an agent wait.
            if self.path.endswith("-error"):
                return self.send_error(503)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"[]" if self.path.endswith("-empty") else b"[1042]")
            return
        if self.path != "/orders":
            return self.send_error(404)
        self.server.visits += 1
        if self.server.writes:
            self.server.readback = True
        html = "<h1>Заказы</h1>"
        for number, note in self.server.notes.items():
            html += f'<form method="post" action="/{number}">Заказ {number} <input aria-label="Комментарий {number}" name="note" value="{escape(note, quote=True)}"><button>Сохранить черновик</button></form>'
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html.encode())

    def do_POST(self):
        if self.path == '/action' and hasattr(self.server, 'buttons'):
            from studio import action
            return action(self)
        number = self.path[1:]
        note = parse_qs(
            self.rfile.read(int(self.headers["Content-Length"])).decode()
        ).get("note", [""])[0]
        self.server.writes.append((number, note))
        if number not in self.server.notes:
            return self.send_error(400)
        self.server.notes[number] = note
        self.send_response(303)
        self.send_header("Location", "/orders")
        self.end_headers()


def orders():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Orders)
    server.notes = {"1041": "Самовывоз", "1042": ""}
    server.writes = []
    server.visits = 0
    server.readback = False
    Thread(target=server.serve_forever, daemon=True).start()
    return server
