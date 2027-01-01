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
const privateTurn = text => /\b(type|paste|dictate|enter text|write|fill|password|secret|api[\s_-]?key|bearer|token|passcode|otp|pin code|credit card|private key)\b|sk-[a-z0-9_-]{10,}|octo_(?:tmp|vault|live)_/i.test(text);
class Sessions {
  constructor(store, profile) {
    this.store = store;
    this.key = 'sessions-'+scope(profile);
    this.data = store.read(this.key,{chats:[],notes:[]});
    this.scratch = [];
  }
  get active() { return this.data.chats.find(c=>c.id===this.data.current); }
  save() { this.store.write(this.key, this.data); }
  summary() {
    return {current:this.active?.id, chats:this.data.chats.map(({id,title,time})=>({id,title,time})),
            notes:this.data.notes};
  }
  select(id) {
    check(!id || this.data.chats.some(c=>c.id===id),'Choose a session from this connection.');
    this.data.current = id || null; this.scratch = []; this.save();
    return this.active?.turns.at(-1);
  }
  delete(id) {
    this.data.chats=this.data.chats.filter(c=>c.id!==id);
    if (this.data.current===id) this.select(null);
    else this.save();
  }
  record(user, answer, {visual=false, input=false}={}) {
    if (input || visual || privateTurn(user) || privateTurn(answer)) return;
    let chat = this.active;
    if (!chat) {
      this.data.current = randomUUID();
      chat = {id:this.data.current, title:user.slice(0,70), turns:[]};
    }
    chat.turns.push({user:user.slice(0,1600), answer:answer.slice(0,3600)});
    chat.turns = chat.turns.slice(-50);
    chat.time = Date.now();
    this.data.chats = [chat,...this.data.chats.filter(c=>c.id!==chat.id)].slice(0,50);
    this.save();
  }
  remember(user) {
    const m = user.match(/^(remember(?: that)?|forget)(?:\s+)(.+?)[.!?]*$/i);
    if (!m) return null;
    const note = m[2].trim();
    check(note.length > 0 && note.length <= 360, 'Use a short note.');
    const notes = this.data.notes;
    const index = notes.findIndex(t=>t.toLowerCase()===note.toLowerCase());
    if (m[1].toLowerCase()==='forget') {
      if (index < 0) return 'I couldn’t find that exact memory. You can remove it in Sessions.';
      notes.splice(index,1); this.save(); return 'Removed that memory.';
    }
    check(!privateTurn(note), 'I skipped saving potentially private text.');
    if (index<0) {
      check(notes.length < 30,'Remove a saved note before adding another.');
      notes.push(note); this.save();
    }
    return 'I’ll remember that for this connection.';
  }
  context() {
    return {preferences:this.data.notes, recent:this.active?.turns.slice(-6) || [], state:this.scratch.slice(-4)};
  }
}
module.exports={Store, Problem, check, Sessions, digest, scope, privateTurn};
