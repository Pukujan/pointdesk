"""Read only generated commands. Measure on-device alternatives, never rewrite a live number."""
from pathlib import Path
import subprocess as sp, wave, time, json, re, os
repo=Path(__file__).resolve().parents[2]
p=repo/'.build/matrix'
s=p/'additional'
out=p/'parallel/number-alternatives'
out.mkdir(mode=0o700)
def safe():
    if (p/'parallel/stop').exists() or any((Path.home()/'.pointdesk'/k).exists() for k in ('disabled','paused')):
        raise SystemExit('Paused')
def numbers(text):
    return [int(x) for x in re.findall('[0-9]+',text)]
def generate(i,text):
    tmp=out/'spoken.aiff'
    wav=out/'spoken.wav'
    sp.run(['say','-v','Samantha','-r','185','-o',tmp,text],check=True)
    sp.run(['afconvert','-f','WAVE','-d','LEI16@16000','-c','1',tmp,wav],check=True)
    with wave.open(str(wav),'rb')as w:(out/(str(i)+'.pcm')).write_bytes(w.readframes(w.getnframes()))
    tmp.unlink();wav.unlink()

safe()
rows=json.loads((s/'cases.json').read_text())
tests=[]
for r in rows:
    i=r['index']
    tests.append(dict(index=i,kind='original',goal=[r['a'],r['b']],first=numbers((s/(str(i)+'.txt')).read_text())))
    (out/(str(i)+'.pcm')).write_bytes((s/(str(i)+'.pcm')).read_bytes())
# Fresh contrasts include legitimate 280s, values from 80 to 89 and varied field ordering.
for i in range(40):
    v=80+(i%10)+(200 if i%20>=10 else 0)
    a,b=(v,54) if i<20 else (54,v)
    tests.append(dict(index=i+len(rows),kind='three-digit' if v>100 else 'two-digit',goal=[a,b]))
(out/'schedule.json').write_text(json.dumps(tests))
source=(repo/'native/menu/Transcription.swift').read_text()
assert source.count('preset:.transcription)')==1
source=source.replace('preset:.transcription)','preset:.transcriptionWithAlternatives)')
source=source.replace('transcript += String(result.text.characters)','''let choices = [String(result.text.characters)]+result.alternatives.map{String($0.characters)}
                transcript += String(decoding:try JSONEncoder().encode(choices),as:UTF8.self)+"\\n"''')
(out/'Alternatives.swift').write_text(source)
decoder=Path(__file__).with_name('decode.swift').read_text()
decoder=decoder.replace('      let wav=', '''      let home=FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".pointdesk")
      for name in ["disabled","paused"] {
        if FileManager.default.fileExists(atPath:home.appendingPathComponent(name).path){exit(4)}
      }
      let wav=''')
(out/'Decode.swift').write_text(decoder)
for job in tests[len(rows):]:
    safe()
    a,b=job['goal']
    generate(job['index'],'In Dispatch Lab, set Boxes to %d. Set Units to %d. Press Calculate.'%(a,b))
safe()
sp.run(['xcrun','swiftc','-parse-as-library','-swift-version','5',repo/'native/menu/Speech.swift',out/'Alternatives.swift',out/'Decode.swift','-o',out/'decode'],check=True)
safe()
sp.run([out/'decode',out],check=True,timeout=600)
with (p/'parallel/asr.jsonl').open('x') as f:
    for t in tests:
        chunks=[json.loads(l)for l in (out/(str(t['index'])+'.txt')).read_text().splitlines() if l.strip()]
        # Distinct text alternatives often differ only in capitalization.
        # Collapse equivalent readings before combining later segments.
        options={()}
        top=[]
        for chunk in chunks:
            top.extend(numbers(chunk[0]))
            options={a+tuple(numbers(b)) for a in options for b in chunk}
        assert options
        f.write(json.dumps(dict(**t,verified=top==t['goal'],top=top,possible=tuple(t['goal']) in options,
                        ambiguous=len(options)>1,candidates=len(options)))+'\n')
