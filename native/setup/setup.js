// Adapted from Opensky setup (MIT, see LICENSE). Local WKWebView with a narrow bridge.
const $ = id=>document.getElementById(id);
const view = $('view');
const scene = new Sky($('sky'));
setPlatform('darwin');
const post = (op,params={})=>window.webkit.messageHandlers.pointdesk.postMessage({op,...params});
$('close').append(draw('close'));
$('close').onclick = ()=>post('close');
$('move').onmousedown=()=>post('drag');
let position=0, back, busy=false, info={accounts:[],presets:[]}, selected, ready=false;
let useAPI=false, loadingModels=false;
let options={control:true,visual:true}, route='quick', client='codex', preset='';
let grantsFor=null;
let entry=window.pointDeskEntry || 'welcome';
const starting=()=>entry==='voice'||entry==='keyboard';
const startLabel=()=>entry==='voice'?'Start voice':'Start typing';
const accountName=a=>info.presets.find(p=>p.id===a.preset)?.name || a.name || a.model || 'Saved model';
function useGrants(account){
  const id=account?.id || 'mcp';
  if(grantsFor===id)return;
  grantsFor=id;
  const prior=account?.access || (id===info.current?info:null);
  options={control:prior?.control!==false,visual:prior?.visual!==false};
}
function flags(mcp=false) {
  return [flag('Allow requested Mac actions',options.control,v=>options.control=v),
    !mcp&&flag('Share images when I ask about the screen or replay',options.visual,v=>options.visual=v)];
}
function settingsLinks(){
  return h('.privacyLinks',null,...[['screen','Screen Recording'],['mic','Microphone'],['access','Accessibility']]
    .map(([pane,title])=>link(title,()=>post('privacy',{pane}))));
}
function rail() {
  const last = 4;
  const now = position / last;
  const ticks = [];
  for (let i = 0; i <= last * 4; i++) {
    const part = i / (last * 4);
    const classes = [i % 4 ? "" : "tall", part <= now ? "done" : ""];
    ticks.push(
      h("i", {
        class: classes.join(" ").trim() || null,
        style: `top:${(1 - part) * 368}px`,
      }),
    );
  }
  const before = $("needle")?.style.top || "368px";
  const needle = h("i", { id: "needle", style: "top:" + before });
  $("rail").replaceChildren(...ticks, needle);
  needle.getBoundingClientRect();
  needle.style.top = (1 - now) * 368 - 0.7 + "px";
}

const primary = (text, onclick, props) => btn('pri',text,onclick,{id:'next',...props});
const link = (text, onclick) => h('button.link',{onclick},text);
const fields = (...nodes)=>h('.fields',null,...nodes);
const note=text=>h('.note',null,text);
const row=(title,input)=>h('label',null,h('span',null,title),input);
const flag=(title,checked,change)=>h('label',null,h('input',{type:'checkbox',checked,onchange:e=>change(e.target.checked)}),title);
function select(list, value, change){
  const el=h('select',{onchange:e=>change(e.target.value)},list.map(([k,v])=>h('option',{value:k},v)));
  el.value=value;return el;
}
function option(icon,title,detail,chosen,pick) {
  return h('button.option',{'aria-pressed':String(chosen),onclick:pick},draw(icon),words(title,detail),h('b'));
}
function error(text) {
  $('problem')?.remove();
  if(text)view.append(h('.warning',{id:'problem',role:'alert'},text));
}
function page(n,title,desc,nodes,actions,prev,hero=false){
  busy=false;position=n;back=prev;
  $('rail').style.visibility=starting()?'hidden':'';
  scene.climb([0,.12,.24,.38,1][n]);rail();
  $('win').classList.toggle('bright',n===4);
  const head=h('h1.in',{tabindex:'-1'},title);
  view.replaceChildren(h(hero?'.copy':'.copy.top',null,head,h('p.sub.in.d1',{id:'sub'},desc)),
    h(hero?'.hero.in.d1':'.block.in.d2',null,...nodes),
    h('.foot.in.d3',null,prev && round('back','Back','back',()=>back()),h('span.gap'),...actions));
  $('live').textContent=title+' '+desc;
  head.focus({preventScroll:true});
}
function pending(title,desc,cancel) {
  page(2,title,desc,[],[link('Cancel',()=>{post('cancel');cancel();})],null);
  busy=true;
}
function welcome(){
  page(0,'Your Mac, by voice','Point, ask a question or give a command. PointDesk types its reply while you keep working.',
    [h('.prompt',null,h('i.mark'),h('span',null,'Open Calculator and add 15,000 + 5,000'),draw('mic'))],
    [primary('Set up PointDesk',mode)],null,true);
}
function quickStart(){
  route='quick';
  const choices=info.accounts.filter(a=>a.connected);
  if(!choices.length)return provider();
  const voice=entry==='voice';
  const chosen=choices.find(a=>a.id===selected?.id) ||
    choices.find(a=>a.id===info.current) || choices[0];
  const picker=select(choices.map(a=>[a.id,accountName(a)]),chosen.id,id=>{
    selected=choices.find(a=>a.id===id);
    useGrants(selected);
    quickStart();
  });
  picker.id='savedModel';
  selected=chosen;
  useGrants(selected);
  page(2,voice?'Choose a voice model':'Choose a model',
    'Use a saved connection. PointDesk will remember it for Quick Tasks.',
    [fields(row('Connection',picker),...flags(),
      note(voice?'Your Mac transcribes speech. Your model gets the text, requested images and relevant controls.':
        'Your model gets text, requested images and relevant controls. Your mic stays off.'),settingsLinks())],
    [link('Other connections',provider),primary(startLabel(),()=>{
      if(!selected || busy)return;
      busy=true;
      $('next').disabled=true;
      post('save',{id:selected.id,...options});
    })],null);
}
window.enterQuick = intent=>{
  if(!['voice','keyboard'].includes(intent) || busy || (position>1 && !$('savedModel')))return false;
  entry=intent;
  if(ready)quickStart();
  return true;
};
function mode(){
  const choose=v=>{route=v;mode();};
  page(1,'How will you use PointDesk?','You can switch modes anytime from the PointDesk menu.',
    [option('mic','Quick tasks','Speak or type, get an answer, or control an app.',route==='quick',()=>choose('quick')),
     option('server','Coding and deeper analysis','Connect an existing ChatGPT or Gemini agent over MCP.',route==='mcp',()=>choose('mcp'))],
    [primary('Continue',()=>route==='mcp'?agents():provider())],entry==='welcome'?welcome:null);
}
function agents(){
  const choose=v=>{client=v;agents();};
  page(2,'Connect your coding agent','Keep using your existing conversation. PointDesk supplies Mac tools when you ask.',
    [option('chat','ChatGPT with Codex','Register the PointDesk MCP server in Codex.',client==='codex',()=>choose('codex')),
     option('server','Gemini in Antigravity','Register PointDesk in Antigravity’s MCP settings.',client==='antigravity',()=>choose('antigravity'))],
    [primary('Continue',permissions)],mode);
}
function connect(id) {
  pending('Connecting ChatGPT','Approve PointDesk in your browser, then return here. Your password stays with OpenAI.',provider);
  post('signin',{id});
}
const providerBack=()=>starting()?(info.accounts.some(a=>a.connected)?quickStart:null):mode;
function modelLabel(a){
  if(a.kind==='chatgpt')return 'ChatGPT';
  return a.preset?accountName(a).split(' · ')[0]:accountName(a);
}
function compactLabel(text,limit){
  const chars=Array.from(text);
  if(chars.length<=limit)return text;
  const tail=Math.floor(limit/3);
  return chars.slice(0,limit-tail-1).join('')+'…'+chars.slice(-tail).join('');
}
function modelDetail(a){
  if(!a.connected)return 'Signed out';
  if(a.kind==='chatgpt')return [a.name,a.model].filter(Boolean).join(' · ');
  const service=a.preset && accountName(a).split(' · ').slice(1).join(' · ');
  if(service)return service;
  try{return new URL(a.base).host;}catch{return 'OpenAI-compatible API';}
}
function provider(){
  // The settings response can arrive after the first Continue click.
  if(!ready){
    loadingModels=true;
    return page(2,'Choose your AI','Loading saved models…',[],[],()=>{loadingModels=false;mode();});
  }
  const accounts=info.accounts;
  if(!accounts.length)return addProvider();
  selected=accounts.find(a=>a.id===selected?.id) ||
    accounts.find(a=>a.id===info.current && a.connected) ||
    accounts.find(a=>a.connected) || accounts[0];
  const action=a=>!a.connected?'Sign in to ChatGPT':a.kind==='chatgpt'?'Choose ChatGPT model':
    'Use '+compactLabel(modelLabel(a),24);
  const primaryAction=primary(action(selected),()=>{
    if(!selected.connected)return connect(selected.id);
    if(selected.kind==='api')return permissions();
    pending('Checking access','Looking up models on your ChatGPT plan.',provider);
    post('models',{id:selected.id});
  });
  const cards=accounts.map(a=>{
    const title=modelLabel(a),detail=modelDetail(a);
    const card=option(a.kind==='chatgpt'?'chat':'server',compactLabel(title,28),detail,a===selected,()=>{
      selected=a;
      cards.forEach(c=>c.setAttribute('aria-pressed',String(c===card)));
      primaryAction.textContent=action(a);
    });
    card.title=title+' · '+detail;
    card.setAttribute('aria-label',card.title);
    return card;
  });
  page(2,'Choose your AI','Choose a saved model for voice and typing.',[
    h('.models',null,...cards),
    h('.modelLinks',null,link('Add connection',addProvider),link('Manage model',manage))
  ],[primaryAction],providerBack());
  cards[accounts.indexOf(selected)].scrollIntoView({block:'nearest'});
  if(info.unavailable)error(info.unavailable);
}
function addProvider(){
  const nodes=[option('chat','ChatGPT','Use your ChatGPT plan. GPT-6 Luna is the default.',!useAPI,()=>{useAPI=false;addProvider();}),
    option('key','OpenAI-compatible API','Use a base URL, API key and model ID.',useAPI,()=>{useAPI=true;addProvider();})];
  page(2,info.accounts.length?'Add a connection':'Choose your AI','Choose how to connect your model.',nodes,
    [useAPI?primary('Set up API',api):primary('Continue with ChatGPT',()=>connect(),{class:'btn pri plan'})],
    info.accounts.length?provider:providerBack());
  if(info.unavailable)error(info.unavailable);
}
function manage(){
  page(2,selected.kind==='chatgpt'?'ChatGPT account':'API connection',accountName(selected),
    [fields(note(selected.base||'Using ChatGPT plan'),note('Disconnecting leaves your saved sessions on this Mac.'))],
    [(selected.kind==='chatgpt'&&link('Manage usage',()=>post('usage'))),primary(selected.kind==='chatgpt'?'Sign out':'Remove connection',()=>{
      post('disconnect',{id:selected.id});pending('Disconnecting','Removing credentials from PointDesk.',provider);
    })],provider);
}
function api(){
  const fixed=info.presets.find(p=>p.id===preset);
  const input=(label,value='',type='text')=>h('input',{type,placeholder:label,value,autocomplete:'off',
    spellcheck:'false',autocapitalize:'off',disabled:!!fixed});
  const base=input('https://api.example.com/v1',fixed?.base);
  const model=input('Model ID',fixed?.model);
  const key=input(fixed?(fixed.vault?'Managed by Octo Vault':'No key needed on this network'):'API key, if required','','password');
  page(2,'Connect an API','PointDesk will send a short test prompt before saving this connection locally.',
    [fields(info.presets.length>0&&row('Connection',select([['','Custom endpoint'],...info.presets.map(p=>[p.id,p.name])],preset,id=>{preset=id;api();})),
     row('Base URL',base),row('API key',key),row('Model',model),
     h('small',null,fixed?.vault?'Uses a short-lived vault key. Your provider key stays in the vault.':'Use an OpenAI-compatible Chat Completions endpoint.'))],
    [primary('Test connection',()=>{
      if(!model.value.trim() || !base.value.trim())return error('Enter the API base URL and model ID.');
      post('api',{base:base.value.trim(),model:model.value.trim(),key:key.value,preset});
      key.value='';pending('Checking the model','Waiting for a complete reply to a short test message.',api);
    })],addProvider);
}
function account(data){
  const models=data.models;
  selected=data.account;
  const current=models.includes(selected.model)?selected.model:models.includes('gpt-6-luna')?'gpt-6-luna':'';
  const picker=select([['','Select an available model'],...models.map(m=>[m,m==='gpt-6-luna'?'GPT-6 Luna':m])],
    current,id=>{$('next').disabled=!id;});
  page(2,'You’re using your ChatGPT plan','Eligible requests use your ChatGPT plan or available credits. You can review limits in ChatGPT settings.',
    [fields(row('Account',h('strong',null,selected.name)),row('Model',picker),
      !current&&note('GPT-6 Luna is unavailable on this account. Choose a listed model.'))],
    [link('Manage usage',()=>post('usage')), primary('Continue',()=>{
      post('choose',{id:selected.id,model:picker.value});pending('Saving connection','Verifying your selected model.',provider);
    },{disabled:!current})],provider);
}
function permissions(){
  const mcp=route==='mcp';
  useGrants(mcp?null:selected);
  page(3,mcp?'Choose agent access':'What can PointDesk do?',
    mcp?'Your agent can request screenshots and use the controls you allow.':
      'Choose what '+(modelLabel(selected).length<=28?modelLabel(selected):'your model')+' can use. You can change this later.',
    [fields(...flags(mcp),
      h('small',null,mcp?'This adds an MCP entry for the selected client. Existing configurations are preserved.':
       'Speech is transcribed locally. Your provider gets text, recent context, relevant controls and images you request.'),
      h('small',null,'Review permissions in Mac settings. Recording starts only when you press Record.'),settingsLinks())],
    [primary(mcp?'Register PointDesk':starting()?startLabel():'Save and continue',()=>{
      if(mcp)post('register',{client,control:options.control});
      else post('save',{id:selected.id,...options});
      $('next').disabled=true;busy=true;
    })],mcp?agents:provider);
}
function finish(mcp,detail){
  page(4,mcp?'PointDesk is registered':'Ready for a quick task',
    mcp?(detail || 'Reload MCP in your agent, then ask about what you’re pointing at.'):
    'Start Live from the waveform button. You can speak, type or say “stop” to interrupt.',
    [h('.prompt',null,h('i.mark'),h('span',null,mcp?'What am I pointing at?':'What’s 15,000 plus 5,000?'),draw('mic'))],
    [primary('Done',()=>post('finish',{mode:route}))],null,true);
}
window.fromMac = data=>{
  if(data.accounts) info=data;
  switch(data.event){
    case 'settings':{
      grantsFor=null;
      const refresh=ready || loadingModels;
      ready=true;loadingModels=false;
      if(refresh)provider();
      else if(starting())quickStart();
      break;
    }
    case 'registered':finish(true,data.text);break;
    case 'models':account(data);break;
    case 'connected':selected=data.account;permissions();break;
    case 'saved':finish(false);break;
    case 'error':
      if(busy && position===2)provider();
      if($('next'))$('next').disabled=false;
      busy=false;error(data.text);break;
  }
};
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'){e.preventDefault();if(back)back();else post('close');}
  if(e.key==='Enter'&&!e.repeat&&!e.isComposing && !busy && !['BUTTON','SELECT'].includes(e.target.tagName)){
    e.preventDefault();$('next')?.click();
  }
});
if(entry==='settings')mode();
else if(starting())pending('Quick Tasks','Loading saved connections…',()=>post('close'));
else welcome();
post('list');
