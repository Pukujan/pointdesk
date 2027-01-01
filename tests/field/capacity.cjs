// Test the installed session store with synthetic data in a new directory.
// The driver never opens a real account or contacts a provider.
const { join } = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const assert = require('node:assert/strict');
const app = join(os.homedir(),'Applications/PointDesk.app/Contents/Resources/live');
const { Sessions, Store, Problem } = require(join(app,'store.cjs'));
const { Live } = require(join(app,'worker.cjs'));
const out = join(__dirname,'../../.build/matrix/parallel');
const run=process.argv[2] || 'capacity';
assert(/^[A-Za-z0-9_-]+$/.test(run));
fs.mkdirSync(out,{recursive:true,mode:0o700});
const ledger = fs.openSync(join(out,run+'.jsonl'),'wx',0o600);
const profile = {kind:'api',base:'https://example.invalid',model:'test'};
function exercise(i) {
  const tmp = fs.mkdtempSync(join(os.tmpdir(), 'pointdesk-capacity-'));
  try {
    const store = new Store(join(tmp,'assistant'));
    const live = new Live(store,profile,{}, {control:op=>assert(['cancel','reset'].includes(op))},()=>{});
    const session = live.sessions;
    const prefix = 'Maple '+i+' ';
    for(let n=0;n<30;n++)session.note('remember',prefix+n);
    session.note('remember',prefix+'1');
    assert.equal(session.summary().notes.length,30);
    assert.throws(()=>session.note('remember',prefix+'30'),Problem);
    session.note('forget',prefix+'29');
    session.note('remember','w'.repeat(360));
    session.note('forget','w'.repeat(360));
    assert.throws(()=>session.note('remember','z'.repeat(361)),Problem);
    assert.throws(()=>session.note('remember','my password'),Problem);
    let first;
    for(let n=0;n<51;n++){
      session.select(null);
      session.record(prefix+n,'First');
      first ??= session.active.id;
    }
    assert.equal(session.summary().chats.length,50);
    assert.throws(()=>session.select(first),Problem);
    for(let n=0;n<52;n++)session.record(prefix+n,'reply '+n);
    assert.equal(session.active.turns.length,50);
    assert.equal(session.active.turns[0].answer,'reply 2');
    assert.equal(session.context().recent.length,6);
    assert.equal(session.context().recent[0].answer,'reply 46');
    session.record('a'.repeat(1800),'b'.repeat(3750));
    assert.equal(session.active.turns.at(-1).user.length,1600);
    assert.equal(session.active.turns.at(-1).answer.length,3600);
    const before=JSON.stringify(session.data);
    session.record('red','green',{visual:true});
    session.record('yellow','blue',{input:true});
    session.record('Type a sentence','orange');
    assert.equal(JSON.stringify(session.data),before);
    for(let n=0;n<8;n++){
      live.cur={id:n,controller:new AbortController(),log(){}};
      live.cancel(false);
    }
    assert.equal(session.context().state.length,4);
    assert.equal(session.scratch.length,4);
    const restored = new Sessions(store,profile);
    assert.equal(JSON.stringify(restored.data),before);
    assert.equal(restored.context().state.length,0);
    assert.equal(restored.summary().notes.length,29);
    session.select(null);
    assert.equal(session.context().state.length,0);
    assert.equal(fs.statSync(store.file(session.key)).mode&0o077,0);
  } finally { fs.rmSync(tmp,{force:true,recursive:true}); }
}
for(let i=0;i<100;i++){
  if(fs.existsSync(join(out,'stop')) || ['disabled','paused'].some(f=>fs.existsSync(join(os.homedir(),'.pointdesk',f))))break;
  const item={index:i,started:Date.now(),verified:false};
  try{exercise(i);item.verified=true;}
  finally{item.ended=Date.now();fs.writeSync(ledger,JSON.stringify(item)+'\n');}
}
fs.closeSync(ledger);
