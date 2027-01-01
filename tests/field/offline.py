"""Repeat offline contract tests, completely separate from provider and real dispatch scores."""
import sys, time, os, subprocess as sp, json
from pathlib import Path
repo=Path(__file__).resolve().parents[2]
p=repo/'.build/matrix/parallel'
env=dict(os.environ,POINTDESK_TEST_BUILD=str(Path.home()/'Applications/PointDesk.app/Contents/Resources'))
def check():
    if (p/'stop').exists() or any((Path.home()/'.pointdesk'/f).exists() for f in ('disabled','paused')):
        raise SystemExit('Paused')
def run(kind,args,expected):
    with (p/('offline-'+kind+'.jsonl')).open('x') as out:
        for n in range(100):
            check()
            while os.getloadavg()[0]>2*os.cpu_count():
                time.sleep(2);check()
            row=dict(index=n,verified=False,started=time.time_ns()//1000000)
            try:
                result=sp.run(args,cwd=repo,env=env,capture_output=True,text=True,timeout=48)
                row['verified']=result.returncode==0 and all(k in result.stdout for k in expected)
            except sp.TimeoutExpired:row['error']='deadline'
            row['ended']=time.time_ns()//1000000
            out.write(json.dumps(row)+'\n');out.flush()
            if not row['verified']:break
            time.sleep(.3)
        print(kind,n+1,row['verified'],flush=True)

if __name__=='__main__':
    run('node',['node','--test','tests/quick_tasks.test.cjs'],('pass 11','fail 0','skipped 0'))
    run('codex',[sys.executable,'-IB','tests/codex_offline.py'],('PASS: Codex discovered four demo tools',))
