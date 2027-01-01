"""Use answers from the isolated local LFM3 run as data, never as tool syntax.
Test adapter only. This is not a user-facing Codex or Gemini Voice session.
"""
from pathlib import Path
import json,subprocess as sp,re,sys,time,itertools,os
p=Path(__file__).resolve().parents[2]/'.build/matrix'
sys.path.insert(0,str(Path(__file__).resolve().parent))
from field_lock import writing
name=sys.argv[1] if len(sys.argv)>1 else 'mcp-delivery'
assert re.fullmatch('[a-zA-Z0-9_-]+',name)
previous=set()
for run in sys.argv[2:]:
 assert re.fullmatch('[a-zA-Z0-9_-]+',run)
 for line in (p/(run+'.jsonl')).read_text().splitlines():
  old=json.loads(line)
  previous.add((old['part'],old['index'],old['mode']))
root=Path((p/'mcp-target').read_text())
app='org.pointdesk.installer-sample.'+root.name
assert root.parent==p and (root/'ready').exists()
ids=itertools.count()
def safe():
 assert not (p/'parallel/stop').exists()
 assert not any((root/c).exists() for c in ['done','focus-lost'])
 assert not any((Path.home()/'.pointdesk'/kind).exists() for kind in ('disabled','paused'))
def rpc(method,**params):
 safe()
 key=next(ids)
 msg=dict(jsonrpc='2.0',method=method,params=params)
 if not method.startswith('notifications'):msg['id']=key
 server.stdin.write(json.dumps(msg)+'\n')
 server.stdin.flush()
 if not 'id' in msg:return
 while True:
  data=json.loads(server.stdout.readline())
  if data.get('id')==key:break
 assert 'result' in data
 result=data['result']
 if result.get('isError'):
  error=json.loads(result['content'][0]['text']).get('error','')
  if 'Another agent' in error:raise RuntimeError('Other agent')
  if 'mouse button' in error:raise RuntimeError('User mouse input')
  if 'modifier key' in error:raise RuntimeError('User modifier key')
  if 'No unique matching app or window' in error:raise RuntimeError('Target unavailable')
  if 'Secure keyboard' in error:raise RuntimeError('Secure keyboard input')
  raise RuntimeError('Unverified operation')
 if method=='tools/call':return json.loads(result['content'][0]['text'])
 return result
def run(action,**kw):
 return rpc('tools/call',name='workspace_inspect' if action in ['windows','controls'] else 'workspace_action',
            arguments=dict(action=action,app=app,**kw))
def receipt():
 r=root/'receipt.json'
 return json.loads(r.read_text()) if r.is_file() else {'count':0}
def inputs(answer,case):
 # Only previously checked integer pairs from the sealed test schedule can reach these controls.
 text=answer['reply'].strip()
 a,b=case['a'],case['b']
 if answer['mode']=='typed':
  m=re.fullmatch(r'(\d+)\.?',text.replace(',',''))
  if m and int(m[1])==a*b:return int(m[1]),2
 elif answer['mode']=='voice':
  numbers=[int(t) for t in re.findall(r'\d+',text)]
  if numbers==[a,b]:return numbers
 else:
  expected='red' if case['red'] else 'green'
  if text.lower().rstrip('.!')==expected:return {'red':1,'green':2}[expected],a
 return None
def deliver(a,b,entry):
 assert 0<a<=10000 and 0<b<=10000
 before=receipt()
 windows=run('windows')['windows']
 assert len(windows)==1 and windows[0]['title']=='Delivery Bench','missing isolated window'
 w=windows[0]['id']
 raw=run('controls',window=w)
 assert not raw.get('truncated')
 c=raw['controls']
 for label in ['Boxes','Units','Calculate']:assert sum(row['label']==label for row in c)==1
 for label,val in zip(['Boxes','Units'],[a,b]):
  run('set_text',window=w,label=label,text=str(val));entry['actions']+=1
 run('press',window=w,label='Calculate');entry['actions']+=1
 r=receipt()
 assert r['count']==before['count']+1 and not r['active'] and r['a']==str(a) and r['b']==str(b) and r['product']==a*b
 entry.update(verified=True,receipt=r['count'],product=r['product'])
safe()
with sp.Popen(['/usr/bin/python3','-I',root/'bin/pointdesk.pyz','--workspace'],stdin=sp.PIPE,stdout=sp.PIPE,text=True) as server:
 try:
  hello=rpc('initialize',protocolVersion='2025-06-18',capabilities={},clientInfo={'name':'Delivery Bench','version':'1'})
  rpc('notifications/initialized')
  names=[t['name'] for t in rpc('tools/list')['tools']]
  assert {'workspace_inspect','workspace_action'}<=set(names)
  print('Packaged MCP',hello['serverInfo']['version'],'discovery',len(names),flush=True)
  with (p/(name+'.jsonl')).open('x') as out:
   for part in ['development','extra','blind','additional']:
    if not (p/('lfm-'+part+'.jsonl')).exists():continue
    cases=json.loads((p/part/'cases.json').read_text())
    for line in (p/('lfm-'+part+'.jsonl')).read_text().splitlines():
     safe()
     result=json.loads(line)
     idx=result['index']
     key=(part,idx,result['mode'])
     if key in previous:continue
     while os.getloadavg()[0]>2*os.cpu_count():
      safe()
      time.sleep(2)
     previous.add(key)
     pair=inputs(result,cases[idx])
     record=dict(part=part,index=idx,mode=result['mode'],verified=False,actions=0)
     if pair is None: record['error']='model answer mismatch'
     else:
      with writing() as elapsed:
       safe()
       record.update(waitOtherMs=elapsed,writeStart=time.time_ns()//1000000)
       try:deliver(*pair,record)
       except RuntimeError as err:record['error']=str(err)
       finally:record['writeEnd']=time.time_ns()//1000000
     out.write(json.dumps(record)+'\n');out.flush()
     if record.get('error') in ('Unverified operation','Secure keyboard input','Target unavailable'):raise RuntimeError('Stopped without repeating input')
    print('Completed',part,receipt()['count'],flush=True)
 finally:
  server.stdin.close()
  server.wait(timeout=10)
