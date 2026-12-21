import {spawn} from 'node:child_process'; import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path'; import {createRequire} from 'node:module';
const {chromium}=createRequire(import.meta.url)('playwright'); const PORT=8469,B='http://127.0.0.1:'+PORT; const dd=fs.mkdtempSync(path.join(os.tmpdir(),'fp-pin-'));
const srv=spawn('python3',['-I','app/server.py'],{cwd:process.cwd(),env:{...process.env,PORT:String(PORT),HOST:'127.0.0.1',DATA_DIR:dd,NO_AUTO_ENRICH:'1'},stdio:'ignore'});
const api=(m,p,b)=>fetch(B+p,{method:m,headers:{'Content-Type':'application/json'},body:b?JSON.stringify(b):undefined}).then(async r=>({s:r.status,j:await r.json()}));
try{for(let i=0;i<100;i++){try{if((await fetch(B+'/api/health')).ok)break}catch(e){}await new Promise(r=>setTimeout(r,100))}
 const one=await api('POST','/api/recipes/import',{url:'https://www.pinterest.com/pin/237916792811466896/'});
 console.log('pin import',one.s,one.j.title,'|',one.j.source_url,'|',(one.j.ingredients||[]).length,'ingr |',(one.j.steps||[]).length,'steps | tags',one.j.tags,'| img',!!one.j.image_url);
 const brd=await api('POST','/api/recipes/pinterest-board',{url:'https://www.pinterest.com/willcook4smiles/recipes/'}); console.log('board',brd.s,brd.j.pins&&brd.j.pins.length);
 const ids=brd.j.pins.slice(0,3).map(p=>p.url); const job=await api('POST','/api/recipes/import-urls',{urls:ids});
 let j; for(let i=0;i<40;i++){await new Promise(r=>setTimeout(r,1500)); j=(await api('GET','/api/recipes/import-jobs/'+job.j.job_id)).j; if(j.state!=='running')break}
 console.log('job',j.state,'saved',j.saved.length,'errors',JSON.stringify(j.errors));
 const b=await chromium.launch({executablePath:'/usr/bin/chromium'}); const pg=await (await b.newContext({viewport:{width:390,height:844}})).newPage(); pg.on('pageerror',e=>console.log('pageerror',e.message));
 await pg.goto(B+'/#recipes'); await pg.waitForTimeout(800); await pg.getByRole('button',{name:'+ New'}).click(); await pg.getByRole('button',{name:'Import many'}).click(); await pg.waitForTimeout(300);
 await pg.fill('input[aria-label="Pinterest board link"]','https://www.pinterest.com/willcook4smiles/recipes/'); await pg.getByRole('button',{name:'Browse board'}).click(); await pg.waitForTimeout(4000);
 await pg.screenshot({path:'shots/phone-pinboard.png'}); await b.close()
}finally{srv.kill();fs.rmSync(dd,{recursive:true,force:true})}
