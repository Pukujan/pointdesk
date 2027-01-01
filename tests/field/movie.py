"""Encode the recorded offscreen windows and align their generated speech tracks."""
from pathlib import Path
import bisect, re, shutil, subprocess as sp, math,sys,os,plistlib
p=Path(__file__).resolve().parents[2]/'.build/matrix'
ff=shutil.which(os.environ.get('POINTDESK_FFMPEG','ffmpeg'))
if not ff:raise SystemExit('Set POINTDESK_FFMPEG to an installed FFmpeg executable.')
name,label=sys.argv[1:3]
root=p/name
version=plistlib.loads((root/'Voice Test.app/Contents/Info.plist').read_bytes())['CFBundleShortVersionString']
assert re.fullmatch(r'\d+\.\d+\.\d+',version)
out=Path.home()/'development/pointdesk'/('PointDesk-'+version)
out.mkdir(mode=0o700,parents=True,exist_ok=True)
log=(p/(name+'.log')).read_text()
assert ' PASS' in log and 'FAILED' not in log
window=' audio task' not in log
tracks=['motion'] if window else ['motion','task']
if ' audio recall' in log: tracks.append('recall')
times=[round(1000*float(re.search(r'([\d.]+) audio '+k,log)[1])) for k in tracks]
end=float(re.search(r'([\d.]+) PASS',log)[1])
timeline=sorted((int(f.stem),f) for f in (root/'frames').glob('*.jpg'))
ms=[t[0] for t in timeline]
assert len(ms)>95 and max(ms)>end*1000-550
def colors(file):
 # The sample is an opaque red or green square on white. Check both what
 # the encoder recorded and what the model actually received, in order.
 raw=sp.check_output([ff,'-loglevel','error','-nostdin','-i',file,'-vf','scale=48:27',
                       '-f','rawvideo','-pix_fmt','rgb24','pipe:1'])
 w=48*27*3
 assert len(raw)%w==0 and raw
 for pos in range(0,len(raw),w):
  frame=raw[pos:pos+w]
  d=sum(frame[0::3])-sum(frame[1::3])
  if abs(d)>10000:yield 'red' if d>0 else 'green'
def transitions(sequence):
 seen=[]
 for v in sequence:
  if not seen or seen[-1]!=v:seen.append(v)
 return seen
sent=sorted(root.glob('sent-*.jpg'))
if name.startswith('windowFlow'):
 for track,evidence in [('encoded video',colors(root/'replay.mp4')),
                         ('model images',(c for f in sent for c in colors(f)))]:
  change=transitions(evidence)
  print(track,change,flush=True)
  assert change==['red','green'],track
def at(x):return timeline[max(0,bisect.bisect_right(ms,x)-1)][1]
clip=out/(label+'.mp4')
mix=''.join(f'[{i+1}:a]adelay={t}:all=1[a{i}];' for i,t in enumerate(times))
mix+=''.join(f'[a{i}]' for i in range(len(times)))+f'amix=inputs={len(times)}:normalize=0,apad[voice]'
opts=[ff,'-hide_banner','-loglevel','error','-y','-threads','2','-f','image2pipe','-framerate','10','-vcodec','mjpeg','-i','pipe:0','-i',root/'motion.wav','-i',root/'task.wav','-filter_complex',mix,'-map','0:v','-map','[voice]','-c:a','aac','-b:a','96k','-ar','44100','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-crf','16','-preset','veryfast','-shortest','-movflags','+faststart',clip]
ix=opts.index('-filter_complex')
opts[ix-4:ix]=[arg for track in tracks for arg in ('-i',root/(track+'.wav'))]
with sp.Popen(opts,stdin=sp.PIPE) as enc:
 for ix in range(math.ceil(end*10)):
  enc.stdin.write(at(ix*100).read_bytes())
 enc.stdin.close()
 assert enc.wait(timeout=60)==0
for file in (['welcome','access','motion'] if window else ['welcome','access','motion','action','receipt']):
 shutil.copyfile(root/(file+'.png'),out/(label+'-'+file+'.png'))
shutil.copyfile(root/'replay.mp4',out/(label+'-replay.mp4'))
if 'recall' in tracks:shutil.copyfile(root/'recall.png',out/(label+'-recall.png'))
event='motion' if window else 'result'
shutil.copyfile(at(float(re.search(r'([\d.]+) '+event,log)[1])*1000+800),out/(label+'-result.jpg'))
(out/(label+'-events.txt')).write_text(log[re.search(r'[\d.]+ Your Mac',log).start():])
for file in [clip,root/'replay.mp4']:
 r=sp.run([ff,'-nostdin','-hide_banner','-xerror','-i',file,'-af','volumedetect','-f','null','-'],capture_output=True,check=True,text=True)
 assert 'Video:' in r.stderr and ('Audio:' in r.stderr)==(file==clip)
 for line in r.stderr.splitlines():
  if 'Duration:' in line or 'max_volume:' in line:print(line)
print('Recorded',len(ms),'timestamped UI frames. Longest frame interval',max(b-a for a,b in zip(ms,ms[1:])),'ms')
