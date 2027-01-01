// Follow the existing local timings toggle. Never serialize model/user text,
// screenshots, URLs, arguments, credentials, window names or error messages.
const fs=require('node:fs'),path=require('node:path');
const {randomBytes}=require('node:crypto');
function trace(root,id,source) {
  const folder=path.join(root,'..','timings'),file=path.join(folder,'voice.jsonl');
  const start=performance.now(),trace_id=id.replaceAll('-','');
  return (stage,operation,code,counts={})=>{
    try{
      if(!fs.existsSync(path.join(folder,'enabled')))return;
      const dir=fs.lstatSync(folder);
      if(!dir.isDirectory()||dir.uid!==process.getuid()||(dir.mode&0o077))return;
      if(fs.existsSync(file)&&fs.lstatSync(file).size>1024*1024)fs.renameSync(file,file+'.1');
      const fd=fs.openSync(file,fs.constants.O_NOFOLLOW|fs.constants.O_CREAT|fs.constants.O_WRONLY|fs.constants.O_APPEND,0o600);
      try{
        const st=fs.fstatSync(fd);
        if(!st.isFile()||st.uid!==process.getuid()||(st.mode&0o077))return;
        fs.writeSync(fd,JSON.stringify({eval_id:'pointdesk',trace_id,span_id:randomBytes(8).toString('hex'),
          at:new Date().toISOString(),ms:Math.round(performance.now()-start),source:source==='voice'?'voice':'typed',
          stage,operation,code,turns:counts.turns,tools:counts.tools,round:counts.round})+'\n');
      } finally{fs.closeSync(fd);}
    }catch{} // Logging must never affect delivery.
  };
}
module.exports={trace};
