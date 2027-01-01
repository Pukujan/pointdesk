// Provider workload for isolated browser forms. Replies are data. No browser commands here.
const path=require('node:path'),fs=require('node:fs'),assert=require('node:assert/strict');
const p=path.resolve(__dirname,'../../.build/matrix/parallel');
const dir=path.join(process.env.HOME,'Applications/PointDesk.app/Contents/Resources/live');
const {Store}=require(dir+'/store.cjs'),models=require(dir+'/models.cjs');
const label=process.argv[2]||'browser';
assert(/^[a-z0-9-]+$/.test(label));
const file=p+'/'+label+'-plans.jsonl';
fs.closeSync(fs.openSync(file,'wx',0o600));
const root=fs.mkdtempSync(p+'/web-model-');
const system='Plan a local form edit. Output only the JSON array ["exact editable label","exact requested value","exact button label"]. Copy case and digits. Do not act.';
const extra=label==='quoted';
let next=extra?400:0;
async function item(index){
 const preset=index%2?'flash':'nano',mode=index%4<2?'background':'minimized',row=Math.floor(index/4);
 const store=new Store(root+'/'+index),profile=models.apiProfile({preset});
 const code=(mode==='background'?'Copper':'Birch')+'-'+(preset==='nano'?'N':'F')+String(1900+row);
 const r={index,mode,preset,started:Date.now(),code,planned:false};
 const prompt=extra?'Put "'+code+'" in "Draft". Choose "Store sample".':['Replace the Draft field with '+code+' then click Store sample.',
 'Click Store sample after entering '+code+' into Draft.',
 'Put '+code+' in Draft. Choose Store sample.'][row%3];
 const order=['Draft','Store sample','Other 1','Other 20'];
 if(row%2===1)order.reverse();
 let reply='';
 try {
   await models.generate(store,profile,{system,text:JSON.stringify({request:prompt,available:order})},chunk=>reply+=chunk,AbortSignal.timeout(36000));
   r.received=true;
   const a=JSON.parse(reply.trim().replace(/^```(?:json)?\s*/i,'').replace(/```$/,''));
   r.planned=JSON.stringify(a)===JSON.stringify(['Draft',code,'Store sample']);
   if(r.planned)r.steps=a;
   else r.mismatch=Array.isArray(a)?['field','value','button'].filter((_,i)=>a[i]!==['Draft',code,'Store sample'][i]):['format'];
 }catch{r.error=r.received?'invalid plan':'model unavailable'}
 r.ended=Date.now();
 fs.appendFileSync(file,JSON.stringify(r)+'\n');
}
async function lane(){
 while(next<(extra?560:400) && !['disabled','paused'].some(f=>fs.existsSync(process.env.HOME+'/.pointdesk/'+f)) && !fs.existsSync(p+'/stop'))await item(next++);
}
Promise.all(Array.from({length:extra?2:3},()=>lane())).then(()=>console.log('Finished',next));
