// Exercise installed account code with throwaway profiles, no Mac input
// or user material. Interrupt exactly at the first model delta.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const p=path.resolve(__dirname,'../../.build/matrix');
const dir=path.resolve(process.argv[3] || path.join(process.env.HOME,'Applications/PointDesk.app'),'Contents/Resources/live');
const {Store,Sessions}=require(dir+'/store.cjs'),{setup,Live}=require(dir+'/worker.cjs'),models=require(dir+'/models.cjs');
const runName=process.argv[2] || 'conversations';
assert(/^[A-Za-z0-9_-]+$/.test(runName));
const log=p+'/'+runName+'.jsonl';
fs.closeSync(fs.openSync(log,'wx',0o600));
const lanes=Number(process.env.PD_SESSION_LANES||2);
assert(Number.isInteger(lanes)&&lanes>=1&&lanes<=8);
const root=fs.mkdtempSync(p+'/speech-session-');
const pause=ms=>new Promise(r=>setTimeout(r,ms));
let n=0;
async function run(i){
 const only=process.env.PD_SESSION_PRESET;
 assert(!only || ['nano','flash'].includes(only));
 const preset=only || (i%2?'nano':'flash'),id=only?i:Math.floor(i/2);
 const store=new Store(root+'/'+i+'/assistant'),profile=models.apiProfile({preset});
 const label='Maple'+(4100+id),note='my project is '+label;
 const record={id,preset,started:Date.now(),verified:false,interrupted:false,received:0,completed:0,late:0};
 const key=models.profileId(profile);store.write(key,profile);store.write('preferences',{ids:[key]});
 await setup(store,{op:'save',id:key,control:false,visual:false},AbortSignal.timeout(3000));
 let live,watch=false,late=false,reply,failed,done;
 const send=(kind,r)=>{
   if(late && ['delta','reply','proposal','error'].includes(kind))record.late++;
   if(kind==='delta'&&watch){
     watch=false;
     live.handle({op:'cancel'});
     late=true;record.interrupted=true;
   }
   if(kind==='reply')reply=r.text;
   if(kind==='error'||kind==='failed')failed=true;
   if(['done','stopped'].includes(kind))done?.();
 };
 const driver={control(op){assert(['cancel','reset'].includes(op))},async request(r){assert.fail('Memory test should not use a desktop tool')}};
 live=new Live(store,profile,store.read('preferences'),driver,send,async(...args)=>{
   let received=false,chunk=args[3];
   args[3]=s=>{if(!received)record.received++;received=true;chunk(s)};
   const calls=await models.generate(...args);record.completed++;return calls;
 });
 const turn=async text=>{
   reply='';failed=false;
   await new Promise((resolve,reject)=>{
     let timer=setTimeout(()=>reject(Error('timeout')),44000);done=()=>{clearTimeout(timer);resolve()};
     live.handle({op:'turn',text});
   });
   if(failed)throw Error('provider');
 };
 try{
  await turn('Remember that '+note+'.');
  const notes=live.sessions.context().preferences;
  assert(notes.length===1 && notes[0].includes(label));
  const savedNote=notes[0];
  live.handle({op:'new'});assert.deepEqual(live.sessions.context().preferences,[savedNote]);
  watch=true;
  await turn('Describe a sample bicycle for item '+id+' in two sentences.');
  await pause(180);assert(record.interrupted && !reply && record.late===0);
  late=false;
  await turn('What is the exact name of my project? Just the name.');
  record.recalled=reply.toLowerCase().includes(label.toLowerCase());
  const active=live.sessions.active.id;
  assert(new Sessions(store,profile).select(active).answer===reply);
  assert.equal(new Sessions(store,models.apiProfile({preset:preset==='nano'?'flash':'nano'})).data.notes.length,0);
  live.handle({op:'new'});assert(!live.sessions.active);
  live.handle({op:'select',id:active});
  live.handle({op:'forget',note:savedNote});
  assert(!live.sessions.summary().chats.some(c=>c.id!==active));
  live.handle({op:'delete',id:active});
  const persisted=new Sessions(store,profile);
  assert.deepEqual(persisted.data.notes,[]);assert.equal(persisted.data.chats.length,0);
  record.verified=record.recalled;
 } catch(e){record.error=e.code==='ERR_ASSERTION'?'assertion':e.message==='timeout'?'timeout':'turn failed'}
 finally{live.cancel(false);record.ended=Date.now();fs.appendFileSync(log,JSON.stringify(record)+'\n')}
}
async function lane(){
 while(n<Number(process.env.PD_SESSION_CASES||200) && !fs.existsSync(p+'/parallel/stop') &&
       !['disabled','paused'].some(f=>fs.existsSync(process.env.HOME+'/.pointdesk/'+f)))await run(n++);
}
Promise.all(Array.from({length:lanes},lane)).then(()=>console.log('Complete',n)).catch(()=>{process.exitCode=1})
