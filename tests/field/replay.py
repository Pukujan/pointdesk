"""Run the packaged replay protocol against independent private Swift test buffers."""
from pathlib import Path
import json,os,subprocess as sp,sys,time

repo=Path(__file__).resolve().parents[2]
out=repo/'.build/matrix/parallel'
archive=Path.home()/'Applications/PointDesk.app/Contents/Resources/pointdesk.pyz'
def safe():
    if (out/'stop').exists() or any((Path.home()/'.pointdesk'/f).exists() for f in ('disabled','paused')):
        raise SystemExit('Paused')

if __name__=='__main__':
    assert __debug__ and archive.is_file()
    safe()
    binary=out/'check-replay'
    sources=['Access','Marker','ReplayBridge','ReplayMedia','ReplayTimeline']
    sp.run(['xcrun','swiftc','-parse-as-library','-swift-version','5','-target',os.uname().machine+'-apple-macosx14.0',
        *(repo/'native/menu'/(s+'.swift') for s in sources),repo/'tests/mac_replay.swift','-o',binary],check=True)
    with (out/'bridge.jsonl').open('x')as f:
        for i in range(100):
            safe()
            while os.getloadavg()[0]>14:
                time.sleep(3);safe()
            row=dict(index=i,started=time.time_ns()//1000000,verified=False)
            try:
                process=sp.run([sys.executable,'-IB',repo/'tests/mac_replay_mcp.py',binary,archive],
                    capture_output=True,text=True,check=True,timeout=90)
                assert all(msg in process.stdout for msg in ['PASS: pause/resume','PASS: mark, motion',
                    'PASS: packaged stdio MCP','PASS: replay diagnostics'])
                row['verified']=True
            finally:
                row['ended']=time.time_ns()//1000000
                f.write(json.dumps(row)+'\n');f.flush()
            if (i+1)%10==0:print(i+1,flush=True)
            time.sleep(.4)
