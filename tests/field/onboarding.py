"""Build offscreen isolated onboarding drivers against the installed resources."""
import os,sys,platform,tempfile,plistlib,shutil,subprocess as sp,concurrent.futures as cf
from pathlib import Path
src=Path(__file__).resolve().parent
repo=src.parents[1]
p=repo/'.build/matrix'
out=p/'parallel'
binary=out/'Onboard'
def compile_app():
    names='Access Pill Live LiveCard Speech Transcription Setup Marker ReplayBridge ReplayMedia ReplayTimeline'.split()
    sp.run(['xcrun','swiftc','-parse-as-library','-swift-version','5','-target',platform.machine()+'-apple-macosx14.0',
            *(repo/'native/menu'/(x+'.swift') for x in names),src/'onboarding.swift','-o',binary],check=True)

def run(job):
    label,preset,start,end=job
    root=out/label
    root.mkdir(mode=0o700)
    con=root/'Test.app/Contents'
    mac=con/'MacOS'
    mac.mkdir(parents=True)
    shutil.copy2(binary,mac/'Check')
    (con/'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleExecutable='Check',CFBundleName='Trial',CFBundlePackageType='APPL',CFBundleIdentifier='local.pointdesk.test.batch',LSBackgroundOnly=True)))
    res=con/'Resources'
    installed=Path.home()/'Applications/PointDesk.app/Contents/Resources'
    # No native control helper or personal profile in this test bundle.
    for x in ['live','setup']:shutil.copytree(installed/x,res/x)
    shutil.copy2(installed/'pointdesk.pyz',res/'pointdesk.pyz')
    for x in ['motion-red.jpg','motion-green.jpg','additional/motion.pcm']:shutil.copy2(p/x,root/Path(x).name)
    live=res/'live'
    (live/'worker.cjs').rename(live/'implementation.cjs')
    with tempfile.TemporaryDirectory(prefix='pd-test-',dir='/tmp') as home:
        (Path(home)/'.pointdesk').mkdir(mode=0o700)
        (live/'worker.cjs').write_text("""
        const cp=require('node:child_process'),spawn=cp.spawn;
        const dir=require('node:path').resolve(__dirname,'../../../..');
        const n=require('node:fs').readFileSync(dir+'/profile-index','utf8');
        if(!/^[0-9]+$/.test(n))throw Error('Bad test profile');
        cp.spawn=(bin,args,opts)=>{
          if(bin!=='/usr/bin/python3'||!args.includes('live-task'))throw Error('Unexpected helper');
          return spawn(bin,args,{...opts,env:{...process.env,HOME:'%s'}});
        };
        require('./implementation.cjs').main(dir+'/profile-'+n);
        """%home)
        with (out/(label+'.jsonl')).open('x') as f,(root/'err').open('x') as err:
            sp.run([mac/'Check',preset,home,str(start),str(end)],stdout=f,stderr=err,check=True,timeout=1800)
        amount=len((out/(label+'.jsonl')).read_text().splitlines())
        print(label,amount,flush=True)
        assert amount==end-start
if __name__=='__main__':
    if sys.argv[1]=='compile':compile_app()
    else:
        prefix=sys.argv[1]
        start,end=int(sys.argv[2]),int(sys.argv[3])
        assert prefix.isalnum() and 0<=start<end<=200
        with cf.ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(run,[(prefix+'-'+name,name,start,end) for name in ['nano','flash']]))
