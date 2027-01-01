// Sign in with ChatGPT for local open-source clients. No access to Codex's login.
const crypto = require('node:crypto');
const http = require('node:http');
const {check, Problem, digest} = require('./store.cjs');
const issuer = 'https://auth.openai.com';
const resource = 'https://api.openai.com/v1';
const tokenURL = issuer+'/api/accounts/oauth/token';
const random = () => crypto.randomBytes(32).toString('base64url');
const authFailed = 'Couldn’t verify the ChatGPT sign-in. Start it again.';
const timeout = signal => AbortSignal.any([signal, AbortSignal.timeout(20000)]);
async function json(url, signal, body) {
  const response = await fetch(url, {signal:timeout(signal), redirect:'error', cache:'no-store',
    ...(body ? {method:'POST',body:new URLSearchParams(body)} : {})});
  check(response.ok, 'ChatGPT couldn’t complete that request. Please reconnect.');
  return response.json();
}
function claims(jwt, keys, audience, nonce) {
  const parts = jwt.split('.');
  check(parts.length === 3,authFailed);
  const decode = x => JSON.parse(Buffer.from(x,'base64url').toString('utf8'));
  const header = decode(parts[0]);
  const key = keys.find(k=>k.kid===header.kid && k.kty==='RSA' && (!k.use || k.use==='sig'));
  check(key && header.kid && header.alg==='RS256' && !header.crit,authFailed);
  const publicKey = crypto.createPublicKey({key,format:'jwk'});
  check(crypto.verify('RSA-SHA256',Buffer.from(parts[0]+'.'+parts[1]), publicKey,
                      Buffer.from(parts[2],'base64url')),authFailed);
  const c = decode(parts[1]);
  const aud = Array.isArray(c.aud) ? c.aud : [c.aud];
  const now = Date.now()/1000;
  check(c.iss===issuer && aud.includes(audience) && (c.azp ? c.azp===audience : aud.length===1)
    && Number.isFinite(c.exp) && c.exp>now && (!c.nbf || c.nbf<=now)
    && typeof c.sub==='string' && c.sub && (!nonce || nonce===c.nonce), authFailed);
  return c;
}
function authURL({host,returning,state,nonce,verifier,redirect}) {
  const query = new URLSearchParams({
    client_id:returning?.client || 'dynamic_agent_client',
    ext_agent_host_id:host, redirect_uri:redirect, response_type:'code',
    scope:'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct',
    resource, state, nonce, code_challenge_method:'S256',
    code_challenge:crypto.createHash('sha256').update(verifier).digest('base64url')
  });
  if (!returning) query.set('agent_name_hint','PointDesk');
  else if (returning.identity) query.set('id_token_hint', returning.identity);
  return issuer+'/api/accounts/authorize?'+query;
}
function callback({host,returning,signal,open}) {
  return new Promise((resolve,reject)=>{
    const nonce=random(), verifier=random(), state=random();
    const server=http.createServer({maxHeaderSize:16384,requestTimeout:8000});
    server.on('error',()=>finish(new Problem('Couldn’t start sign-in on this Mac.')));
    function finish(err,result) {
      signal.removeEventListener('abort', abort);
      server.close();
      server.closeIdleConnections?.();
      if(err) reject(err); else resolve(result);
    }
    function abort(){ finish(new Problem('Sign-in cancelled.')); }
    if (signal.aborted) return abort();
    signal.addEventListener('abort',abort,{once:true});
    server.listen(0,'127.0.0.1',()=>{
      const addr='127.0.0.1:'+server.address().port;
      const redirect='http://'+addr+'/auth/callback';
      let used=false;
      server.on('request',(req,res)=>{
        const send = (status,text)=>{
          res.writeHead(status,{'Content-Type':'text/plain; charset=utf-8','Cache-Control':'no-store',
            'Content-Security-Policy':"default-src 'none'",'Referrer-Policy':'no-referrer','Connection':'close'});
          res.end(text);
        };
        if (used || req.method!=='GET' || req.headers.host!==addr || !req.url.startsWith('/auth/callback?'))
          return send(404,'Unknown callback.');
        const p = new URL(req.url,redirect).searchParams;
        if (p.get('state')!==state || ['state','client_id','code','error'].some(k=>p.getAll(k).length>1))
          return send(400,'This callback does not match the pending sign-in.');
        used=true;
        const client=p.get('client_id') || returning?.client;
        const code=p.get('code');
        if (p.has('error') || !code || !client || client==='dynamic_agent_client'
            || (returning && client!==returning.client)) {
          send(400,'Connection cancelled. Return to PointDesk.');
          return finish(new Problem('No connection was saved. Allow ChatGPT plan access to continue.'));
        }
        send(200,'Return to PointDesk to finish connecting. You can close this tab.');
        finish(null,{redirect,code,client,nonce,verifier});
      });
      open(authURL({host,returning,nonce,state,verifier,redirect}));
    });
  });
}
function credentials(body, old) {
  const scopes=body.scope || old?.scopes || '';
  check(scopes.split(/\s+/).includes('chatgpt.tokens.use.direct'),
        'Enable ChatGPT plan usage during sign-in.');
  check(body.access_token && body.refresh_token && Number(body.expires_in)>0,authFailed);
  return {access:body.access_token,refresh:body.refresh_token,scopes,
          expires:Date.now()+1000*Number(body.expires_in)};
}
async function verify(id,client,nonce,signal) {
  const jwks = await json(issuer+'/.well-known/jwks.json',signal);
  return claims(id,jwks.keys,client,nonce);
}
async function connect(store,open,signal,returning) {
  const details=await callback({host:store.host(),returning,open,signal});
  const {client,code,redirect,nonce,verifier}=details;
  const tokens=await json(tokenURL,signal,{grant_type:'authorization_code',client_id:client,
    code,code_verifier:verifier,redirect_uri:redirect,resource});
  const identity=tokens.id_token;
  const c=await verify(identity,client,nonce,signal);
  check(!returning || c.sub===returning.subject,'Different ChatGPT account. Use Add account.');
  const profile={kind:'chatgpt',client,identity,subject:c.sub,email:c.email || 'ChatGPT',
    model:'gpt-6-luna',...credentials(tokens)};
  signal.throwIfAborted();
  return profile;
}
async function renew(store,profile,signal) {
  if (profile.expires > Date.now()+60000) return profile;
  check(profile.refresh,'Reconnect your ChatGPT account.');
  const body=await json(tokenURL,signal,{grant_type:'refresh_token',client_id:profile.client,
    refresh_token:profile.refresh,resource});
  const updated={...profile,...credentials(body,profile)};
  if(body.id_token){
    const identity=await verify(body.id_token,profile.client,null,signal);
    check(identity.sub===profile.subject,authFailed);
    updated.identity=body.id_token;
  }
  store.write(idFor(profile),updated);
  return updated;
}
function idFor(p) { return 'account-'+digest(JSON.stringify([p.client,p.subject])); }
async function disconnect(store,p,signal) {
  if (p.refresh) {
    const meta=await json(issuer+'/.well-known/openid-configuration', signal);
    check(meta.issuer===issuer && new URL(meta.revocation_endpoint).origin===issuer, authFailed);
    const res=await fetch(meta.revocation_endpoint,{method:'POST',redirect:'error',signal:timeout(signal),
      body:new URLSearchParams({token:p.refresh,token_type_hint:'refresh_token',client_id:p.client})});
    check(res.ok,'ChatGPT did not confirm sign-out. Try again.');
  }
  store.write(idFor(p),{kind:p.kind,subject:p.subject,email:p.email,client:p.client,model:p.model});
}
module.exports={authURL,callback,claims,connect,idFor,renew,disconnect,credentials,resource};
