"""Compare paired spoken commands without emitting audio or invoking a control."""
from pathlib import Path
import os,json,re,subprocess as sp,time,wave

here=Path(__file__).resolve().parent
repo=here.parents[1]
out=repo/'.build/matrix/parallel'
root=out/'paired-speech'
root.mkdir(mode=0o700)

def guard():
    while True:
        if (out/'stop').exists() or any((Path.home()/'.pointdesk'/f).exists() for f in ('disabled','paused')):
            raise SystemExit('Paused')
        if os.getloadavg()[0]<12:break
        time.sleep(3)

def generate(where,text):
    guard()
    aiff=where.with_suffix('.aiff')
    wav=where.with_suffix('.wav')
    sp.run(['say','-v','Samantha','-r','185','-o',aiff,text],check=True)
    sp.run(['afconvert','-f','WAVE','-d','LEI16@16000','-c','1',aiff,wav],check=True)
    with wave.open(str(wav),'rb') as f:where.write_bytes(f.readframes(f.getnframes()))
    aiff.unlink()

def schedule():
    for i in range(100):
        value=80+(i%10)+(200 if i%20>=10 else 0)
        x=34+11*(i//20)
        a,b=(value,x) if i%2==(i//20)%2 else (x,value)
        for j,(verb,word) in enumerate([('set','to'),('fill','with')]):
            text=f'In Dispatch Lab, {verb} Boxes {word} {a}. {verb.title()} Units {word} {b}. Press Calculate.'
            yield dict(index=i*2+j,kind=verb,part='three' if value>100 else 'two',goal=[a,b],text=text)

guard()
tasks=list(schedule())
(root/'schedule.json').write_text(json.dumps(tasks))
decoder=root/'decode'
sp.run(['xcrun','swiftc','-parse-as-library','-swift-version','5',repo/'native/menu/Speech.swift',
        repo/'native/menu/Transcription.swift',here/'decode.swift','-o',decoder],check=True)
with (out/'phrasing.jsonl').open('x') as evidence:
    for start in range(0,len(tasks),10):
        directory=root/str(start)
        directory.mkdir()
        batch=tasks[start:start+10]
        for r in batch:
            generate(directory/(str(r['index'])+'.pcm'),r['text'])
        guard()
        sp.run([decoder,directory],check=True,timeout=150)
        for r in batch:
            actual=(directory/(str(r['index'])+'.txt')).read_text()
            values=[int(n)for n in re.findall('[0-9]+',actual)]
            r.update(verified=r['goal']==values,heard=values)
            evidence.write(json.dumps(r)+'\n')
        evidence.flush()
        print(start+len(batch),flush=True)
