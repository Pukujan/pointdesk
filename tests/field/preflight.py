"""Read-only checks of disposable targets. No screen or other app contents."""
from pathlib import Path
import json,subprocess,sys,uuid
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent))
from mac_targets import endpoint
import os
p=here.parents[1]/'.build/matrix'
def check(kind,title):
 root=Path((p/kind).read_text())
 assert __debug__ and root.parent==p and str(uuid.UUID(root.name))==root.name
 assert (root/'ready').exists() and not any((root/f).exists() for f in ('done','focus-lost'))
 assert not any((Path.home()/'.pointdesk'/f).exists() for f in ('paused','disabled'))
 app='org.pointdesk.installer-sample.'+root.name
 with endpoint(root/'bin/pointdesk.pyz',root,os.environ.copy()) as call:
  info=call('workspace_inspect',app=app,action='windows')['windows']
  print(title,len(info),'windows')
  assert len(info)==1 and info[0]['title']==title
  listing=call('workspace_inspect',app=app,window=info[0]['id'],action='controls')
  assert not listing.get('truncated')
  assert all(sum(item['label']==label for item in listing['controls'])==1 for label in ('Boxes','Units','Calculate'))
  receipt=root/'receipt.json'
  if receipt.exists():
   state=json.loads(receipt.read_text())
   assert not state['active'] and state['product']==int(state['a'])*int(state['b'])
   print('Receipt',state['count'])
if __name__=='__main__':
 for name in sys.argv[1:]:check(name,{'target':'Dispatch Lab','mcp-target':'Delivery Bench'}[name])
