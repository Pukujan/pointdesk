"""Close the welcome window and perform a cold launch with an isolated app identity."""
from pathlib import Path
import json,os,platform,plistlib,shutil,subprocess as sp,tempfile,time,uuid,sys

here=Path(__file__).resolve().parent
repo=here.parents[1]
out=repo/'.build/matrix/parallel'
def safe():
    if (out/'stop').exists() or any((Path.home()/'.pointdesk'/f).exists() for f in ('disabled','paused')):
        raise SystemExit('Paused')

def run(tmp,n):
    content=tmp/'Trial.app/Contents'
    mac=content/'MacOS'
    mac.mkdir(parents=True)
    binary=mac/'Trial'
    identity='local.pointdesk.test.reopen.'+str(uuid.uuid4())
    (content/'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleExecutable='Trial',CFBundleName='Trial',
        CFBundlePackageType='APPL',CFBundleIdentifier=identity,LSBackgroundOnly=True)))
    names='Access Pill Live LiveCard Speech Transcription Setup Marker ReplayBridge ReplayMedia ReplayTimeline'.split()
    sp.run(['xcrun','swiftc','-parse-as-library','-swift-version','5','-target',platform.machine()+'-apple-macosx14.0',
            *(repo/'native/menu'/(x+'.swift') for x in names),here/'reopen.swift','-o',binary],check=True)
    installed=Path.home()/'Applications/PointDesk.app/Contents/Resources'
    for x in ['live','setup']:shutil.copytree(installed/x,content/'Resources'/x)
    live=content/'Resources/live'
    (live/'worker.cjs').rename(live/'implementation.cjs')
    (live/'worker.cjs').write_text("""
    const dir=require('node:path').resolve(__dirname,'../../../..');
    const disabled=async()=>{
       require('node:fs').writeFileSync(dir+'/unexpected','blocked');
       throw Error('Only invalid URLs are expected.');
    };
    globalThis.fetch=disabled;
    require('./models.cjs').generate=disabled;
    require('./oauth.cjs').connect=disabled;
    require('./implementation.cjs').main(dir+'/empty');
    """)
    with (out/('reopen.jsonl' if n==100 else 'reopen-smoke.jsonl')).open('x') as f:
        for i in range(n):
            safe()
            while os.getloadavg()[0]>12:
                time.sleep(2);safe()
            row=dict(index=i,started=time.time_ns()//1000000,verified=False)
            try:
                for phase in ['launch','check']:
                    safe()
                    sp.run([binary,phase],cwd=tmp,timeout=35,check=True)
                    assert not (tmp/'unexpected').exists() and not any((tmp/'empty').iterdir())
                    row[phase]=True
                row['verified']=True
            finally:
                row['ended']=time.time_ns()//1000000
                f.write(json.dumps(row)+'\n');f.flush()
            if (i+1)%20==0:print(i+1,flush=True)

if __name__=='__main__':
    assert __debug__
    safe()
    with tempfile.TemporaryDirectory(prefix='pd-reopen-',dir='/tmp') as folder:
        run(Path(folder).resolve(),1 if '--smoke' in sys.argv else 100)
