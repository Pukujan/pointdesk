// Opt-in macOS integration. The harness owns two loopback tabs and a separate
// disposable window from stage.py. Only these sources can provide images.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {once}=require('node:events'),http=require('node:http'),assert=require('node:assert/strict');
const {randomUUID}=require('node:crypto');
const [app,mode,preset,out]=process.argv.slice(2);
assert(['tabs','window'].includes(mode));
const root=path.resolve(app,'Contents/Resources'),liveDir=root+'/live';
const {Live,Desktop}=require(liveDir+'/worker.cjs'), {apiProfile}=require(liveDir+'/models.cjs');
const {Store,Problem}=require(liveDir+'/store.cjs');
const sample=fs.readFileSync(path.join(__dirname,'../../.build/matrix/proof-target'),'utf8').trim();
const scope='org.pointdesk.installer-sample.'+path.basename(sample);
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'pd-views-'));
const service=http.createServer((req,res)=>{
  if(!['/a','/b'].includes(req.url)){res.writeHead(404);res.end();return;}
  const a=req.url==='/a';
  res.setHeader('Content-Type','text/html');
  res.end('<title>'+(a?'Maple':'Cedar')+'</title><style>body{margin:0;background:white;display:grid;'+
    'place-items:center}div{width:48vmin;height:48vmin;background:'+(a?'#0058ff;border-radius:50%':'#ff6600')+'}</style><div></div>');
});
async function run(){
  const tabs=mode==='tabs';
  const safe=()=>!['focus-lost','done'].some(k=>fs.existsSync(path.join(sample,k)));
  assert(safe());
  const desktop=new Desktop(tabs?root+'/pointdesk.pyz':sample+'/bin/pointdesk.pyz',true);
  const signal=AbortSignal.timeout(80000);
  const invoke=desktop.request.bind(desktop),allowed=new Set();
  let seen=0,count=0,selected;
  const timer=setTimeout(()=>desktop.close(),85000);
  try {
    if(tabs){
      service.listen(0,'127.0.0.1');await once(service,'listening');
      for(const suffix of ['a','b']){
        const url='http://127.0.0.1:'+service.address().port+'/'+suffix;
        const reply=await invoke({id:randomUUID(),op:'browser',args:{action:'open',mode:'background',url}},signal);
        assert(reply.route==='playwright' && reply.mode==='background');
        allowed.add(reply.target);
        if(suffix==='a')selected=reply.target;
      }
      assert.equal(allowed.size,2);
    }
    const store=new Store(path.join(temp,'assistant'));
    desktop.request=async(r,token,progress)=>{
      const a=r.args;
      console.log('model',r.op,a.action||'',a.target?(a.target===selected?'match':'other'):'');
      if(!safe() || ++count>8)throw new Problem('Fixture unavailable.');
      if(tabs && r.op==='browser' && ((a.action==='tabs'&&(!a.browser||a.browser==='agent-chrome')) ||
         (a.action==='controls'&&allowed.has(a.target))))return invoke(r,token,progress);
      if(!tabs && r.op==='inspect' && ['list','controls','windows'].includes(a.action))return invoke(r,token,progress);
      if(r.op!=='target_view' || (tabs ? a.target!==selected || a.app : a.target ||
        ![scope,'dispatch studio'].includes(a.app?.toLowerCase())))throw new Problem('Outside requested test surface.');
      const v=await invoke(r,token,progress);
      assert.equal(v.scope,tabs?'tab':'window');
      assert(v.frames?.length);
      fs.writeFileSync(out,Buffer.from(v.frames[0],'base64'),{mode:0o600});
      seen+=v.frames.length;
      return v;
    };
    let answer='',error='';
    const live=new Live(store,apiProfile({preset}),{control:true,visual:true},desktop,(ev,x)=>{
      if(ev==='reply')answer=x.text;
      if(ev==='error')error=x.text;
    });
    const text=tabs?'Look at the background Agent Chrome tab titled Maple. What color and shape can you see in that tab?':
      'Look at the Dispatch Studio window in the background. What result is visibly displayed under Calculate? Read the digits from the window image.';
    await live.handle({op:'turn',source:'typed',app:'org.example.other',text});
    console.log(mode,preset,'frames',seen,'answer',answer.slice(0,135),'error',error);
    assert(safe() && !error && seen>0);
    assert(tabs ? /blue/i.test(answer) && /circle|round/i.test(answer) : /338/.test(answer));
    console.log('PASS',mode,preset);
  }finally{
    clearTimeout(timer);desktop.close();service.close();fs.rmSync(temp,{recursive:true,force:true});
  }
}
run().catch(e=>{console.error(e.message);process.exitCode=1});
