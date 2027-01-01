const {spawn} = require('node:child_process');
const readline = require('node:readline');
const path = require('node:path');
const fs = require('node:fs');
const {Store,Sessions,Problem,check}=require('./store.cjs');
const oauth=require('./oauth.cjs');
const models=require('./models.cjs');

const issue=e=>e instanceof Problem ? e.message : e.name==='TimeoutError' ?
  'Connection timed out. I did not retry.' : 'Couldn’t connect. Check the server, model and network.';
const send=(event,fields={})=>process.stdout.write(JSON.stringify({event,...fields})+'\n');
function selected(store,id) {
  check(typeof id==='string' && /^(account|api)-[a-f0-9]{64}$/.test(id),'Choose a connection.');
  const p=store.read(id);
  check(p && models.profileId(p)===id,'Reconnect this account.');
  return p;
}
function settings(store){
  const config=store.read('preferences',{ids:[]});
  const accounts=config.ids.map(id=>{
    const account=models.info(selected(store,id));
    const saved=config.accessById?.[id] || (config.current===id ? config : null);
    if(saved)account.access={control:saved.control===true,visual:saved.visual===true};
    return account;
  });
  return {accounts,current:config.current,control:config.control!==false,visual:config.visual!==false,
          presets:models.presets.map(({id,name,model,base,vault})=>({id,name,model,base,vault:!!vault}))};
}
async function setup(store,req,signal,emit=send){
  const config=store.read('preferences',{ids:[]});
  let profile;
  if(req.op==='signin'){
    const previous=req.id?selected(store,req.id):null;
    check(!previous || previous.kind==='chatgpt','Choose ChatGPT.');
    profile=await oauth.connect(store,url=>emit('open',{url}),signal,previous);
  } else if(req.op==='api'){
    profile=models.apiProfile(req);
    let result='';
    await models.generate(store,profile,{system:'Connection test. No tools. Reply briefly.',text:'Reply OK.'},
      s=>result+=s,signal);
    check(result.trim(),'The model returned an empty response.');
  } else if(req.op==='choose'){
    profile=selected(store,req.id);
    if(profile.kind==='chatgpt') {
      const available=await models.catalog(store,profile,signal);
      check(available.includes(req.model),'Choose an available model.');
      profile=selected(store,req.id);
      profile.model=req.model;
    }
  } else if(req.op==='models'){
    const p=selected(store,req.id);
    check(p.kind==='chatgpt','Choose ChatGPT.');
    return {event:'models',models:await models.catalog(store,p,signal),account:models.info(p)};
  } else if(req.op==='disconnect'){
    const p=selected(store,req.id);
    if(config.accessById)delete config.accessById[req.id];
    if(p.kind==='chatgpt')await oauth.disconnect(store,p,signal);
    else{
      store.remove(req.id);
      config.ids=config.ids.filter(i=>i!==req.id);
    }
    if(config.current===req.id) delete config.current;
    store.write('preferences',config);
  } else if(req.op==='save' || req.op==='activate'){
    const p=selected(store,req.id);
    check(config.ids.includes(req.id) && models.info(p).connected,'Connect a provider first.');
    // Starting an existing connection never grants permissions. A different
    // model must get its own opt-in before it can receive screen contents.
    if(req.op==='save'){
      config.control=req.control===true;
      config.visual=req.visual===true;
      config.accessById={...config.accessById,[req.id]:{control:config.control,visual:config.visual}};
    } else if(config.current!==req.id) {
      const previous=config.accessById?.[req.id];
      config.visual=previous?.visual===true;
      config.control=previous?.control===true;
    }
    config.current=req.id;
    store.write('preferences',config);
    return {event:'saved',...models.info(p)};
  } else check(req.op==='list','Unexpected setup command.');
  if(profile){
    signal.throwIfAborted();
    const id=models.profileId(profile);
    store.write(id,profile);
    if(!config.ids.includes(id))config.ids.push(id);
    store.write('preferences',config);
    const account=models.info(profile);
    if(profile.kind==='chatgpt'){
      const catalog=await models.catalog(store,profile,signal);
      return {event:'models',models:catalog,account,...settings(store)};
    }
    return {event:'connected',account,...settings(store)};
  }
  return {event:'settings',...settings(store)};
}

class Desktop {
  constructor(archive,control) {
    this.pending=new Map();
    const child=this.child=spawn('/usr/bin/python3',['-I','-u',archive,'live-task',...(control?['--workspace']:[])],
      {stdio:['pipe','pipe','ignore']});
    this.closed=false;
    const end=()=>{
      this.closed=true;
      for(const r of this.pending.values())r.reject(new Problem('PointDesk controls disconnected. Check the app before repeating input.'));
      this.pending.clear();
    };
    child.on('error',end);child.on('exit',end);child.stdin.on('error',end);
    readline.createInterface({input:child.stdout}).on('line',line=>{
      let data;
      try {data=JSON.parse(line);} catch {end();return;}
      const r=this.pending.get(data.id);
      if(!r)return;
      if(data.progress){r.progress(data.text);return;}
      this.pending.delete(data.id);
      if(data.error)r.reject(new Problem(data.error));else r.resolve(data);
    });
  }
  control(op,id) {
    if(!this.closed)this.child.stdin.write(JSON.stringify({op,id})+'\n');
  }
  request(request,signal,progress=()=>{}) {
    signal.throwIfAborted();
    check(!this.closed,'PointDesk controls are unavailable. End Live and reconnect.');
    return new Promise((resolve,reject)=>{
      const abort=()=>{this.pending.delete(request.id);this.control('cancel',request.id);reject(signal.reason);};
      signal.addEventListener('abort',abort,{once:true});
      const clean=fn=>value=>{signal.removeEventListener('abort',abort);fn(value);};
      this.pending.set(request.id,{resolve:clean(resolve),reject:clean(reject),progress});
      this.child.stdin.write(JSON.stringify(request)+'\n');
    });
  }
  close(){this.child.stdin.end();}
}
const {available,guide,vision}=require('./tools.cjs');
const {trace}=require('./trace.cjs');
const {randomUUID}=require('node:crypto');
const {setTimeout:delay}=require('node:timers/promises');

class Live {
  constructor(store,profile,config,desk,emit=send,generate=models.generate) {
    Object.assign(this,{store,profile,config,desk,emit,generate});
    this.sessions=new Sessions(store,profile);
  }
  enabled(){return !fs.existsSync(path.join(this.store.root,'..','disabled'));}
  summary(){this.emit('sessions',this.sessions.summary());}
  cancel(show=true,reason='stop'){
    const cur=this.cur;
    this.cur=null;
    if(cur){
      cur.log('cancel',cur.operation,reason);
      cur.controller.abort();
      this.desk.control('cancel',cur.id);
      if(cur.text && !cur.forgot && reason!=='disabled'){
        const message='Interrupted. Check the outcome of any dispatched input before continuing.';
        this.sessions.record(cur.text,message,{status:'interrupted',observations:cur.observations,remembered:cur.remembered});
        this.sessions.scratch.push({interrupted:true,operation:cur.operation});
        this.sessions.scratch=this.sessions.scratch.slice(-32);
      }
    }
    if(show)this.emit('stopped',{text:'Stopped.'});
  }
  handle(r){
    if(!this.enabled()){this.cancel(false,'disabled');this.emit('failed',{text:'PointDesk is off.'});return;}
    if(['hold','resume'].includes(r.op)){
      if(this.cur){
        this.cur.held=r.op==='hold';
        this.cur.log(r.op);
        this.desk.control(r.op,this.cur.id);
        if(!this.cur.held)this.cur.flush?.();
      }
      return;
    }
    if(r.op==='cancel'){this.cancel(!r.unheard,r.unheard?'unheard':'stop');return;}
    if(['new','select','delete','clear','forget'].includes(r.op)){
      this.cancel(false,'session');
      const s=this.sessions;
      if(r.op==='forget'){
        if(s.data.notes.includes(r.note))s.note('forget',r.note);
      }else if(r.op==='delete'||r.op==='clear')s.delete(r.id || s.data.current);
      else s.select(r.op==='new'?null:r.id);
      this.desk.control('reset','');
      this.emit('restore',s.turns.at(-1)||{});
      this.summary();return;
    }
    check(r.op==='turn'&&typeof r.text==='string'&&r.text.trim(),'Enter a request.');
    const text=r.text.trim();
    this.cancel(false,'next_turn');
    const id=randomUUID();
    const cur=this.cur={id,controller:new AbortController(),log:trace(this.store.root,id,r.source),
      text,observations:[],remembered:[],transient:false};
    cur.log('start');
    this.emit('start',{text});
    return this.task(cur,text,r).catch(e=>{
      if(this.cur!==cur)return;
      cur.log('failure',cur.operation,e.name==='TimeoutError'?'timeout':cur.stage);
      const failure=cur.stage==='tool' && !(e instanceof Problem)
        ? 'Couldn’t confirm that action. Check the target before repeating input.' : issue(e);
      if(!cur.forgot)this.sessions.record(text,failure,{status:'failed',observations:cur.observations,remembered:cur.remembered});
      this.emit('error',{text:failure});
    }).finally(()=>{
      if(this.cur===cur){this.cur=null;this.emit('done');this.summary();}
    });
  }
  async task(cur,text,r) {
    const {signal}=cur.controller;
    const ready=async()=>{
      while(cur.held)await delay(25,undefined,{signal});
      signal.throwIfAborted();
      check(this.enabled(),'PointDesk is off.');
    };
    const history=[], seen=new Set();
    const context=this.sessions.context();
    const tools=available(this.config);
    let front=r.app;
    for(;;){
      await ready();
      cur.stage='model';cur.operation=undefined;
      cur.log('model_start',undefined,undefined,{turns:context.recent.length,tools:tools.length,round:history.length});
      this.emit('status',{text:'Thinking'});
      let reply='',shown='';
      cur.flush=()=>{
        if(this.cur!==cur || cur.held || reply===shown)return;
        this.emit('delta',{text:reply.slice(shown.length)});shown=reply;
      };
      const calls=await this.generate(this.store,this.profile,{
        system:guide,text,context,frontmost:this.config.control?front:undefined,history,tools},
        part=>{
          signal.throwIfAborted();
          if(!reply)cur.log('first_delta');
          reply+=part;cur.flush();
        },signal);
      await ready();
      cur.log('model_end',undefined,calls?.length?'tools':'text');
      this.profile=this.store.read(models.profileId(this.profile),this.profile);
      if(!calls?.length){
        check(reply.trim(),'The model returned an empty response.');
        // Keep the exchange in this Live session, but don't reinsert a
        // preference into history in the same turn that removed it.
        if(!cur.forgot) {
          this.sessions.record(text,reply.trim(),{input:cur.transient,observations:cur.observations,remembered:cur.remembered});
        }
        this.emit('reply',{text:reply.trim()});
        cur.log('complete');
        return;
      }
      const group=[];
      for(const call of calls){
        check(tools.some(t=>t.name===call.name),'This tool isn’t enabled for this connection.');
        check(!seen.has(call.id),'A repeated tool call was stopped. Check the result.');
        seen.add(call.id);
      }
      for(const call of calls){
        await ready();
        const {name,args}=call;
        const visual=vision.some(t=>t.name===name);
        cur.stage='tool';cur.operation=name;
        cur.log('tool_start',name);
        this.emit('status',{text:visual?'Looking':name==='inspect'?'Inspecting':'Acting'});
        let result,frames;
        if(name==='memory'){
          try{
            if(args.action==='recall')result=this.sessions.earlier(args.before);
            else if(args.action==='receipt')result=this.sessions.receipt(args.turn,args.offset);
            else{
              check(['remember','forget'].includes(args.action)&&typeof args.note==='string','Invalid memory action.');
              result={answer:this.sessions.note(args.action,args.note)};
              if(args.action==='remember')cur.remembered.push(args.note);
              else cur.forgot=true;
              Object.assign(context,this.sessions.context());
            }
          }catch(error){
            if(!(error instanceof Problem))throw error;
            result={ok:false,error:error.message};
          }
          cur.transient=true;
        }else{
          const progress=t=>{if(this.cur===cur)this.emit('progress',{text:t});};
          if(name!=='open_app')cur.transient=true;
          let outcome;
          try{
            outcome=await this.desk.request({id:cur.id,op:name,args,app:front},signal,progress);
            signal.throwIfAborted();
          }catch(error){
            signal.throwIfAborted();
            // Observations cannot dispatch input. A failed read can inform a
            // different approach. Never replay an uncertain write.
            if(!(error instanceof Problem) || !(visual || name==='inspect' ||
               (name==='browser' && ['controls','tabs'].includes(args.action))))throw error;
            outcome={ok:false,input_sent:false,error:error.message};
          }
          const {id,image,frames:pictures,...receipt}=outcome;
          if(visual && receipt.ok!==false){
            frames=image?[image]:pictures;
            if(!frames?.length)Object.assign(receipt,{ok:false,input_sent:false,error:'No image was available.'});
          }
          if(receipt.front && receipt.app)front=receipt.app;
          if(receipt.ok!==false && (name==='open_app' || name==='open_url')){
            const fact=name==='open_app'?receipt.name:new URL(args.url).hostname;
            this.sessions.scratch.push('Last opened: '+fact);
          }
          if(name==='browser' && (receipt.target || args.target)){
            const target=receipt.target || args.target;
            const prior=this.sessions.scratch.find(x=>x?.target===target);
            const remaining=this.sessions.scratch.filter(x=>x?.target!==target);
            if(!receipt.released)remaining.push({target,browser:receipt.browser || prior?.browser,
              mode:receipt.mode || prior?.mode});
            this.sessions.scratch=remaining;
          }
          this.sessions.scratch=this.sessions.scratch.slice(-32);
          result=receipt;
          // Keep returned facts in this chat. Do not replay screenshots,
          // keyboard values or raw function arguments on later turns.
          cur.observations.push({tool:name,...(args.action?{action:args.action}:{}),result});
          await ready();
        }
        cur.log('tool_end',name,result.lookup?'lookup_miss':result.ok===false?'failed':
          result.route==='playwright'?'playwright':result.route==='accessibility'?'accessibility':'ok');
        group.push({...call,result,...(frames?.length?{frames}:{})});
        // Avoid executing the rest of a plan based on a failed observation.
        // Resolve every ID in the batch so the model can reason from it.
        if(result.ok===false){
          for(const skipped of calls.slice(group.length))
            group.push({...skipped,result:{ok:false,skipped:true,input_sent:false,reason:'An earlier tool failed.'}});
          break;
        }
      }
      history.push(group);
      this.emit('reply',{text:''});
    }
  }
}
function main(root){
  const [, ,mode,archive]=process.argv;
  let live,job,store;
  const input=readline.createInterface({input:process.stdin,crlfDelay:Infinity});
  function close(){
    job?.abort();
    if(live){live.cancel(false);live.desk.close();}
    input.close();
  }
  process.on('SIGTERM',()=>{close();process.exit(0);});
  input.once('close',close);
  try{
    store=new Store(root);
    if(mode==='live'){
      const c=store.read('preferences',{});
      const p=selected(store,c.current);
      check(models.info(p).connected,'Choose a provider in setup.');
      live=new Live(store,p,c,new Desktop(archive,c.control));
      send('ready',{name:p.model,plan:p.kind==='chatgpt'});
      live.summary();
      if(live.sessions.turns.length)send('restore',live.sessions.turns.at(-1));
    }
  }catch(e){send('failed',{text:issue(e)});return;}
  input.on('line',async line=>{
    let req;
    try{req=JSON.parse(line);}catch{return;}
    if(live){
      try{live.handle(req);}catch(e){send('error',{text:issue(e)});send('done');}
      return;
    }
    job?.abort();
    if(req.op==='cancel')return;
    const ctrl=job=new AbortController();
    try{
      const result=await setup(store,req,AbortSignal.any([ctrl.signal,AbortSignal.timeout(180000)]));
      if(job===ctrl)send(result.event,result);
    }catch(e){if(job===ctrl && !ctrl.signal.aborted)send('error',{text:issue(e)});}
  });
}
if(require.main===module)main();
module.exports={main,setup,Live,Desktop,settings};
