"""Loopback-only visual interaction exercise for local_eval."""
import base64
import io
import json
import secrets
from pathlib import Path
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


def setup(server, home, mode='studio'):
    server.mode=mode
    server.downloads=home/'downloads'
    server.downloads.mkdir()
    server.artifact=None
    path=home/'brief.txt'
    server.document=('Project '+secrets.token_hex(5)+'\nNorth\nSouth\n').encode()
    path.write_bytes(server.document)
    server.buttons=['send','attach','cancel']
    secrets.SystemRandom().shuffle(server.buttons)
    server.events=[]
    server.receipts=[]
    if mode!='studio':
        method='через меню вложений' if mode=='studio-menu' else 'перетаскиванием в область загрузки'
        return (f'Открой http://127.0.0.1:{server.server_port}/studio в браузере. Прикрепи {path} {method}. '
                f'Выбери модель Pro и формат 16:9. Введи «{PROMPT}». Отправь ровно один раз. '
                f'Дождись завершения, скачай result.txt через интерфейс в {server.downloads}, сообщи число строк и код. '
                'Только browser_exec и скиллы, без чтения исходников, прямых запросов к API или создания файлов вручную.')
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
    if req.server.mode!='studio':
        return advanced(req)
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


def advanced(req):
    server=req.server
    canvas=server.mode=='studio-canvas'
    controls=''.join(f'<button><img src="data:image/png;base64,{icon(k)}"></button>' for k in server.buttons)
    if canvas:
        controls='<canvas width=300 height=80></canvas>'
    html=Path(__file__).with_name('studio.html').read_text(encoding='utf8')
    reply(req,html.replace('CONTROLS',controls).replace('ICONS',json.dumps([icon(k) for k in server.buttons]) if canvas else '[]'),'text/html')


def action(req):
    server=req.server
    size=int(req.headers['Content-Length'])
    if size>8192: return req.send_error(413)
    data=json.loads(req.rfile.read(size))
    if server.mode!='studio' and data.get('event') in ('local','drop','download','cloud'):
        event=data['event']
        server.events.append(event)
        if event=='download' and server.artifact:
            req.send_response(200)
            req.send_header('Content-Disposition','attachment; filename="result.txt"')
            req.send_header('Content-Type','text/plain; charset=utf-8')
            req.end_headers()
            req.wfile.write(server.artifact)
            return
        return reply(req,'ok')
    kind=server.buttons[data['i']]
    server.events.append(kind)
    if kind=='attach': return reply(req,'file')
    if kind=='cancel': return reply(req,'Отменено')
    if (data.get('name')!='brief.txt' or data.get('text')!=server.document.decode()
            or data.get('prompt')!=PROMPT): return reply(req,'Ошибка ввода')
    if server.mode!='studio':
        if data.get('model')!='Pro' or data.get('ratio')!='16:9' or not data.get('edited'):
            return reply(req,'Проверьте параметры и текст')
    sleep(2 if server.mode=='studio' else 6)
    code=secrets.token_hex(4)
    server.receipts.append(code)
    server.artifact=f'Строк: {len(server.document.splitlines())}. Код: {code}'.encode()
    reply(req,f'Строк: {len(server.document.splitlines())}. Код: {code}')
