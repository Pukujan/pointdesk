// Private to PointDesk Live. Persistent records never cross the web view.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {randomUUID, createHash} = require('node:crypto');
const digest = text => createHash('sha256').update(text).digest('hex');
class Problem extends Error {}
function check(ok, message) { if (!ok) throw new Problem(message); }

class Store {
  constructor(root = path.join(os.homedir(), '.pointdesk', 'assistant')) {
    this.root = root;
    fs.mkdirSync(root, {recursive:true,mode:0o700});
    const st = fs.lstatSync(root);
    check(st.isDirectory() && st.uid === process.getuid() && !(st.mode & 0o077),
      'PointDesk needs a private assistant folder.');
  }
  file(id) {
    check(/^[a-z0-9-]+$/i.test(id), 'Invalid record.');
    return path.join(this.root, id+'.json');
  }
  read(id, fallback) {
    const file = this.file(id);
    try {
      const fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
      try {
        const st = fs.fstatSync(fd);
        check(st.isFile() && st.uid === process.getuid() && !(st.mode & 0o077), 'Unsafe record permissions.');
        return JSON.parse(fs.readFileSync(fd,'utf8'));
      } finally { fs.closeSync(fd); }
    } catch (e) {
      if (e.code === 'ENOENT') return fallback;
      throw new Problem('PointDesk could not open its local data. Your saved files were left alone.');
    }
  }
  write(id, value) {
    const dest = this.file(id), tmp = dest+'.'+randomUUID();
    try {
      fs.writeFileSync(tmp, JSON.stringify(value), {mode:0o600,flag:'wx'});
      fs.renameSync(tmp, dest);
    } finally { fs.rmSync(tmp,{force:true}); }
  }
  remove(id) { fs.rmSync(this.file(id), {force:true}); }
  host() {
    let id = this.read('host');
    if (!id) { id = 'urn:uuid:'+randomUUID(); this.write('host', id); }
    return id;
  }
}
function scope(profile) {
  // Changing API credentials or signing in to a different workspace must not
  // hand the new provider somebody else's previous chat.
  if (profile.kind === 'chatgpt') return digest(JSON.stringify(['oauth',profile.client,profile.subject]));
  return digest(JSON.stringify([profile.base,profile.model,profile.vault || profile.key || 'local']));
}
// Only storage policy uses this test. It never selects a tool or changes a
// transcript. Ordinary verbs ("type", "write", "fill") aren't secret data.
const privateTurn = text => /\b(password|secret|api[\s_-]?key|bearer|token|passcode|otp|pin code|credit card|private key)\b|sk-[a-z0-9_-]{10,}|octo_(?:tmp|vault|live)_/i.test(text);

// Send complete exchanges, newest first for budgeting, in conversational
// order on the wire. The model can page back through a busy chat on demand.
const CONTEXT = 48000;
// A single large inspection must not squeeze both sides of a conversation
// out of the next request. Its full text remains available through memory.
const LINKED_NOTES=Symbol('saved notes');
function entryForContext(entry,turn) {
  if(!entry.observations || JSON.stringify(entry.observations).length<=8000)return entry;
  const {observations,...exchange}=entry;
  return {...exchange,observations:observations.map(o=>({tool:o.tool,action:o.action,
    ok:o.result?.ok})),receiptTurn:turn};
}
function page(turns, before=turns.length, budget=CONTEXT) {
  let start=before;
  const recent=[];
  while(start>0) {
    const entry=entryForContext(turns[start-1],start);
    const size=JSON.stringify(entry).length;
    if(size>budget && start!==before)break;
    budget-=size;
    recent.push(entry);
    start--;
  }
  return {recent:recent.reverse(),...(start?{before:start}:{})};
}

class Sessions {
  constructor(store, profile) {
    this.store = store;
    this.key = 'sessions-'+scope(profile);
    this.data = store.read(this.key,{chats:[],notes:[]});
    // Overlays belong to one worker and one chat. Never serialize these with
    // the saved profile. Include the ordinary turns too, in their real order.
    this.working = new Map();
    this.scratch = [];
  }
  get active() { return this.data.chats.find(c=>c.id===this.data.current); }
  get turns() { return this.working.get(this.data.current)?.turns || this.active?.turns || []; }
  save() {
    // A Live-only thread may have no persisted turns yet.
    this.store.write(this.key,{...this.data,current:this.active?.id || null});
  }
  summary() {
    const chats=new Map(this.data.chats.map(({id,title,time})=>[id,{id,title,time}]));
    for(const [id,chat] of this.working) {
      chats.set(id,{id,title:chats.get(id)?.title || 'Live conversation',time:chat.time});
    }
    return {current:this.data.current,chats:[...chats.values()].sort((a,b)=>b.time-a.time),
            notes:this.data.notes};
  }
  select(id) {
    check(!id || this.working.has(id) || this.data.chats.some(c=>c.id===id),'Choose a session from this connection.');
    this.data.current = id || null;
    this.scratch = [];
    this.save();
    return this.turns.at(-1);
  }
  delete(id) {
    this.working.delete(id);
    this.data.chats=this.data.chats.filter(c=>c.id!==id);
    if (this.data.current===id) this.select(null);
    else this.save();
  }
  record(user,answer,{visual=false,input=false,observations=[],remembered=[],status}={}) {
    const time=Date.now();
    const id=this.data.current ||= randomUUID();
    const entry={user,answer};
    if(remembered.length)entry[LINKED_NOTES]=remembered.map(n=>digest(n.trim().toLowerCase()));
    if(status)entry.status=status;
    if(observations.length)entry.observations=observations;
    const turns=[...this.turns,entry].slice(-100);
    this.working.delete(id);
    this.working.set(id,{time,turns});
    if(this.working.size>50)this.working.delete(this.working.keys().next().value);

    if(input || visual || remembered.length || status || privateTurn(user) || privateTurn(answer))return;
    const chat=this.active || {id,title:user.slice(0,70),turns:[]};
    // No tool arguments, receipts, images, errors or partial replies on disk.
    chat.turns=[...chat.turns,{user,answer}].slice(-100);
    chat.time=time;
    this.data.chats=[chat,...this.data.chats.filter(c=>c.id!==id)].slice(0,50);
    this.save();
  }
  note(action,value) {
    const note=value.trim();
    check(note.length > 0 && note.length <= 360, 'Use a short note.');
    const notes = this.data.notes;
    const index = notes.findIndex(t=>t.toLowerCase()===note.toLowerCase());
    if (action==='forget') {
      if (index < 0) return 'I couldn’t find that exact memory. You can remove it in Sessions.';
      const hash=digest(note.toLowerCase());
      for(const [id,chat] of this.working) {
        chat.turns=chat.turns.filter(turn=>!turn[LINKED_NOTES]?.includes(hash));
        if(!chat.turns.length){
          this.working.delete(id);
          if(id===this.data.current && !this.active)this.data.current=null;
        }
      }
      notes.splice(index,1); this.save(); return 'Removed that memory.';
    }
    check(!privateTurn(note), 'I skipped saving potentially private text.');
    if (index<0) {
      check(notes.length < 30,'Remove a saved note before adding another.');
      notes.push(note); this.save();
    }
    return 'I’ll remember that for this connection.';
  }
  receipt(turn,offset=0) {
    const item=this.turns[turn-1];
    check(Number.isInteger(turn) && item?.observations,'Choose a receiptTurn from this chat.');
    const text=JSON.stringify(item.observations);
    check(Number.isInteger(offset) && offset>=0 && offset<text.length,'Use the next offset for this receipt.');
    const part=text.slice(offset,offset+12000);
    return {turn,offset,part,...(offset+part.length<text.length?{next:offset+part.length}:{})};
  }
  earlier(before) {
    check(Number.isInteger(before) && before>0 && before<=this.turns.length,'Use the before position from this chat.');
    return page(this.turns,before,16000);
  }
  context() {
    return {preferences:[...this.data.notes],...page(this.turns),state:this.scratch.slice()};
  }
}
module.exports={Store, Problem, check, Sessions, digest, scope, privateTurn};
