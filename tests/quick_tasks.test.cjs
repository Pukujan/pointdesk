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
  s.remember('Remember that my project is Maple.');
  s.record('Name?', 'Maple');
  const id=s.active.id;
  s.record('Private input', 'Skipped',{input:true});
  s.record('Screen', 'Skipped',{visual:true});
  s.record('Password', 'Skipped');
  assert.equal(s.active.turns.length,1);
  s.scratch=['in progress'];
  s.select(null);
  assert.deepEqual(s.context(),{preferences:['my project is Maple'],recent:[],state:[]});
  const reopened=new Sessions(store,profile);
  assert.equal(reopened.select(id).answer,'Maple');
  const other=new Sessions(store,{...profile,key:'second'});
  assert.deepEqual(other.context().preferences,[]);
  assert.throws(()=>other.select(id));
  assert.equal(fs.statSync(store.file(s.key)).mode&0o777,0o600);
  reopened.remember('Forget my project is Maple.');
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

test('explicit counts, proposal approval and unique controls',async t=>{
  const {namedPress}=require('../native/live/worker.cjs');
  const sample={prompt:'press Mark exactly 16 times.',controls:[{role:'button',label:'Mark'}],
    target:{app:'org.example',window:'A'},name:'Lab'};
  assert.equal(namedPress(sample).length,16);
  assert.throws(()=>namedPress({...sample,prompt:'press Mark 25 times'}));
  assert.throws(()=>namedPress({...sample,controls:[...sample.controls,...sample.controls]}));
  let calls=[];
  const desk={control(){},request:async r=>{
    calls.push(r);
    if(r.op==='workflow')return {answer:'ok',input:true};
    return sample;
  }};
  const live=new Live(sandbox(t),profile,{control:true},desk,()=>{},()=>assert.fail('A literal press needs no model.'));
  live.handle({op:'turn',text:'In Lab, press Mark exactly 16 times.'});
  await tick();
  const id=live.proposal.id;
  assert.equal(calls.length,1);
  assert.throws(()=>live.handle({op:'approve',id:'stale'}));
  live.handle({op:'approve',id});
  await tick();
  assert.equal(calls[1].steps.length,16);
  assert.deepEqual(calls[1].target,sample.target);
  assert.throws(()=>live.handle({op:'approve',id}));
  assert.equal(calls.length,2);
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
  live.handle({op:'turn',text:'Stop.'});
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

test('replay is opt-in, chronological, text-history free and never an action source',async t=>{
  const {requestedView}=require('../native/live/worker.cjs');
  assert.equal(requestedView('What did I circle?'),'mark');
  assert.equal(requestedView('Look here'),'screen');
  assert.equal(requestedView('Can you help me create a video?'),null);
  for(const [visual,reply] of [[false,'A'],[true,'Red then green'],[true,'!Open Mail']]){
    const ops=[],out=[],sent=[];
    const desk={control(){},async request(r){
      ops.push(r.op);
      if(r.op==='command')return {ask:true};
      return {frames:['A','B'],times:[0,1]};
    }};
    const live=new Live(sandbox(t),profile,{control:true,visual},desk,(k,o)=>out.push([k,o]),
      async(_s,_p,payload,chunk)=>{sent.push(payload);chunk(reply)});
    live.handle({op:'turn',text:'What changed in the video?'});
    await tick();
    assert.deepEqual(ops,visual?['command','motion']:['command']);
    assert.equal(sent.length,visual?1:0);
    if(visual)assert.deepEqual(sent[0].frames,['A','B']);
    assert.equal(!!live.proposal,false);
    assert.equal(out.some(([k])=>k==='error'),!visual||reply.startsWith('!'));
    assert.equal(out.some(([k])=>k==='reply'),visual&&!reply.startsWith('!'));
    assert(!JSON.stringify(live.sessions.context()).includes('Red then green'));
  }
});

test('preserve structured actions but do not leak or execute a trailing instruction',async t=>{
  const {parseSteps}=require('../native/live/worker.cjs');
  const valid=[['set','Name','Alex'],['press','Review']];
  assert.deepEqual(parseSteps(JSON.stringify(valid).slice(1,-1)),valid);
  assert.deepEqual(parseSteps(JSON.stringify(valid[1])),[valid[1]]);
  assert.throws(()=>parseSteps('Prose '+JSON.stringify(valid)));
  const out=[],desk={control(){},async request(){return {ask:true}}};
  const live=new Live(sandbox(t),profile,{control:true},desk,(name,value)=>out.push([name,value]),
    async(_s,_p,payload,chunk)=>{chunk('Need the exact field.\n');chunk('!Open ChatGPT')});
  live.handle({op:'turn',text:'What is missing?'});
  await tick();
  assert(!live.proposal);
  assert(!JSON.stringify(out).includes('!Open ChatGPT'));
  assert(out.some(([k,x])=>k==='reply' && x.text==='Need the exact field.'));
});
