// Opt-in. Run with a locally configured PointDesk.app and a provider preset.
// One synthetic form, one Agent Chrome MCP task, one independent receipt.
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const assert=require('node:assert/strict'),http=require('node:http');
const {once}=require('node:events'),{randomUUID}=require('node:crypto');
const [app,preset]=process.argv.slice(2);
assert(app && preset);
const resources=path.resolve(app,'Contents/Resources');
const {Live,Desktop}=require(resources+'/live/worker.cjs');
const {Store}=require(resources+'/live/store.cjs');
const {apiProfile}=require(resources+'/live/models.cjs');
async function exercise(){
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'pointdesk-form-'));
  const profile=apiProfile({preset}), label='Maple 338',form='/'+randomUUID(),records=[];
  const httpd=http.createServer((req,res)=>{
    if(req.url===form && req.method==='GET'){
      res.setHeader('Content-Type','text/html; charset=utf-8');
      return res.end('<title>Local sample</title><label>Reference<input id="ref"></label>'+
        '<button disabled id="save">Store sample</button><script>'+
        'ref.oninput=()=>save.disabled=!ref.value;save.onclick=()=>{save.disabled=true;'+
        'fetch(location.pathname,{method:"POST",body:ref.value});save.textContent="Stored"}</script>');
    }
    if(req.url===form && req.method==='POST'){
      let v='';req.on('data',b=>{v+=b});req.on('end',()=>{records.push(v);res.end('OK')});return;
    }
    res.writeHead(404);res.end();
  });
  httpd.listen(0,'127.0.0.1');await once(httpd,'listening');
  const url='http://127.0.0.1:'+httpd.address().port+form;
  const desk=new Desktop(resources+'/pointdesk.pyz',true);
  const invoke=desk.request.bind(desk);
  let target,opened=false,edited=false,pressed=false,failed,recalling=false,answer='';
  desk.request=async(r,...rest)=>{
    if(recalling){failed='Unexpected tool during recall';assert.fail(failed)}
    console.log('request',r.op,r.args.action,Object.keys(r.args).sort().join(','),r.args.target===target?'same':'other');
    assert.equal(r.op,'browser');
    const a=r.args;
    if(a.action==='open'){
      assert(!opened && a.url===url && [undefined,'background'].includes(a.mode) &&
        [undefined,'agent-chrome'].includes(a.browser));
      opened=true;
    } else {
      assert(target && a.target===target);
      if(a.action==='set_text'){
        assert(!edited && a.label==='Reference' && a.text===label);edited=true;
      } else if(a.action==='press'){
        assert(edited && !pressed && a.label==='Store sample');pressed=true;
      } else assert(['controls','close'].includes(a.action));
    }
    const res=await invoke(r,...rest);
    if(a.action==='open'){
      assert.equal(res.mode,'background');assert.equal(res.browser,'agent-chrome');target=res.target;
    }
    if(a.action!=='close')assert.equal(res.route,'playwright');
    console.log(a.action,res.route || 'closed');
    return res;
  };
  const live=new Live(new Store(path.join(tmp,'assistant')),profile,{control:true,visual:true},desk,
    (op,v)=>{if(op==='error')failed=v.text;if(op==='reply')answer=v.text;});
  const stop=setTimeout(()=>{failed='Timeout';live.cancel()},90000);
  try{
    await live.handle({op:'turn',source:'typed',text:'In a new background Agent Chrome tab, open '+url+
      ' and fill Reference with “'+label+'”. Then press Store sample once. Use Playwright. Keep it in the background.'});
    if(failed)throw new Error(failed);
    await new Promise(r=>setTimeout(r,350));
    assert(pressed);assert.deepEqual(records,[label]);
    recalling=true;
    answer='';
    await live.handle({op:'turn',source:'typed',text:'From our conversation, what exact Reference did you enter? Reply only with the reference. Do not inspect or operate anything.'});
    assert(!failed && answer.includes(label));
    assert.deepEqual(records,[label]);
    console.log('PASS',preset,'one verified loopback receipt and recall without another desktop request');
  } finally {
    console.log('verified form receipts',records.filter(x=>x===label).length);
    clearTimeout(stop);live.cancel(false);desk.close();httpd.close();
    fs.rmSync(tmp,{recursive:true,force:true});
  }
}
exercise().catch(e=>{console.error(e.message);process.exitCode=1;});
