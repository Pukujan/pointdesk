// Offline. Loopback only, generated identities and inert controls.
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {setImmediate: tick} = require('node:timers/promises');
const {Store, Sessions} = require('../native/live/store.cjs');
const {Live,setup} = require('../native/live/worker.cjs');
const models = require('../native/live/models.cjs');
const oauth = require('../native/live/oauth.cjs');

function sandbox(t) {
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'pointdesk-session-'));
  t.after(()=>fs.rmSync(root,{force:true,recursive:true}));
  return new Store(path.join(root,'assistant'));
}
const profile=models.apiProfile({base:'https://example.org/v1/chat/completions',key:'sample',model:'example'});
test('voice picker persists an existing connection without granting access or dropping alternatives',async t=>{
  const store=sandbox(t),signal=AbortSignal.timeout(3000);
  const ids=[profile,{...profile,model:'second'},{...profile,model:'unlisted'}].map(p=>{
    const id=models.profileId(p);store.write(id,p);return id;
  });
  const original={ids:ids.slice(0,2),control:false,visual:false};
  store.write('preferences',original);
  for(const id of ['invalid',ids[2],'api-'+'0'.repeat(64)]){
    await assert.rejects(setup(store,{op:'activate',id},signal));
    assert.deepEqual(store.read('preferences'),original);
  }
  const saved=await setup(store,{op:'activate',id:ids[1],control:true,visual:true},signal);
  assert.equal(saved.event,'saved');
  const fresh=new Store(store.root);
  assert.deepEqual(fresh.read('preferences'),{...original,current:ids[1]});
  const result=await setup(fresh,{op:'list'},signal);
  assert.equal(result.current,ids[1]);
  assert.equal(result.accounts.length,2);
  assert.equal(result.accounts[1].model,'second');
  store.write('preferences',{...original,current:ids[1],visual:true});
  await setup(store,{op:'activate',id:ids[0]},signal);
  assert.equal(store.read('preferences').visual,false);
});
test('local sign-in callback accepts only the pending request, exposes no verifier', async () => {
  let open;
  const url=new Promise(resolve=>{open=resolve;});
  const signIn=oauth.callback({host:'urn:uuid:'+crypto.randomUUID(),open,signal:AbortSignal.timeout(5000)});
  const query=new URL(await url).searchParams;
  assert.equal(query.get('client_id'),'dynamic_agent_client');
  assert.equal(query.get('code_challenge_method'),'S256');
  assert.equal(query.has('code_verifier'),false);
  const redirect=query.get('redirect_uri');
  assert.equal(new URL(redirect).hostname,'127.0.0.1');
  const call=state=>fetch(redirect+'?code=sample&client_id=app&state='+state);
  assert.equal((await call('wrong')).status,400);
  assert.equal((await call(query.get('state')+'&state=duplicate')).status,400);
  assert.equal((await call(query.get('state'))).status,200);
  const data=await signIn;
  assert.equal(data.client,'app');
  assert.equal(query.get('nonce'),data.nonce);
  assert.equal(crypto.createHash('sha256').update(data.verifier).digest('base64url'),query.get('code_challenge'));
});

test('identity verification, account, consent and nonce use signed synthetic fixtures', () => {
  const {publicKey,privateKey}=crypto.generateKeyPairSync('rsa',{modulusLength:2048});
  const keys=[{...publicKey.export({format:'jwk'}),kid:'demo',use:'sig'}];
  const encode=o=>Buffer.from(JSON.stringify(o)).toString('base64url');
  const token=overrides=>{
    const body=encode({alg:'RS256',kid:'demo'})+'.'+encode({iss:'https://auth.openai.com',aud:'app',
        sub:'sample',nonce:'demo',exp:Date.now()/1000+60,...overrides});
    return body+'.'+crypto.sign('RSA-SHA256',Buffer.from(body),privateKey).toString('base64url');
  };
  assert.equal(oauth.claims(token(),keys,'app','demo').sub,'sample');
  for(const change of [{iss:'other'},{aud:'other'},{nonce:'other'},{exp:0}]){
    assert.throws(()=>oauth.claims(token(change),keys,'app','demo'));
  }
  assert.throws(()=>oauth.credentials({scope:'openid',access_token:'a',refresh_token:'r',expires_in:3600}));
});

test('credentials stay out of metadata, saved history stays inside one account', t=>{
  const store=sandbox(t);
  assert.equal(profile.base,'https://example.org/v1');
  assert.equal('key' in models.info(profile),false);
  for (const base of ['https://example.org/v1?key=private','http://example.org/','https://me@example.org/']) {
    assert.throws(()=>models.apiProfile({base,model:'abc'}));
  }
  const s=new Sessions(store,profile);
  s.note('remember','my project is Maple');
  s.record('Name?', 'Maple');
  const id=s.active.id;
  s.record('Private input', 'Skipped',{input:true});
  s.record('Screen', 'Skipped',{visual:true});
  s.record('Password', 'Skipped');
  assert.equal(s.active.turns.length,1);
  assert.equal(s.context().recent.length,4);
  assert.equal(new Sessions(store,profile).context().recent.length,1);
  s.scratch=['in progress'];
  s.select(null);
  assert.deepEqual(s.context(),{preferences:['my project is Maple'],recent:[],state:[]});
  const reopened=new Sessions(store,profile);
  assert.equal(reopened.select(id).answer,'Maple');
  const other=new Sessions(store,{...profile,key:'second'});
  assert.deepEqual(other.context().preferences,[]);
  assert.throws(()=>other.select(id));
  assert.equal(fs.statSync(store.file(s.key)).mode&0o777,0o600);
  reopened.note('forget','my project is Maple');
  reopened.delete(id);
  assert.equal(new Sessions(store,profile).summary().chats.length,0);
  assert.deepEqual(new Sessions(store,profile).context().preferences,[]);
});


test('both streaming formats need a completed turn',async()=>{
  let text='';
  const capture=part=>text+=part;
  const direct='data: {"type":"response.output_text.delta","delta":"Hi"}\r\n\r\n';
  await models.stream(new Response(direct+'data: {"type":"response.completed"}\r\n\r\n'),capture,true);
  assert.equal(text,'Hi');
  const compatible='data: {"choices":[{"delta":{"content":" again"}}]}\n\n';
  await models.stream(new Response(compatible+'data: [DONE]\n\n'),capture,false);
  assert.equal(text,'Hi again');
  await assert.rejects(models.stream(new Response(direct),()=>{},true),/early/);
  await assert.rejects(models.stream(new Response(compatible),()=>{},false),/early/);
  await assert.rejects(models.stream(new Response(direct+'data: {"type":"response.failed"}\n\n'),()=>{},true));
});

test('the provider chooses the actions and receives the result of every step',async t=>{
  const store=sandbox(t),requests=[],events=[];
  const desk={control(){},request:async r=>{
    requests.push(r);
    if(r.op==='open_app')return {ok:true,name:'Example',app:'org.example',front:true};
    return {accepted:r.args.steps.length};
  }};
  let n=0;
  const live=new Live(store,profile,{control:true},desk,(k,v)=>events.push([k,v]),
    async(_,p,input,emit)=>{
      const {text:request,context}=input;
      assert.equal(request,'Could you open it?');
      assert.equal(context.recent[0].answer,'Example');
      if(n++===0)return [{id:'a',name:'open_app',args:{app:'Example'}}];
      if(n===2){
        assert.equal(input.history[0][0].result.app,'org.example');
        return [{id:'b',name:'keyboard',args:{steps:[{key:'Command+Shift+T'}]}}];
      }
      assert.equal(input.history[1][0].result.accepted,1);
      emit('Done.');
    });
  live.sessions.record('Which app?', 'Example');
  await live.handle({op:'turn',text:'Could you open it?',app:'org.another'});
  assert.deepEqual(requests.map(r=>r.op),['open_app','keyboard']);
  assert.equal(requests[1].app,'org.example');
  assert(!requests.some(r=>'text' in r));
  assert(events.some(([k,v])=>k==='reply' && v.text==='Done.'));
  assert.equal(events.some(([k])=>k==='proposal'),false);
});

test('an interruption discards a late completion and rejects stale approval',async t=>{
  let release;
  const desk={control(){},request:async()=>({ask:true})};
  const received=[];
  const live=new Live(sandbox(t),profile,{control:true},desk,(event,data)=>received.push([event,data]),
    async(_,p,prompt,emit)=>{await new Promise(r=>{release=r;});emit('!Open Calculator');});
  live.handle({op:'turn',text:'Can you do the sum?'});
  await tick();
  live.handle({op:'hold'});
  live.handle({op:'cancel'});
  release();
  await tick();
  assert.equal(received.some(([e])=>e==='stopped'),true);
  assert.equal(received.some(([e])=>['reply','delta','proposal'].includes(e)),false);
  assert.equal(live.sessions.active,undefined);
  assert.throws(()=>live.handle({op:'approve',id:'old'}));
});


test('offline ChatGPT account lifecycle through setup, model choice, refresh, answer and sign-out',async t=>{
  const store=sandbox(t);
  const {publicKey,privateKey}=crypto.generateKeyPairSync('rsa',{modulusLength:2048});
  const keys=[{...publicKey.export({format:'jwk'}),kid:'fixture'}];
  const realFetch=globalThis.fetch;
  const ctrl=new AbortController();
  const signal=AbortSignal.any([ctrl.signal,AbortSignal.timeout(6000)]);
  const client='synthetic-client';
  const consent='openid chatgpt.tokens.use.direct';
  let query,callbacks,refreshes=0,answers=0;
  const issue=()=>{
    const encode=o=>Buffer.from(JSON.stringify(o)).toString('base64url');
    const body=encode({alg:'RS256',kid:'fixture'})+'.'+encode({iss:'https://auth.openai.com',aud:client,
      sub:'sample',nonce:query.get('nonce'),exp:Date.now()/1000+600});
    return body+'.'+crypto.sign('RSA-SHA256',Buffer.from(body),privateKey).toString('base64url');
  };
  // Only the ephemeral loopback listener receives a network request.
  t.mock.method(globalThis,'fetch',async(url,options={})=>{
    const dest=new URL(url);
    if(dest.hostname==='127.0.0.1')return realFetch(url,options);
    assert.equal(options.redirect,'error');
    if(dest.hostname==='auth.openai.com'){
      if(dest.pathname.endsWith('/jwks.json'))return Response.json({keys});
      if(dest.pathname.endsWith('/token')){
        if(options.body.get('grant_type')==='refresh_token'){
          ++refreshes;
          assert.equal(options.body.get('refresh_token'),'fixture-refresh');
          return Response.json({access_token:'updated',refresh_token:'second-refresh',expires_in:7200});
        }
        assert.equal(options.body.get('code'),'demo');
        assert.equal(options.body.get('redirect_uri'),query.get('redirect_uri'));
        return Response.json({scope:consent,id_token:issue(),access_token:'first',refresh_token:'fixture-refresh',expires_in:15});
      }
      if(dest.pathname.endsWith('/openid-configuration'))return Response.json({
        issuer:dest.origin,revocation_endpoint:dest.origin+'/revoke'});
      if(dest.pathname==='/revoke'){
        assert.equal(options.body.get('token'),'second-refresh');
        return new Response(null,{status:204});
      }
    }else if(dest.hostname==='api.openai.com'){
      assert.equal(options.headers.authorization,'Bearer updated');
      if(dest.pathname==='/v1/models')return Response.json({models:[{visibility:'list',slug:'gpt-6-luna'},
        {visibility:'hidden',slug:'hidden'}]});
      if(dest.pathname==='/v1/responses'){
        const body=JSON.parse(options.body);
        assert.equal(body.store,false);
        assert.equal(body.model,'gpt-6-luna');
        answers++;
        return new Response('data: {"type":"response.output_text.delta","delta":"fixture reply"}\n\n'+
                            'data: {"type":"response.completed"}\n\n');
      }
    }
    assert.fail('unexpected simulated route');
  });
  function open(event,{url}){
    assert.equal(event,'open');
    query=new URL(url).searchParams;
    const callback=new URL(query.get('redirect_uri'));
    assert.equal(callback.hostname,'127.0.0.1');
    callback.search=new URLSearchParams({state:query.get('state'),code:'demo',client_id:client});
    callbacks=fetch(callback,{signal});
  }
  const list=await setup(store,{op:'signin'},signal,open);
  assert.equal((await callbacks).status,200);
  assert.deepEqual(list.models,['gpt-6-luna']);
  const {id,model}=list.account;
  assert.equal(list.account.connected,true);
  assert.ok(!JSON.stringify(list).includes('fixture-refresh'));
  await setup(store,{op:'choose',id,model},signal);
  await setup(store,{op:'save',id},signal);
  let text='';
  await models.generate(store,store.read(id),{system:'test',text:'example'},s=>text+=s,signal);
  assert.equal(text,'fixture reply');
  assert.deepEqual([refreshes,answers],[1,1]);
  const signedOut=await setup(store,{op:'disconnect',id},signal);
  assert.equal(signedOut.current,undefined);
  assert.equal(signedOut.accounts[0].connected,false);
  assert.equal(store.read(id).refresh,undefined);
});


test('saved access choices survive model changes and are isolated', async t=>{
  const store=sandbox(t),signal=AbortSignal.timeout(2000);
  const ids=[profile,{...profile,model:'other'}].map(p=>{
    const id=models.profileId(p);store.write(id,p);return id;
  });
  store.write('preferences',{ids});
  await setup(store,{op:'save',id:ids[0],control:true,visual:true},signal);
  await setup(store,{op:'save',id:ids[1],control:false,visual:false},signal);
  for (const id of ids) {
    await setup(store,{op:'activate',id},signal);
    const x=store.read('preferences');
    assert.equal(x.control,id===ids[0]);assert.equal(x.visual,id===ids[0]);
    const state=await setup(store,{op:'list'},signal);
    assert.deepEqual(state.accounts.map(a=>a.access),[{control:true,visual:true},{control:false,visual:false}]);
  }
});

test('only the model chooses whether to call screen, mark or motion',async t=>{
  for(const name of ['screen','mark','motion']){
    const ops=[],out=[];
    const desk={control(){},async request(r){
      ops.push(r.op);
      return name==='screen'?{image:'A'}:{frames:['A','B'],times:[0,1]};
    }};
    const live=new Live(sandbox(t),profile,{control:false,visual:true},desk,(k,o)=>out.push([k,o]),
      async(_s,_p,payload,chunk)=>{
        assert(!payload.tools.some(t=>t.name==='keyboard'));
        if(!payload.history.length)return [{id:'1',name,args:{}}];
        assert.deepEqual(payload.history[0][0].frames,name==='screen'?['A']:['A','B']);
        chunk('Red then green');
      });
    await live.handle({op:'turn',text:'What was that?'});
    assert.deepEqual(ops,[name]);
    assert(out.some(([k,x])=>k==='reply'&&x.text==='Red then green'));
    assert.equal(live.sessions.context().recent.at(-1).answer,'Red then green');
    assert.deepEqual(new Sessions(live.store,profile).context().recent,[]);
  }
});

test('a response containing command-like prose remains plain text',async t=>{
  for(const text of ['Can you do that?', 'Open Calculator', 'Stop.', 'Remember that the project is Maple.']){
    const events=[];
    const live=new Live(sandbox(t),profile,{control:true},{request(){assert.fail()},control(){}},
      (k,v)=>events.push([k,v]),async(_s,_p,payload,chunk)=>{
        assert.equal(payload.text,text);
        chunk('!Open ChatGPT');
      });
    await live.handle({op:'turn',text});
    assert(events.some(([k,v])=>k==='reply'&&v.text==='!Open ChatGPT'));
    assert.equal(live.sessions.data.notes.length,0);
  }
});

test('interruption holds a completed call until a new utterance cancels it',async t=>{
  let release,inputs=0,context;
  const live=new Live(sandbox(t),profile,{control:true},{control(){},request(){inputs++;}},()=>{},
    async(_,p,input,emit)=>{
      if(input.text==='Second'){context=input.context;emit('I heard you');return;}
      await new Promise(r=>{release=r});
      return [{id:'old',name:'open_app',args:{app:'Lab'}}];
    });
  const pending=live.handle({op:'turn',text:'Open Lab'});
  await tick();
  live.handle({op:'hold'}); release();await tick();
  await live.handle({op:'turn',text:'Second'});
  await pending;
  assert.equal(inputs,0);
  assert.equal(context.recent.at(-1).status,'interrupted');
  assert.equal(context.recent.at(-1).user,'Open Lab');
  live.handle({op:'new'});
  assert.deepEqual(live.sessions.context().state,[]);
});

test('consume complete tool calls from Responses, streaming chat and plain JSON chat',async()=>{
  const packet=x=>'data: '+JSON.stringify(x)+'\n\n';
  const tools=[{name:'open_app'}],expected=[{name:'open_app',id:'42',args:{app:'Lab'}}];
  const chat=(tool_calls,finish_reason)=>packet({choices:[{delta:{tool_calls},finish_reason}]});
  const part=chat([{index:0,id:'42',function:{name:'open_app',arguments:'{"app":'}}]);
  const end=chat([{index:0,function:{arguments:'"Lab"}'}}],'tool_calls');
  const read=(x,direct=false)=>models.stream(new Response(x),()=>{},direct,tools);
  assert.deepEqual(await read(part+end),expected);
  const call={type:'function_call',name:'open_app',call_id:'42',arguments:'{"app":"Lab"}'};
  const complete=output=>packet({type:'response.completed',response:{output}});
  assert.deepEqual(await read(complete([call]),true),expected);
  const reply=Response.json({choices:[{message:{tool_calls:[{id:'42',function:call}]},finish_reason:'tool_calls'}]});
  assert.deepEqual(await models.stream(reply,()=>{},false,tools),expected);
  for(const x of [part,part+'data: [DONE]\n\n',part+chat([],'length')])await assert.rejects(read(x));
  await assert.rejects(read(complete([call,call]),true));
  await assert.rejects(read(complete([{...call,status:'incomplete'}]),true));
  await assert.rejects(read(complete([{...call,name:'foreign_tool'}]),true));
});

test('a duplicate ID cannot send the first input of a malformed batch',async t=>{
  let inputs=0;
  const call={id:'dup',name:'controls',args:{}};
  const live=new Live(sandbox(t),profile,{control:true},{control(){},request(){inputs++;}},()=>{},async()=>[call,call]);
  await live.handle({op:'turn',text:'Test'});
  assert.equal(inputs,0);
});

test('timing traces include route and stages without transcript or control contents',async t=>{
  const store=sandbox(t),folder=path.join(store.root,'..','timings');
  fs.mkdirSync(folder,{mode:0o700});fs.writeFileSync(path.join(folder,'enabled'),'');
  const live=new Live(store,profile,{control:true},{control(){},request:async()=>({route:'playwright'})},()=>{},
    async(_,p,input,emit)=>{
      if(input.history.length)emit('Sensitive answer');
      else return [{name:'browser',id:'42',args:{text:'Sensitive form'}}];
    });
  await live.handle({op:'turn',text:'Sensitive request',source:'voice'});
  const text=fs.readFileSync(path.join(folder,'voice.jsonl'),'utf8');
  assert(!text.includes('Sensitive'));
  const rows=text.trim().split('\n').map(JSON.parse);
  assert(rows.every(r=>r.source==='voice' && r.eval_id==='pointdesk' && r.trace_id===rows[0].trace_id));
  assert.deepEqual(rows.map(r=>r.stage),['start','model_start','model_end','tool_start','tool_end','model_start','first_delta','model_end','complete']);
  assert.equal(rows[4].code,'playwright');
});

test('every enabled Live tool preserves the exchange across turns, without replaying a frame', async t=>{
  const ops={
   open_app:[{app:'Example'},{ok:true,name:'Example',app:'org.example',front:true}],
   open_url:[{url:'https://example.org/sample'},{ok:true,front:true,app:'browser'}],
   inspect:[{action:'windows',app:'Example'},{windows:[{id:'abc',title:'Cobalt-82'}]}],
   window:[{action:'minimize',app:'Example'},{ok:true}],
   controls:[{app:'Example',steps:[{action:'press',label:'Plus'}]},{accepted:1}],
   keyboard:[{steps:[{key:'Right'}]},{accepted:1}],
   pointer:[{action:'click'},{input_sent:true}],
   browser:[{action:'controls',browser:'current'},{target:'synthetic',browser:'brave',mode:'background',controls:[{role:'button',label:'Cobalt-82'}]}],
   target_view:[{target:'synthetic'},{frames:['PLACEHOLDER'],times:[0]}],
   screen:[{},{image:'PLACEHOLDER'}],
   motion:[{seconds:3},{frames:['PLACEHOLDER'],times:[0]}],
   mark:[{},{frames:['PLACEHOLDER'],times:[0]}],
   memory:[{action:'remember',note:'Prefer teal'},{}],
  };
  for (const [name,[args,response]] of Object.entries(ops)){
    const store=sandbox(t);
    let follow,seen=0;
    const route={control(){},async request(){seen++;return response}};
    const live=new Live(store,profile,{control:true,visual:true},route,()=>{},async(_,p,m,emit)=>{
      if(m.text==='Follow up'){follow=m;emit('Followed.');return}
      if(!m.history.length)return [{name,id:'sample',args}];
      emit('Cobalt-82');
    });
    await live.handle({op:'turn',text:'What type of map is it?'});
    await live.handle({op:'turn',text:'Follow up'});
    const prior=follow.context.recent.at(-1);
    assert.equal(prior.user,'What type of map is it?',name);
    assert.equal(prior.answer,'Cobalt-82',name);
    assert(!JSON.stringify(follow).includes('PLACEHOLDER'),name);
    assert.equal(seen,name==='memory'?0:1,name);
    if(name==='memory'){
      assert.deepEqual(follow.context.preferences,['Prefer teal']);
      live.handle({op:'forget',note:'Prefer teal'});
      assert(!JSON.stringify(live.sessions.context()).includes('Cobalt-82'));
    } else assert.equal(prior.observations[0].tool,name);
  }
});

test('earlier receipts and ordinary words remain recoverable without persisting tool data',t=>{
  const store=sandbox(t),s=new Sessions(store,profile);
  s.record('Write a report','I can type this');
  const observations=[{tool:'inspect',result:{data:'y'.repeat(25000)+'end-333'}}];
  s.record('Look at that','A list',{observations,input:true});
  const id=s.data.current;
  assert.equal(s.context().recent.at(-1).receiptTurn,2);
  let offset=0,value='';
  do{
    const r=s.receipt(2,offset);
    value+=r.part;
    offset=r.next;
  }while(offset);
  assert.deepEqual(JSON.parse(value),observations);
  s.select(null);
  assert.throws(()=>s.receipt(2));
  assert.equal(s.select(id).answer,'A list');
  const saved=new Sessions(store,profile);
  assert.equal(saved.select(id).answer,'I can type this');
  assert(!JSON.stringify(saved.data).includes('end-333'));
  s.delete(id);
  assert.throws(()=>s.select(id));
});

test('a failed observation can be explained but a failed write cannot be replayed',async t=>{
  const {Problem}=require('../native/live/store.cjs');
  for(const name of ['screen','inspect','keyboard']){
    const ops=[],events=[];
    let rounds=0;
    const live=new Live(sandbox(t),profile,{control:true,visual:true},
      {control(){},async request(r){ops.push(r.op);throw new Problem('Fixture unavailable');}},
      (op,x)=>events.push([op,x]),async(_,p,packet,emit)=>{
        rounds++;
        if(!packet.history.length)return [{name,args:{},id:'a'},{name:'controls',args:{},id:'b'}];
        assert.equal(packet.history[0][0].result.error,'Fixture unavailable');
        assert.equal(packet.history[0][1].result.skipped,true);
        emit('The read failed.');
      });
    await live.handle({op:'turn',text:'Check the app.'});
    assert.deepEqual(ops,[name]);
    assert.equal(rounds,name==='keyboard'?1:2);
    assert.equal(live.sessions.turns.at(-1).status,name==='keyboard'?'failed':undefined);
    if(name!=='keyboard')assert(events.some(([ev,v])=>ev==='reply' && v.text==='The read failed.'));
  }
});

test('a tool returning after a session change cannot write stale receipts',async t=>{
  let resolve;
  const live=new Live(sandbox(t),profile,{control:true},
    {control(){},request(){return new Promise(r=>{resolve=r})}},()=>{},
    async()=>[{name:'open_app',args:{app:'Demo'},id:'a'}]);
  const first=live.handle({op:'turn',text:'Show demo'});
  await tick();
  live.handle({op:'new'});
  resolve({front:true,name:'Wrong chat'});
  await first;
  assert.deepEqual(live.sessions.context(),{preferences:[],recent:[],state:[]});
});
