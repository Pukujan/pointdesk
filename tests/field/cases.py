import json,subprocess as sp,os,sys,wave,hashlib
import random
from pathlib import Path
r=Path(__file__).resolve().parents[2]/".build/matrix"
part=sys.argv[1]
assert part in ('extra','additional','development','blind','sealed')
r.mkdir(mode=0o700,parents=True,exist_ok=True)
f=r/(part+'.json')
if part=='extra':
 rng=random.Random(612731)
 cases=[dict(a=a,b=b,style=3,color=rng.randrange(2),order=rng.randrange(2))
        for a,b in (rng.sample(range(21,95),2) for _ in range(18))]
else:
 if not f.exists():
  with f.open('xb') as target:
   target.write((Path(__file__).resolve().parent/'schedules'/f.name).read_bytes())
 assert hashlib.sha256(f.read_bytes()).hexdigest()=={
  'development':'efd6ac067f4dca1c5cd13ba0b8d6b0f0a0efed19429d8358a38fd13e4169aed0',
  'blind':'47a4e6de3cc4eb13d63d5a56a838ed7673bf8058191bd895403eb0ace829d162',
  'sealed':'33565ed475e779c77248e45e12bce9f26285917c1b08cbaafcea5df2f331048d',
  'additional':'f6690fffa51e0d97378156d749f37fef38dcb242034294eac2bddb8f26ac484a'
 }[part]
 cases=json.loads(f.read_text())
out=r/part;out.mkdir(exist_ok=True)
rows=[]
for n,case in enumerate(cases):
 for flip in (False,True):
  a,b=case['a'],case['b']
  if flip:
   if n%2==0:a,b=b,a
   else:a+=1
  k=case['style']
  text=['In Dispatch Lab, set Boxes to %d and Units to %d then press Calculate.',
        'In Dispatch Lab, fill Boxes with %d and Units with %d then press Calculate.',
        'In Dispatch Lab, set Boxes to %d, set Units to %d and click Calculate.',
        'In Dispatch Lab, set Boxes to %d. Set Units to %d. Press Calculate.'][k]%(a,b)
  rows.append(dict(a=a,b=b,text=text,red=bool(case['color'])!=flip,reverse=bool(case['order'])!=flip,index=len(rows)))
(out/'cases.json').write_text(json.dumps(rows))
def say(id,word):
 dest=out/str(id)
 if dest.with_suffix('.pcm').is_file():return
 sp.run(['say','-v','Samantha','-r','185','-o',dest.with_suffix('.aiff'),word],check=True)
 sp.run(['afconvert','-f','WAVE','-d','LEI16@16000','-c','1',dest.with_suffix('.aiff'),dest.with_suffix('.wav')],check=True)
 dest.with_suffix('.aiff').unlink()
 with wave.open(str(dest.with_suffix('.wav')),'rb') as w:
  dest.with_suffix('.pcm').write_bytes(w.readframes(w.getnframes()))
for row in rows:say(row['index'],row['text'])
for kind,text in [('screen','What color is on my screen? Reply with one word.'),('mark','What color did I circle? Reply with one word.'),('motion','What changed in the video? Name the first and last colors in order.'),('add','Open calculator and add fifteen thousand plus five thousand.'),('stop','Stop.')]:
 say(kind,text)
print('Generated',len(rows),'paired inputs')
