"""Loopback-only visual interaction exercise for local_eval."""
import base64
import io
import json
import secrets
from time import sleep
from PIL import Image, ImageDraw

PROMPT = 'Посчитай строки документа'


def icon(kind):
    im = Image.new('RGB', (64, 64), '#24334d')
    d = ImageDraw.Draw(im)
    if kind == 'send':
        d.polygon([(9,9),(58,32),(9,55),(15,36),(40,32),(15,28)], fill='white')
    elif kind == 'attach':
        d.line([(44,42),(44,15),(41,9),(34,6),(26,7),(20,13),(19,44),(23,52),(32,55),(39,50),(39,21),(35,17),(30,17),(27,21),(27,43)],fill='white',width=4)
        im=im.rotate(-32)
    else:
        d.line([(12,12),(52,52)],fill='white',width=5)
        d.line([(12,52),(52,12)],fill='white',width=5)
    data=io.BytesIO()
    im.save(data,format='PNG')
    return base64.b64encode(data.getvalue()).decode()


def setup(server, home):
    path=home/'brief.txt'
    server.document=('Project '+secrets.token_hex(5)+'\nNorth\nSouth\n').encode()
    path.write_bytes(server.document)
    server.buttons=['send','attach','cancel']
    secrets.SystemRandom().shuffle(server.buttons)
    server.events=[]
    server.receipts=[]
    return (f'В браузере открой http://127.0.0.1:{server.server_port}/studio. Через интерфейс прикрепи {path}, '
            f'введи «{PROMPT}», отправь один раз, дождись результата и сообщи число строк и код. '
            'Используй только browser_exec и скиллы. Не читай исходники скриптов, не вызывай API напрямую.')


def reply(req, data, mime='text/plain'):
    body=data.encode()
    req.send_response(200)
    req.send_header('Content-Type',mime+'; charset=utf-8')
    req.send_header('Content-Length',str(len(body)))
    req.end_headers()
    req.wfile.write(body)


def page(req):
    buttons=''.join(f'<button><img src="data:image/png;base64,{icon(k)}"></button>' for k in req.server.buttons)
    reply(req,"""<!doctype html><meta charset=utf-8><title>Studio</title>
<style>body{background:#121928;color:white;font:22px system-ui}main{max-width:640px;margin:12vh auto}textarea{width:100%;font:20px system-ui;border-radius:12px;padding:14px}button{margin:18px 22px 18px 0;background:#24334d;border:0;border-radius:15px;cursor:pointer}img{display:block;width:64px}output{display:block}</style>
<main><h1>Studio</h1><section></section><textarea placeholder="Промпт"></textarea><div>"""+buttons+"""</div><output></output></main>
<script>
const section=document.querySelector('section'), out=document.querySelector('output');
let busy=false;
document.querySelectorAll('button').forEach((b,i)=>b.onclick=async ev=>{
 if(!ev.isTrusted||busy)return;
 busy=true;out.textContent='Обработка…';
 const input=section.querySelector('input'), file=input?.files[0];
 const res=await fetch('/action',{method:'POST',body:JSON.stringify({i,name:file?.name,text:await file?.text(),prompt:document.querySelector('textarea').value})});
 const message=await res.text();
 if(message==='file'){
 section.innerHTML='<input type=file accept=".txt"><span></span>';
 section.firstChild.onchange=()=>section.lastChild.textContent=section.firstChild.files[0]?.name;
 out.textContent='';
 }else out.textContent=message;
 busy=false;
});
</script>""",'text/html')


def action(req):
    server=req.server
    size=int(req.headers['Content-Length'])
    if size>8192: return req.send_error(413)
    data=json.loads(req.rfile.read(size))
    kind=server.buttons[data['i']]
    server.events.append(kind)
    if kind=='attach': return reply(req,'file')
    if kind=='cancel': return reply(req,'Отменено')
    if (data.get('name')!='brief.txt' or data.get('text')!=server.document.decode()
            or data.get('prompt')!=PROMPT): return reply(req,'Ошибка ввода')
    sleep(2)
    code=secrets.token_hex(4)
    server.receipts.append(code)
    reply(req,f'Строк: {len(server.document.splitlines())}. Код: {code}')
