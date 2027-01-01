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
window=name.startswith('window')
times=[round(1000*float(re.search(r'([\d.]+) audio '+k,log)[1])) for k in (['motion'] if window else ['motion','task'])]
end=float(re.search(r'([\d.]+) PASS',log)[1])
timeline=sorted((int(f.stem),f) for f in (root/'frames').glob('*.jpg'))
ms=[t[0] for t in timeline]
assert len(ms)>95 and max(ms)>end*1000-550
def at(x):return timeline[max(0,bisect.bisect_right(ms,x)-1)][1]
clip=out/(label+'.mp4')
mix=f'[1:a]adelay={times[0]}:all=1,apad[voice]' if window else f'[1:a]adelay={times[0]}:all=1[a];[2:a]adelay={times[1]}:all=1[b];[a][b]amix=inputs=2:normalize=0,apad[voice]'
opts=[ff,'-hide_banner','-loglevel','error','-y','-threads','2','-f','image2pipe','-framerate','10','-vcodec','mjpeg','-i','pipe:0','-i',root/'motion.wav','-i',root/'task.wav','-filter_complex',mix,'-map','0:v','-map','[voice]','-c:a','aac','-b:a','96k','-ar','44100','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-crf','16','-preset','veryfast','-shortest','-movflags','+faststart',clip]
if window:
 ix=opts.index(root/'task.wav')
 del opts[ix-1:ix+1]
with sp.Popen(opts,stdin=sp.PIPE) as enc:
 for ix in range(math.ceil(end*10)):
  enc.stdin.write(at(ix*100).read_bytes())
 enc.stdin.close()
 assert enc.wait(timeout=60)==0
for file in (['welcome','access','motion'] if window else ['welcome','access','motion','action','receipt']):
 shutil.copyfile(root/(file+'.png'),out/(label+'-'+file+'.png'))
shutil.copyfile(root/'replay.mp4',out/(label+'-replay.mp4'))
event='motion' if window else 'result'
shutil.copyfile(at(float(re.search(r'([\d.]+) '+event,log)[1])*1000+800),out/(label+'-result.jpg'))
(out/(label+'-events.txt')).write_text(log[re.search(r'[\d.]+ Your Mac',log).start():])
for file in [clip,root/'replay.mp4']:
 r=sp.run([ff,'-nostdin','-hide_banner','-xerror','-i',file,'-af','volumedetect','-f','null','-'],capture_output=True,check=True,text=True)
 assert 'Video:' in r.stderr and ('Audio:' in r.stderr)==(file==clip)
 for line in r.stderr.splitlines():
  if 'Duration:' in line or 'max_volume:' in line:print(line)
print('Recorded',len(ms),'timestamped UI frames. Longest frame interval',max(b-a for a,b in zip(ms,ms[1:])),'ms')
