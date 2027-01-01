"""Local model-only checks. Synthetic speech and pictures. No desktop sampling."""
from pathlib import Path
import json,sys,os,time
r=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(r/'pointdesk'))
from omni import Omni
from PIL import Image
p=r/'.build/matrix'
cases=p/sys.argv[1]
def check():
 if (p/'parallel/stop').exists() or any((Path.home()/'.pointdesk'/kind).exists() for kind in ('disabled','paused')):
  raise SystemExit('Paused')
check()
model=Omni()
out=p/('lfm-'+sys.argv[1]+'.jsonl')
with out.open('x') as f:
 for row in json.loads((cases/'cases.json').read_text()):
  for kind in ('typed','voice','visual'):
   check()
   start=time.monotonic()
   if kind=='typed':
    q='What is %d times %d? Reply with just the integer.'%(row['a'],row['b'])
    answer=model.infer('Answer briefly.',q,limit=18)
    ok=str(row['a']*row['b']) in answer.replace(',','')
   elif kind=='voice':
    answer=model.hear((cases/(str(row['index'])+'.pcm')).read_bytes())
    ok=all(str(row[k]) in answer for k in ['a','b'])
   else:
    color='red' if row['red'] else 'green'
    answer=model.infer('Answer with one single color word.','What color is the image?',images=[Image.open(p/(color+'.jpg'))],limit=16)
    ok=color in answer.lower()
   f.write(json.dumps(dict(index=row['index'],mode=kind,verified=ok,reply=answer[:110],seconds=round(time.monotonic()-start,2)))+'\n');f.flush()
