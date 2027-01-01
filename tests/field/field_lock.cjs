// The Python MCP driver and this Node driver share the same test queue.
// Callers enqueue complete transactions, never individual keystrokes.
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {join}=require('node:path');

function writer(){
 const child=spawn('/usr/bin/python3',['-IB',join(__dirname,'field_lock.py')],{stdio:['pipe','pipe','inherit']});
 const replies=createInterface({input:child.stdout})[Symbol.asyncIterator]();
 let closed=false,tail=Promise.resolve();
 function stop(){closed=true;}
 child.on('exit',stop);child.on('error',stop);child.stdin.on('error',stop);
 function run(fn){
   const request=tail.then(async()=>{
     if(closed)throw Error('Fixture queue unavailable');
     child.stdin.write('begin\n');
     const {value,done}=await replies.next();
     if(done || !/^\d+$/.test(value))throw Error('Fixture queue disconnected');
     try{return await fn(Number(value));}
     finally{if(!closed)child.stdin.write('end\n');}
   });
   tail=request.catch(()=>{});
   return request;
 }
 return {run,async close(){await tail;child.stdin.end();}};
}
module.exports={writer};
