// Interactive only. The MCP server cannot initiate an extension connection or grant access.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const net = require('node:net');
const crypto = require('node:crypto');
const operate = require('./page.cjs');
const families = {
  chrome:['chrome','Google Chrome','Google/Chrome'],
  edge:['msedge','Microsoft Edge','Microsoft Edge'],
  brave:['chromium','Brave Browser','BraveSoftware/Brave-Browser'],
  chromium:['chromium','Chromium','Chromium']
};
function transport(browser, profile) {
  if (!Object.hasOwn(families,browser) || !/^(Default|Profile [1-9][0-9]*)$/.test(profile)) throw Error();
  const [channel, app, data] = families[browser];
  const base = path.join(os.homedir(),'Library/Application Support',data);
  const executable = '/Applications/'+app+'.app/Contents/MacOS/'+app;
  const url = new URL('extension://'+channel+'/'+encodeURIComponent(profile));
  url.searchParams.set('executablePath',executable);
  url.searchParams.set('userDataDir',base);
  return {url:url.href,executable,extension:path.join(base,profile,'Extensions','mmlmfjhmonkocbjadbfplnigmagldckm')};
}

async function serve(page, root, info) {
  const dir = path.join(root,'tabs');
  fs.mkdirSync(dir,{recursive:true,mode:0o700});
  const stat = fs.lstatSync(dir);
  if (!stat.isDirectory() || stat.uid!==process.getuid() || (stat.mode & 0o077)) throw Error();
  const tag = crypto.createHash('sha256').update(info.browser+':'+info.window).digest('hex').slice(0,10);
  const tab = tag+crypto.randomBytes(11).toString('hex');
  const filename = path.join(dir,tab+'.sock');
  if (Buffer.byteLength(filename)>102) throw Error();
  const flags = () => page.evaluate(() => ({
    visible:document.visibilityState==='visible', bounds:[screenX,screenY,outerWidth,outerHeight]
  }));
  const start = await flags();
  if (!start.visible) throw Error();
  let busy = false;
  const server = net.createServer(socket=>{
    socket.setTimeout(8000,()=>socket.destroy());
    socket.on('error',()=>socket.destroy());
    socket.setEncoding('utf8');
    let data='';
    const done = value=>socket.end(JSON.stringify(value)+'\n');
    socket.on('data',async part=>{
      data+=part;
      if (data.length>32768) return socket.destroy();
      if (!data.includes('\n')) return;
      socket.removeAllListeners('data');
      if (busy) return done({refused:'busy'});
      busy=true;
      try {
        const r = JSON.parse(data);
        const read = ['identity','frame','controls'].includes(r.action);
        const ready = () => !page.isClosed() && !socket.destroyed &&
          !fs.existsSync(path.join(root,'disabled')) &&
          (read || !fs.existsSync(path.join(root,'paused')));
        if (!ready() || !['identity','frame','controls','press','enter','set_text'].includes(r.action))
          return done({refused:'stopped'});
        const state = await flags();
        if (state.bounds.some((v,i)=>v!==start.bounds[i])) return done({refused:'changed'});
        const result = await operate(page,r,ready);
        if (r.action==='identity') {
          if(r.describe===true && result.doc){
            const summary=await page.evaluate(()=>({title:document.title,epoch:performance.timeOrigin,url:location.href}));
            if(summary.url!==result.doc.url || summary.epoch!==result.doc.epoch)return done({refused:'changed'});
            result.title=summary.title.slice(0,180);
          }
          Object.assign(result,info,{tab,visible:state.visible,bounds:state.bounds});
        }
        done(result);
      } catch { done({uncertain:true}); }
      finally { busy=false; }
    });
  });
  process.umask(0o077);
  await new Promise((resolve,reject)=>server.once('error',reject).listen(filename,resolve));
  fs.chmodSync(filename,0o600);
  return {tab, close:()=>server.close()};
}
async function main() {
  const [browser,profile,window,modulePath] = process.argv.slice(2);
  if (!process.stdin.isTTY || process.platform!=='darwin' || !/^[a-f0-9]{32}$/.test(window) ||
      !path.isAbsolute(modulePath)) throw Error();
  const root = path.join(os.homedir(),'.pointdesk');
  const {url,executable,extension} = transport(browser,profile);
  if (!fs.existsSync(executable) || !fs.existsSync(extension) || fs.existsSync(path.join(root,'disabled')))
    throw Error();
  const pw = require(modulePath);
  const connection = await pw.chromium.connectOverCDP(url, {noDefaults:true,timeout:60000,headers:{
    'x-playwright-extension-client-name':'PointDesk',
    'x-playwright-extension-background':'true','x-playwright-extension-tab-group':'false',
    'x-playwright-extension-close-tabs-on-disconnect':'false'
  }});
  const pages = connection.contexts().flatMap(c=>c.pages());
  if (pages.length!==1 || !/^https?:\/\//.test(pages[0].url())) throw Error();
  const service = await serve(pages[0],root,{browser,profile,window});
  console.log('Shared tab '+service.tab+'. Stop sharing with Control-C.');
  function stop(){ service.close(); process.exit(0); }
  process.once('SIGINT',stop);
  process.once('SIGTERM',stop);
  connection.once('disconnected',stop);
  pages[0].once('close',stop);
}
if (require.main===module) main().catch(()=>{
  console.error('No tab shared. Check the existing profile, browser, extension and approved single tab.');
  process.exit(1);
});
module.exports = {serve,transport};
