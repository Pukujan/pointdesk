// Test actual tab-sharing transport and named control dispatch over a Unix
// socket. Page objects are in memory. No browser, extension, screen or network.
'use strict';
const assert = require('node:assert/strict');
const {serve,transport} = require('../pointdesk/pair.cjs');
const readline = require('node:readline');
const url = 'https://fixture.invalid/';
let selected = 0;
const pressed = [0,0];
function page(i) {
  const button = {
    isVisible:async()=>true, isEnabled:async()=>true, evaluate:async()=>true,
    click:async()=>pressed[i]++, dispose:async()=>{}
  };
  const locator = {
    evaluate:async(_,el)=>el===button, count:async()=>1, isEnabled:async()=>true,
    elementHandle:async()=>button
  };
  return {
    isClosed:()=>false,url:()=>url,
    evaluate:async fn => String(fn).includes('document.title') ? {title:'Fixture '+i,epoch:100+i,url} :
      String(fn).includes('timeOrigin') ? 100+i :
      {visible:selected===i,bounds:[20,50,1000,600]},
    getByRole:(role,opts)=>{
      assert.equal(role,'button');
      assert.equal(opts.exact,true);
      assert.equal(opts.name,'Review');
      return locator;
    },
    screenshot:async()=>Buffer.from('fixture-'+i)
  };
}
async function main(){
  for (const name of ['brave','edge','chrome','chromium']) {
    const config = transport(name,'Profile 2');
    const endpoint = new URL(config.url);
    assert.equal(endpoint.protocol,'extension:');
    assert.equal(decodeURIComponent(endpoint.pathname),'/Profile 2');
    assert.equal(endpoint.searchParams.get('executablePath'),config.executable);
    assert.ok(config.extension.includes('/Profile 2/Extensions/'));
  }
  for (const name of ['firefox','safari','unknown']) assert.throws(()=>transport(name,'Default'));
  assert.throws(()=>transport('brave','../Default'));
  const info = {browser:'brave',profile:'Default',window:'a'.repeat(32)};
  const services = [];
  for(let i=0;i<2;i++){
    selected=i;
    services.push(await serve(page(i),process.argv[2],info));
  }
  selected=0;
  console.log(JSON.stringify(services.map(s=>s.tab)));
  for await(const line of readline.createInterface({input:process.stdin})){
    if (line==='switch') selected = 1-selected;
    console.log(JSON.stringify(pressed));
  }
  for (const s of services) s.close();
}
main().catch(e=>{console.error(e.message); process.exit(1);});
