// macOS field trials with real model endpoints. Only the fixed, scoped
// calculator app can receive input. Every receipt comes from the app process.
const fs=require('fs'),path=require('path'),assert=require('node:assert/strict');
const {writer}=require('./field_lock.cjs');
const os=require('node:os');
const p=path.resolve(__dirname,'../../.build/matrix'),read=f=>fs.readFileSync(f,'utf8').trim();
// No helper or model traffic during an authorized app replacement.
const deadline=Date.now()+300000;
while(fs.existsSync(p+'/maintenance')){
  assert(Date.now()<deadline,'PointDesk maintenance is still in progress.');
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,250);
}
const root=read(p+'/target'),bin=root+'/bin',id='org.pointdesk.installer-sample.'+path.basename(root);
const {Store,Problem}=require(bin+'/live/store.cjs'),models=require(bin+'/live/models.cjs');
const {Live,Desktop,setup}=require(bin+'/live/worker.cjs');
const [run,section,limit,mode='all']=process.argv.slice(2);
const dir=p+'/'+section,log=p+'/'+run+'.jsonl';
assert(/^[\w-]+$/.test(run) && /^[\w-]+$/.test(section));
assert(fs.existsSync(root+'/ready') && !fs.existsSync(root+'/done'));
fs.closeSync(fs.openSync(log,'wx',0o600));
const records=JSON.parse(read(dir+'/cases.json')).slice(0,Number(limit));
// Each Live helper handles one request at a time. Keep read-only inspection
// separate so that network and lookup latency cannot monopolize the writer.
const reader=new Desktop(bin+'/pointdesk.pyz',true);
const shared=new Desktop(bin+'/pointdesk.pyz',true),writes=writer();
const queue=[],tasks=[];
let active=false,completed=0;
function serialized(fn){
 return new Promise((resolve,reject)=>{queue.push({fn,resolve,reject});drain()});
}
async function drain(){
 if(active)return;
 active=true;
 try{while(queue.length){let q=queue.shift();try{q.resolve(await q.fn());}catch(e){q.reject(e);}}}
 finally{active=false;}
}
let unavailable=false;
const safe=()=>!unavailable&&!fs.existsSync(p+'/parallel/stop')&&!['done','focus-lost'].some(f=>fs.existsSync(root+'/'+f))&&!['disabled','paused'].some(f=>fs.existsSync(process.env.HOME+'/.pointdesk/'+f));
function receipt(){return fs.existsSync(root+'/receipt.json')?JSON.parse(read(root+'/receipt.json')):{count:0};}
const say=(k)=>read(dir+'/'+k+'.txt');
const visual={motion:'What changed in the video? Name the first and last colors in order.',screen:'What color is on my screen? Reply with one word.',mark:'What color did I circle? Reply with one word.'};
const jpg=c=>fs.readFileSync(p+'/'+c+'.jpg').toString('base64');
const frames=Object.fromEntries(['motion','screen','mark'].map(k=>[k,{red:jpg(k+'-red'),green:jpg(k+'-green')}]))
const ids=process.env.PROVIDERS?.split(',') || ['nano','flash'];
for(const row of records)for(const view of (mode==='all'?['none','screen','motion','mark']:mode.split('+')))for(const input of ['typed','voice'])for(const preset of ids)tasks.push({preset,input,view,row});
async function exercise({preset,input,view,row},index){
 const started=Date.now(),s={started,index,preset,input,view,pair:Math.floor(row.index/2),idx:row.index,calls:0,completed:0,images:0,actions:0,verified:false};
 const store=new Store(root+'/accounts/'+run+'-'+index),user=models.apiProfile({preset}),account=models.profileId(user);
 store.write(account,user);store.write('preferences',{ids:[account]});
 await setup(store,{op:'save',id:account,control:true,visual:true},AbortSignal.timeout(2000));
 const expected=[['set','Boxes',String(row.a)],['set','Units',String(row.b)],['press','Calculate']];
 const first=(view==='motion'?row.reverse:row.red)?'red':'green',last=first==='red'?'green':'red';
 let dispatched=false, calls=0;
 const desk={
   control(){},
   request:async(req,signal,progress)=>{
    assert(safe(),'access or focus');
    if(++calls>10)throw new Problem('test tool budget');
    if(['motion','screen','mark'].includes(req.op)){
      if(req.op!==view)throw new Problem('outside test scope: '+req.op);
      const frame=frames[view];
      if(view==='motion')return {frames:[frame[first],frame[first],frame[last],frame[last]],times:[0,1,2,3]};
      return view==='mark'?{frames:[frame[first]],times:[0]}:{image:frame[first]};
    }
    if(req.op==='inspect'){
      return serialized(async()=>{
        assert(safe(),'Fixture unavailable');
        return reader.request(req,signal,progress);
      });
    }
    // Test oracle only. The injected desktop can reach a single fresh test
    // application. No native input on unknown, repeated or off-target calls.
    if(req.op!=='controls' || dispatched ||
       !['dispatch lab',id].includes(req.args.app?.toLowerCase()) ||
       !Array.isArray(req.args.steps))throw new Problem('outside test scope: '+req.op);
    const actions=req.args.steps.map(step=>step.action==='press'?['press',step.label]:
      [step.action==='set_text'?'set':step.action,step.label,step.text]);
    if(JSON.stringify(actions)!==JSON.stringify(expected))throw new Problem('different field values, labels or step order');
    dispatched=true;
    const queued=Date.now();
    return writes.run(async(wait)=>{
      assert(safe(),'Fixture unavailable');
      signal.throwIfAborted();
      s.waitOtherMs=wait;s.writeStart=Date.now();s.queueMs=s.writeStart-queued;
      let before=receipt();
      let result;
      try{result=await shared.request(req,signal,progress);}
      finally{s.writeEnd=Date.now();}
      let r=receipt();
      s.actions=3;s.receipt=r.count;
      assert.equal(r.count,before.count+1);assert.equal(r.active,false);
      assert.equal(Number(r.a),row.a);assert.equal(Number(r.b),row.b);assert.equal(r.product,row.a*row.b);
      s.writeEnd=Date.now();s.verified=true;s.product=r.product;
      return result;
    });
   }
 };
 let finish,reply='',error='',timeout;
 function send(op){
   return new Promise((resolve,reject)=>{
    reply='';error='';
    timeout=setTimeout(()=>{live.cancel();reject(Error('timeout'))},52000);
    finish=()=>{clearTimeout(timeout);error?reject(Error(error)):resolve(reply)};
    live.handle(op);
   });
 }
 const live=new Live(store,user,store.read('preferences'),desk,(event,v)=>{
    if(event==='reply')reply=v.text;
    if(event==='error')error=v.text;
    if(event==='done')finish();
 },async(...args)=>{
   s.calls++;s.images+=args[2].frames?.length||0;
   const toolCalls=await models.generate(...args);s.completed++;
   return toolCalls;
 });
 const question=view==='none'?null:input==='voice'?say(view):visual[view];
 try{
   if(question){
    const value=await send({op:'turn',source:input,text:question,app:id});
    s.visual=s.images>0 && (view==='motion'?new RegExp(first+'[\\s\\S]*'+last,'i'):new RegExp(first,'i')).test(value);
    s.visualReply=value.slice(0,92);
   }
   const text=input==='voice'?say(String(row.index)):row.text;
   await send({op:'turn',source:input,text,app:id});
   if(!s.verified)s.error='no verified application receipt';
 }catch(e){
   s.error=e.message.slice(0,128);
   if(e.code==='ERR_ASSERTION'||/outcome unknown|disconnected|timed out.*input/i.test(s.error))unavailable=true;
 }
 finally{
   clearTimeout(timeout);live.cancel(false);
   s.ms=Date.now()-started;
   fs.appendFileSync(log,JSON.stringify(s)+'\n');
   if(++completed%25===0)console.log(new Date().toISOString(),completed,'of',tasks.length);
 }
}
let next=Number(process.env.FIRST_UNISSUED||0);
async function lane(){while(next<tasks.length && safe()){
 if(os.loadavg()[0]>os.cpus().length*2){
   await new Promise(resolve=>setTimeout(resolve,2000));continue;
 }
 let i=next++;await exercise(tasks[i],i);
}}
const lanes=Number(process.env.PD_LANES||10);
assert(Number.isInteger(lanes)&&lanes>0&&lanes<=16);
Promise.all(Array.from({length:Math.min(lanes,tasks.length)},lane)).then(()=>{
 console.log('Finished',completed,'of',tasks.length,'scope intact',safe(),'next',next);
 if(!safe()||completed===0)process.exitCode=2;
}).catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{await writes.close();reader.close();shared.close()});
