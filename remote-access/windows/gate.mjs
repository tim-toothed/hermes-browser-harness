import {rmSync, readFileSync, existsSync, writeFileSync} from 'node:fs';
import {randomBytes} from 'node:crypto';
import {createInterface} from 'node:readline';

const input = createInterface({input: process.stdin});
const cookie = '__Host-bh=' + randomBytes(32).toString('hex');
const html = readFileSync(new URL('./otp.html',import.meta.url),'utf8');
let cfg, used=false, attempts=0;
function alive() {
  return Date.now()<cfg.until && existsSync(cfg.lock) && !existsSync(cfg.lock.replace(/\.shared$/, ".stop")) && existsSync(cfg.config);
}
function valid(req) {
  return alive() && req.headers.host===cfg.host && used &&
    req.headers.cookie?.split(/;\s*/).includes(cookie);
}
export const gate = {
  socket({req}) { return valid(req) && req.headers.origin===cfg.base; },
  http(req,res) {
    res.setHeader('Cache-Control','no-store');
    res.setHeader('Referrer-Policy','no-referrer');
    res.setHeader('X-Frame-Options','DENY');
    const deny = status => { res.writeHead(status); res.end('{}'); return false; };
    if (!alive() || req.headers.host!==cfg.host) return deny(403);
    if (req.url!==cfg.path) {
      if (!valid(req) || (req.method!=='GET' && req.headers.origin!==cfg.base)) return deny(403);
      return true;
    }
    if (used || attempts>=5) return deny(410);
    if (req.method==='GET') {
      res.setHeader('Content-Type','text/html; charset=utf-8');
      res.end(html.replace('__ACTION__',cfg.path).replace('__STATUS__',''));
    } else if (req.method==='POST' && req.headers.origin===cfg.base) {
      let body='';
      req.on('data', b=>{ body+=b; if(body.length>128) req.destroy(); });
      req.on('end',()=>{
        if (!alive() || used || attempts>=5) return deny(410);
        attempts++;
        if (new URLSearchParams(body).get('otp')!==cfg.otp) return deny(401);
        used=true;
        res.setHeader('Set-Cookie',cookie+'; Secure; HttpOnly; SameSite=Strict; Path=/');
        res.setHeader('Content-Type','application/json');
        res.end('{"location":"/"}');
      });
    } else return deny(403);
    return false;
  }
};
input.once('line', async line=>{
  cfg=JSON.parse(line);
  input.close();
  cfg.host=new URL(cfg.base).host;
  setInterval(()=>{if(!alive()) process.exit(0);},200);
  const {startBridge}=await import('./protected.js');
  await startBridge({target:cfg.ws,targetId:cfg.target,listenHost:'127.0.0.1',listenPort:cfg.port,maxFps:30});
  process.on('exit',()=>rmSync(cfg.ready,{force:true}));
  writeFileSync(cfg.ready,'OK',{flag:'wx'});
});
