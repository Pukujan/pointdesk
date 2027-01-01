"""Exercise short-lived AppKit components with no user UI, accounts or settings."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import subprocess as sp,os,json,time,tempfile

repo=Path(__file__).resolve().parents[2]
out=repo/'.build/matrix/parallel'
specs={'marker':['Marker'],'access':['Access'],'speech':['Speech'],'pill':['Access','Pill'],'setup':[]}

def safe():
    if (out/'stop').exists() or any((Path.home()/'.pointdesk'/f).exists() for f in ('disabled','paused')):
        raise SystemExit('Paused')

def exercise(name):
    safe()
    binary=out/('check-'+name)
    sp.run(['xcrun','swiftc','-parse-as-library','-swift-version','5',*[repo/'native/menu'/(s+'.swift') for s in specs[name]],
            repo/'tests'/('mac_'+name+'.swift'),'-o',binary],check=True)
    args=[binary]
    if name=='marker':args+=['--check-panel']
    with tempfile.TemporaryDirectory() as folder,(out/('component-'+name+'.jsonl')).open('x') as f:
        if name=='setup':
            args.extend([Path.home()/'Applications/PointDesk.app/Contents/Resources/setup',folder])
        for n in range(100):
            safe()
            while os.getloadavg()[0]>2.5*os.cpu_count():
                time.sleep(2);safe()
            row=dict(index=n,started=time.time_ns()//1000000,verified=False)
            try:
                run=sp.run(args,cwd=folder,check=True,capture_output=True,text=True,timeout=40)
                row['verified']=True
                if n==0:print(name,run.stdout.strip(),flush=True)
            except (sp.CalledProcessError,sp.TimeoutExpired) as exc:
                row['error']=type(exc).__name__
            row['ended']=time.time_ns()//1000000
            f.write(json.dumps(row)+'\n');f.flush()
            if not row['verified']:break
            time.sleep(.12)
        print(name,'completed',n+1,flush=True)

if __name__=='__main__':
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(exercise,specs))
