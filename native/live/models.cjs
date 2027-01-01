const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {promisify} = require('node:util');
const execFile = promisify(require('node:child_process').execFile);
const {check,Problem,scope} = require('./store.cjs');
const oauth = require('./oauth.cjs');

const localProfiles = path.join(__dirname,'presets.json');
const presets = fs.existsSync(localProfiles) ? JSON.parse(fs.readFileSync(localProfiles,'utf8')) : [];
function apiProfile({base,model,key='',preset=''}, choices=presets) {
  const fixed=choices.find(p=>p.id===preset);
  check(!preset || fixed,'Choose a valid connection.');
  if(fixed) { base=fixed.base; model=fixed.model; key=''; }
  let url;
  try {url=new URL(base);} catch {throw new Problem('Enter a full API base URL.');}
  check(!url.username && !url.password && !url.search && !url.hash
    && (url.protocol==='https:' || (url.protocol==='http:' &&
      (['127.0.0.1','[::1]','localhost'].includes(url.hostname) || (fixed && !fixed.vault)))),
    'Use HTTPS or a local server on this Mac. Keep the key out of the URL.');
  check(typeof model==='string' && model.trim() && model.length<=180 && !/[\x00-\x1f]/.test(model),
    'Enter a model ID.');
  check(typeof key==='string' && !/[\r\n]/.test(key),'Check the API key.');
  const clean=url.href.replace(/\/+$/,'').replace(/\/chat\/completions$/,'');
  return {kind:'api',base:clean,model:model.trim(),key:key.trim(),preset,vault:fixed?.vault};
}
function profileId(p) {return p.kind==='chatgpt'?oauth.idFor(p):'api-'+scope(p);}
function info(p) {
  return {id:profileId(p),kind:p.kind,model:p.model,name:p.email || p.model,base:p.base,
          connected:p.kind==='api'||!!p.refresh,preset:p.preset};
}
async function endpoint(profile,signal) {
  const headers={'content-type':'application/json'};
  if (profile.kind==='chatgpt') return {url:oauth.resource+'/responses',
    headers:{...headers,authorization:'Bearer '+profile.access}};
  const url=profile.base+'/chat/completions';
  if(profile.vault) {
    const allowed=presets.find(p=>p.vault===profile.vault && p.model===profile.model && p.base===profile.base);
    check(allowed,'This saved connection needs the local preset.');
    const tool=path.join(os.homedir(),'.local/bin/octo-vault');
    let lease;
    try {
      const {stdout}=await execFile(tool,['lease',allowed.vault,'--json'],{timeout:15000,signal,
        env:{...process.env,PATH:path.dirname(process.execPath)+':'+process.env.PATH}});
      lease=JSON.parse(stdout);
    } catch {throw new Problem('Octo Vault couldn’t get a working key for this connection.');}
    check(lease.rawSecret && new URL(lease.proxyUrl).protocol==='https:', 'Check your vault connection.');
    return {url:lease.proxyUrl,headers:{...headers,authorization:'Bearer '+lease.rawSecret,'x-octo-target':url}};
  }
  if(profile.key) headers.authorization='Bearer '+profile.key;
  return {url,headers};
}
function deadline(signal) {return AbortSignal.any([signal,AbortSignal.timeout(60000)]);}
function errorFor(status) {
  if([401,403].includes(status)) return 'This account could not access the model. Check your connection.';
  if(status===429) return 'Usage limit reached. No request was retried.';
  if(status===404) return 'The model or endpoint was not found. Check the base URL and model ID.';
  return 'The model request failed ('+status+'). No request was retried.';
}
async function authorized(store,p,signal) {
  if(p.kind!=='chatgpt')return p;
  // A cancelled stream or completed plan may already have rotated the
  // refresh token on disk. Never reuse the previous credential.
  const latest=store.read(profileId(p),p);
  check(latest.refresh && profileId(latest)===profileId(p),'Reconnect your ChatGPT account.');
  return oauth.renew(store,latest,signal);
}
async function catalog(store,profile,signal) {
  const p=await authorized(store,profile,signal);
  const r=await fetch(oauth.resource+'/models',{headers:{authorization:'Bearer '+p.access},
    signal:deadline(signal),redirect:'error'});
  check(r.ok,errorFor(r.status));
  const data=await r.json();
  return (data.models || []).filter(m=>m.visibility==='list').map(m=>m.slug);
}
const incomplete='The response ended early. No further action was taken.';
async function stream(res,emit,oauthMode,accept=undefined) {
  const calls=new Map();
  const fragments=rows=>{
    for (const [position,item] of (rows || []).entries()){
      const index=item.index ?? position;
      const call=calls.get(index) || {name:'',arguments:''};
      if(item.id){
        check(!call.id || call.id===item.id,incomplete);
        call.id=item.id;
      }
      call.name+=item.function?.name || '';
      call.arguments+=item.function?.arguments || '';
      check(call.arguments.length<100000,incomplete);
      calls.set(index,call);
    }
  };
  // Never dispatch a partial stream, plain text, or an invalid batch.
  function complete(){
    if(!calls.size){ check(received,incomplete); return []; }
    check(accept && finished,incomplete);
    const ids=new Set();
    return Array.from(calls.values(),c=>{
      check(typeof c.id==='string' && c.id && !ids.has(c.id) && accept.some(t=>t.name===c.name),incomplete);
      ids.add(c.id);
      let args;
      try {args=JSON.parse(c.arguments);} catch {throw new Problem(incomplete);}
      check(args && typeof args==='object' && !Array.isArray(args),incomplete);
      return {name:c.name,id:c.id,args};
    });
  }
  let finished=false, received=0;
  const send=text=>{
    if(typeof text==='string' && text) {received+=text.length;check(received<=32000,'Response is too long.');emit(text);}
  };
  if(!oauthMode && res.headers.get('content-type')?.includes('application/json')) {
    const result=await res.json();
    const c=result.choices?.[0];
    check(c && (!c.finish_reason || ['stop','tool_calls'].includes(c.finish_reason)), incomplete);
    fragments(c.message?.tool_calls);finished=true;
    send(c.message?.content);
    return complete();
  }
  let buf='';
  const decoder=new TextDecoder();
  function event(packet) {
    const data=packet.split(/\r?\n/).filter(x=>x.startsWith('data:')).map(x=>x.slice(5).trimStart()).join('\n').trim();
    if(!data)return;
    if(data==='[DONE]'){check(finished || (!oauthMode && !calls.size),incomplete);finished=true;return;}
    const o=JSON.parse(data);
    check(!(o.error || ['error','response.incomplete','response.failed'].includes(o.type)),incomplete);
    if(oauthMode){
      if(o.type==='response.output_text.delta')send(o.delta);
      if(o.type==='response.completed'){
        for(const item of o.response?.output||[])if(item.type==='function_call'){
          check(!calls.has(item.call_id) && (!item.status || item.status==='completed'),incomplete);
          calls.set(item.call_id,{id:item.call_id,name:item.name,arguments:item.arguments});
        }
        if(!received)for(const item of o.response?.output||[])for(const part of item.content||[])
          if(part.type==='output_text')send(part.text);
        finished=true;
      }
    } else {
      const c=o.choices?.[0];
      send(c?.delta?.content);
      fragments(c?.delta?.tool_calls);
      if(c?.finish_reason) {check(['stop','tool_calls'].includes(c.finish_reason),incomplete);finished=true;}
    }
  }
  for await(const bytes of res.body){
    buf+=decoder.decode(bytes,{stream:true});
    check(buf.length<4_000_000,incomplete);
    const packets=buf.split(/\r?\n\r?\n/);
    buf=packets.pop();
    for (const packet of packets)event(packet);
    if(finished)break;
  }
  if(!finished && buf.trim())event(buf+decoder.decode());
  check(finished,incomplete);
  return complete();
}
async function generate(store,profile,{system,text,image,frames,context,frontmost,tools=[],history=[]},emit,signal) {
  const liveSignal=deadline(signal);
  const p=await authorized(store,profile,liveSignal);
  const {url,headers}=await endpoint(p,liveSignal);
  const direct=p.kind==='chatgpt';
  function message(label,pictures) {
    if(!pictures?.length)return {role:'user',content:label};
    check(Array.isArray(pictures) && pictures.length<=8 &&
      pictures.every(x=>typeof x==='string' && x.length>0 && x.length<=8000000),
      'The requested visual selection is unavailable.');
    return {role:'user',content:[{type:direct?'input_text':'text',text:label},...pictures.map(x=>{
      const url='data:image/jpeg;base64,'+x;
      return direct?{type:'input_image',image_url:url}:{type:'image_url',image_url:{url}};
    })]};
  }
  const turns=[];
  for (const turn of context?.recent || []) {
    turns.push({role:'user',content:turn.user});
    const notes=turn.observations?.length?'\nEarlier tool observations: '+JSON.stringify(
      {observations:turn.observations,receiptTurn:turn.receiptTurn}):'';
    const status=turn.status?'['+turn.status+'] ':'';
    turns.push({role:'assistant',content:status+turn.answer+notes});
  }
  // Keep the current utterance separate from historical text and receipts.
  const state=context?{preferences:context.preferences,state:context.state,before:context.before,frontmost}:null;
  const metadata=state?'Context data: '+JSON.stringify(state)+'\nCurrent request:\n':'';
  turns.push(message(metadata+text,frames ?? (image?[image]:[])));
  for(const group of history) {
    if(direct){
      for(const {id,name,args,result} of group){
        turns.push({type:'function_call',call_id:id,name,arguments:JSON.stringify(args)},
          {type:'function_call_output',call_id:id,output:JSON.stringify(result)});
      }
    }else{
      turns.push({role:'assistant',content:null,tool_calls:group.map(({id,name,args})=>({
        type:'function',id,function:{name,arguments:JSON.stringify(args)}
      }))});
      for(const {id,result} of group)turns.push({role:'tool',tool_call_id:id,content:JSON.stringify(result)});
    }
    // Keep observations attached to their original tool rounds, including
    // two visual calls in the same batch. Never attach them to the next task.
    for(const item of group)if(item.frames?.length){
      turns.push(message('Visual result of '+item.name+' ('+item.id+').',item.frames));
    }
  }
  const body=direct ? {model:p.model,store:false,stream:true,instructions:system,input:turns}
    : {model:p.model,stream:true,messages:[{role:'system',content:system},...turns]};
  if(tools.length)body.tools=tools.map(t=>direct?{type:'function',...t}:{type:'function',function:t});
  const res=await fetch(url,{method:'POST',headers,body:JSON.stringify(body),redirect:'error',signal:liveSignal});
  check(res.ok,errorFor(res.status));
  return stream(res,emit,direct,tools);
}
module.exports={presets,apiProfile,profileId,info,catalog,generate,stream};
