"""Reconcile parallel trials against the frozen operands and the independent receipts.
The artifacts contain only synthetic data, no live user or provider output.
"""
from collections import Counter,defaultdict
from pathlib import Path
from statistics import median
import csv,json,re,os,hashlib,math

repo=Path(__file__).resolve().parents[2]
base=repo/'.build/matrix'
runs=base/'parallel'
dest=Path.home()/'development/pointdesk/PointDesk-0.6.2'
keys=('nano','flash')
names=dict(nano='Mistral Nano',flash='DeepSeek Flash')
def load(path):
    if not path.exists():return []
    rows=[json.loads(l) for l in path.read_text().splitlines(keepends=True) if l.endswith('\n')]
    for r in rows:r['log']=path.stem
    return rows
def read(*labels):
    return [r for x in labels for r in load(base/(x+'.jsonl'))]
def series(name):return load(runs/(name+'.jsonl'))
def distinct(items,key):
    values=list(map(key,items))
    assert len(values)==len(set(values)),'Duplicate trial keys'
    return items
def ok(row):
    return bool(row.get('verified')) and row.get('visual',True)
def score(rows):
    return sum(map(ok,rows))
def mode(row):
    return (row['preset'],row['input'],row['view'])
def total_ms(rows,key):
    samples=sorted(r[key] for r in rows if key in r)
    return tuple(round(x/1000,2) for x in (median(samples),samples[math.ceil(.95*len(samples))-1])) if samples else (0,0)
def reason(row):
    if ok(row):return 'pass'
    if row.get('verified'):return 'visual answer'
    if row.get('failure'):return row['failure']
    if row.get('log') in ('asr','phrasing'):return 'numeric transcript mismatch'
    if row.get('log')=='lfm-additional':return 'model answer mismatch'
    if row.get('log')=='remaining-background' and row['index']==168:return 'input outcome unknown'
    if row.get('log')=='remaining-minimized' and row['index']==171:return 'receipt unverified'
    e=row.get('error','').lower()
    if e=='review mismatch':return 'wrong or missing plan'
    if 'mouse button' in e or 'modifier' in e or 'user mouse' in e:return 'input guard'
    if 'other agent' in e or 'another agent' in e:return 'other agent'
    if 'window' in e or 'target unavailable' in e:return 'target unavailable'
    if 'time' in e:return 'timeout'
    if 'connect' in e:return 'interrupted after generation' if row.get('calls',0)==row.get('completed',-1) else 'connection'
    if 'plan rejected' in e:return 'plan rejected'
    if e=='assertionerror' and row['log'].startswith('forms-') and row['index']==20:return 'checkpoint before input'
    if e=='assertionerror' and row['log'].startswith('routed-'):return 'Chrome activation'
    if 'model answer mismatch' in e:return 'model answer mismatch'
    return 'unverified'

def data():
    manifest=base/'additional.json'
    assert hashlib.sha256(manifest.read_bytes()).hexdigest()=='f6690fffa51e0d97378156d749f37fef38dcb242034294eac2bddb8f26ac484a'
    cases=json.loads((base/'additional/cases.json').read_text())
    original=json.loads(manifest.read_text())
    assert len(cases)==2*len(original)==106
    for i,case in enumerate(cases):
        v=original[i//2]
        a,b=v['a'],v['b']
        if i%4==1:a,b=b,a
        if i%4==3:a+=1
        assert (a,b,bool(v['color'])^(i%2==1),bool(v['order'])^(i%2==1)) == (case['a'],case['b'],case['red'],case['reverse'])
    quick=distinct(read('parallel-quick','parallel-tail','parallel-rest','parallel-end','parallel-last','parallel-final'),lambda r:r['index'])
    receipts=set()
    for row in quick:
        idx=row['index']
        assert idx in range(1696) and row['idx']==idx//16 and row['pair']==idx//32
        assert mode(row)==(keys[idx%2],('typed','voice')[(idx//2)%2],('none','screen','motion','mark')[(idx//4)%4])
        if row.get('verified'):
            c=cases[row['idx']]
            assert row['product']==c['a']*c['b'] and row['actions']==3
            assert row['receipt'] not in receipts
            receipts.add(row['receipt'])
            if row['view']!='none':assert 'visual' in row
        if row.get('visual'):assert row['images']==(4 if row['view']=='motion' else 1)
    gaps=sorted(set(range(1,max(receipts,default=0)+1))-receipts)
    transcripts={c['index']:[int(n)for n in re.findall('[0-9]+',(base/'additional'/(str(c['index'])+'.txt')).read_text())] for c in cases}
    asr=distinct(series('asr'),lambda r:r['index'])
    for entry in asr:
        chunks=(runs/'number-alternatives'/(str(entry['index'])+'.txt')).read_text().splitlines()
        options={()}
        top=()
        for line in filter(str.strip,chunks):
            choices=[tuple(map(int,re.findall('[0-9]+',v))) for v in json.loads(line)]
            options={a+b for a in options for b in choices}
            top+=choices[0]
        assert list(top)==entry['top'] and (tuple(entry['goal']) in options)==entry['possible']
        assert (len(options)>1)==entry['ambiguous'] and entry['verified']==(entry['top']==entry['goal'])
    phrasing=distinct(series('phrasing'),lambda r:r['index'])
    for entry in phrasing:
        i=entry['index']
        assert entry['kind']==['set','fill'][i%2] and i in range(200)
        expected=list(map(int,re.findall('[0-9]+',entry['text'])))
        text=(runs/'paired-speech'/str(i//10*10)/(str(i)+'.txt')).read_text()
        heard=list(map(int,re.findall('[0-9]+',text)))
        assert expected==entry['goal'] and heard==entry['heard']
        assert (heard==expected)==entry['verified']
        if i%2:
            assert entry['goal']==phrasing[i-1]['goal']
    voice_problems=[]
    for r in quick:
        if r['input']!='voice' or r.get('error')!='review mismatch':continue
        i=r['idx']
        nums=transcripts[i]
        if nums!=[cases[i]['a'],cases[i]['b']] and len(nums)==2 and r.get('plan')==[
                ['set','Boxes',str(nums[0])],['set','Units',str(nums[1])],['press','Calculate']]:
            voice_problems.append(i)
    by=defaultdict(list)
    for row in quick:by[(*mode(row),row['pair'])].append(row)
    pairs=[]
    for key,group in by.items():
        if len(group)!=2:continue
        a,b=sorted(group,key=lambda x:x['idx'])
        swap=key[-1]%2==0
        relation='swap' if swap else 'increment'
        passed=ok(a) and ok(b)
        if passed:assert b['product']-a['product']==(0 if swap else cases[a['idx']]['b'])
        pairs.append(dict(preset=key[0],input=key[1],view=key[2],relation=relation,verified=passed))
    setup=distinct([r for k in keys for r in series('setup-'+k)],lambda r:(r['preset'],r['index']))
    sessions=distinct(read('parallel-sessions'),lambda r:(r['preset'],r['id']))
    for r in sessions:
        if r['verified']:assert r['late']==0 and r['interrupted'] and r['recalled'] and r['received']==2
    for r in setup:
        if r['verified']:assert all(r[k] for k in ('connection','onboarding','listening','transcribed','ordered','typed','released'))
    controls={k:series('component-'+k) for k in ('access','pill','marker','speech','setup')}
    lfm=distinct(read('lfm-additional'),lambda r:(r['index'],r['mode']))
    oldmcp=read('mcp-delivery')
    mcp=read('parallel-mcp','parallel-local','parallel-delivery','parallel-delivery2','parallel-delivery3')
    distinct(oldmcp+mcp,lambda r:(r['part'],r['index'],r['mode']))
    new=[r for r in mcp if r['part']=='additional']
    prior=[r for r in mcp if r['part']!='additional']
    for r in mcp:
        if r['verified']:assert r['actions']==3 and r.get('receipt',0)>0
    plans=distinct(series('browser-plans')+series('quoted-plans'),lambda r:r['index'])
    lookup={r['index']:r for r in plans}
    batches=['browser','forms','routed','remaining']+['remaining'+str(n) for n in range(2,21)]
    forms=distinct([r for name in batches for k in ('background','minimized') for r in series(name+'-'+k)],lambda r:r['index'])
    for r in forms:
        plan=lookup[r['index']]
        assert all(r[k]==plan[k] for k in ('preset','mode','code','planned'))
        if not r['planned']:assert r['actions']==0
        if r['verified']:
            assert plan['steps']==['Draft',r['code'],'Store sample'] and r['actions']==2
            assert r['mode']==('background' if r['code'].startswith('Copper-') else 'minimized')
    intervals=[]
    incomplete=0
    for group in (quick,mcp,forms):
        for r in group:
            for w in r.get('writes',[r]):
                if 'writeStart' in w and 'writeEnd' in w:
                    assert w['writeStart']<=w['writeEnd']
                    intervals.append((w['writeStart'],w['writeEnd']))
                elif 'writeStart' in w:incomplete+=1
    intervals.sort()
    overlaps=sum(a[1]>b[0] for a,b in zip(intervals,intervals[1:]))
    return dict(quick=quick,setup=setup,pairs=pairs,sessions=sessions,controls=controls,asr=asr,phrasing=phrasing,
                new=new,prior=prior,lfm=lfm,plans=plans,forms=forms,gaps=gaps,cases=cases,
                voice_problems=voice_problems,intervals=intervals,overlaps=overlaps,incomplete=incomplete)

def save_csv(rows,filename='Parallel-trials.csv'):
    path=dest/filename
    fields='log index preset input view mode part kind receipt product images calls completed actions localPosts started ended ms queueMs verdict'.split()
    with path.with_suffix('.tmp').open('w',newline='') as f:
        writer=csv.DictWriter(f,fields)
        writer.writeheader()
        for row in rows:
            clipped={k:row[k] for k in fields if k in row}
            clipped.setdefault('index',row.get('id',''))
            clipped['verdict']=reason(row)
            writer.writerow(clipped)
    path.with_suffix('.tmp').replace(path)

if __name__=='__main__':
    assert __debug__
    d=data()
    for k in ('quick','pairs','sessions','setup','lfm','prior','new','forms'):
        group=d[k]
        print(k,score(group),len(group),Counter(reason(r) for r in group if reason(r)!='pass'))
    print('Unmatched receipt numbers',d['gaps'],'overlap',d['overlaps'],'timed',len(d['intervals']),'incomplete',d['incomplete'])
