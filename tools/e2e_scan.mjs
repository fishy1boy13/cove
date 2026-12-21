import {spawn} from 'node:child_process'; import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path'; import {createRequire} from 'node:module';
const {chromium}=createRequire(import.meta.url)('playwright'); const ROOT=new URL('..', import.meta.url).pathname.replace(/\/$/, ''); const PORT=8467, B='http://127.0.0.1:'+PORT;
const dd=fs.mkdtempSync(path.join(os.tmpdir(),'fp-e2e-'));
const srv=spawn('python3',['-I','app/server.py'],{cwd:ROOT,env:{...process.env,PORT:String(PORT),HOST:'127.0.0.1',DATA_DIR:dd},stdio:'ignore'});
const api=async(m,p,b)=>{const r=await fetch(B+p,{method:m,headers:{'Content-Type':'application/json'},body:b?JSON.stringify(b):undefined});return r.json().catch(()=>({}));};
try{
 for(let i=0;i<100;i++){try{if((await fetch(B+'/api/health')).ok)break}catch(e){}await new Promise(r=>setTimeout(r,100))}
 // recipe using cheerios
 const d=await api('POST','/api/recipes/import-text',{text:'Cereal bars\nServes 4\nIngredients\n2 cups cheerios\n1 cup honey\nInstructions\nMix and press.'}); await api('POST','/api/recipes',d);
 for(const code of ['016000275263','3017620422003','5449000000996']){
   const r=await api('POST','/api/stock/scan',{code,mode:'in'});           // unknown -> draft
   const dr=r.draft; const pr=await api('POST','/api/products',{...dr,qty:1}); console.log(code,r.result,'->',pr.id,pr.name,'|',pr.brand,'|',pr.size_text,'|',pr.serving_size,'| type',pr.type,'| img',pr.image_url);
 }
 await new Promise(r=>setTimeout(r,500));
 const list=await api('GET','/api/products'); const ch=list.find(p=>/cheerios/i.test(p.name));
 const b=await chromium.launch({executablePath:'/usr/bin/chromium'});
 for(const [n,vp] of [['phone',{width:390,height:844}],['desktop',{width:1500,height:1000}]]){
  const pg=await (await b.newContext({viewport:vp})).newPage(); pg.on('pageerror',e=>console.log('pageerror',e.message));
  await pg.goto(B+'/#stock/'+ch.id); await pg.waitForTimeout(1200); await pg.screenshot({path:ROOT+'/shots/'+n+'-item.png',fullPage:true});
 }
 await b.close();
}finally{srv.kill();fs.rmSync(dd,{recursive:true,force:true})}
