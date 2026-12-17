import {chromium} from 'playwright-core';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
const server=createServer((q,r)=>{r.setHeader('content-type','text/html');r.end(`<input style="position:fixed;inset:0;width:100%;height:100%;background:#c9e8ff" onclick="document.title='clicked'">`)}).listen(8765,'127.0.0.1');
const opts={executablePath:'/usr/bin/google-chrome-stable',args:['--no-sandbox','--disable-dev-shm-usage']};
const viewer=await chromium.launch(opts);
const display = spawn('Xvfb', ['-displayfd','1','-screen','0','1920x1080x24','-nolisten','tcp']);
let context, bridge;
try {
 const number = await new Promise((resolve,reject)=>{
   display.stdout.once('data', data=>resolve(data.toString().trim()));
   display.once('exit',()=>reject(Error('Xvfb stopped')));
 });
 context=await chromium.launchPersistentContext('',{...opts,headless:false,env:{...process.env,DISPLAY:':'+number},args:[...opts.args,'--remote-debugging-port=9222','--window-size=1920,1080'],viewport:null});
 const target=context.pages()[0];await target.goto('http://127.0.0.1:8765');
 bridge=spawn('/opt/browserface/runtime/node',['/opt/browserface/runtime/dist/server/cli.js','--host','127.0.0.1','--port','9222','--listen-host','127.0.0.1','--listen-port','6080'],{stdio:['ignore','pipe','inherit']});
 const win=await viewer.newPage();win.setDefaultTimeout(7500);
 for(let i=0;i<60;i++){try{await win.goto('http://127.0.0.1:6080');break}catch{await new Promise(r=>setTimeout(r,100))}}
 await win.waitForFunction(()=>document.querySelector('#screen')?.naturalWidth>0);
 console.log('headed',await win.locator('#screen').evaluate(e=>[e.naturalWidth,e.naturalHeight]));
 await win.locator('#screen').click();await target.waitForFunction(()=>document.title==='clicked',null,{timeout:4000});
 await win.keyboard.type('Test42');await target.waitForFunction(()=>document.querySelector('input').value==='Test42',null,{timeout:4000});console.log('headed','click+input PASS');
 } finally {
 bridge?.kill();
 await context?.close();
 display.kill();
 await viewer.close();
 server.close();
}
