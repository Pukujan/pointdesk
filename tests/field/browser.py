"""Drive disposable loopback forms with model plans through the installed MCP transport.
Only validated literal fields and a local Store sample button can be dispatched.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from contextlib import ExitStack
import argparse, json, os, re, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor

here=Path(__file__).resolve().parent
sys.path[:0]=[str(here),str(here.parent)]
from field_lock import writing
from mac_targets import HTML, endpoint, observe, movie

p=here.parents[1]/'.build/matrix/parallel'
archive=Path.home()/'Applications/PointDesk.app/Contents/Resources/pointdesk.pyz'
modes={'background':'green','minimized':'pink'}
def millis():
    return time.time_ns()//1000000

base=HTML.replace('>Send<','>Store sample<').replace("fetch('/sent'+location.pathname,",
    "document.querySelector('#code').textContent=draft;fetch('/stored'+location.pathname+'/'+encodeURIComponent(draft),")
base=base.replace("result.textContent='Stored '", """document.getElementById('last')?.remove();result.id='last';
 result.textContent='Stored '""")
base=base.replace('</style>',"""
body{background:#151422;color:#fcf5f0;font:22px system-ui;margin:0}
#banner{position:fixed;top:0;left:0;right:0;height:230px;background:#201f35;padding:130px 5vw 0}
#editor,#send{margin:10px 5vw;padding:16px;border-radius:10px}
#code{font:600 46px system-ui;margin-top:10px}
#list{visibility:visible;margin-top:380px}
#list button{opacity:0.8} #send{font:600 20px system-ui}
</style>""").replace('<div id="list">','<section id="banner">PointDesk · MODE · last local receipt<div id="code">Waiting for a sample</div></section><div id="list">')
class Page(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        mode=next((k for k,v in modes.items() if self.path=='/'+v),None)
        if mode is None: return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        self.wfile.write(base.replace('COLOR','#16ed40' if mode=='background' else '#ed14ed').replace('MODE',mode).encode())
    def do_POST(self):
        self.server.sent.append(self.path)
        self.send_response(204)
        self.end_headers()

def safe(root):
    assert not (p/'stop').exists() and not (root/'chrome-activated').exists()
    assert not any((Path.home()/'.pointdesk'/f).exists() for f in ('disabled','paused'))

def plans(previous,supplement):
    delivered=set()
    deadline=time.monotonic()+3600
    while len(delivered)<(560 if supplement else 400):
        assert time.monotonic()<deadline
        lines=(p/'browser-plans.jsonl').read_text().splitlines(keepends=True)
        if supplement:lines+=(p/'quoted-plans.jsonl').read_text().splitlines(keepends=True)
        for line in lines:
            if not line.endswith('\n'): continue
            row=json.loads(line)
            i=row['index']
            assert type(i) is int and 0<=i<(560 if supplement else 400)
            if i in delivered:continue
            mode='background' if i%4<2 else 'minimized'
            code=('Copper' if mode=='background' else 'Birch')+('-F' if i%2 else '-N')+str(1900+i//4)
            assert row['mode']==mode and row['code']==code and row['preset']==('flash' if i%2 else 'nano')
            if row['planned']:assert row['steps']==['Draft',code,'Store sample']
            delivered.add(i)
            if i not in previous:yield row
        time.sleep(.1)

def run(server, root, options):
    clients={}
    targets={}
    streams={}
    origin='http://127.0.0.1:'+str(server.server_port)
    def finish(mode):
        if mode not in streams:return
        job=streams.pop(mode)
        result=clients[mode]('record_target',action='stop',recording=job)
        movie(root,result,modes[mode])
    def find(mode,role,label):
        safe(root)
        data=clients[mode](action='controls',role=role,label=label,target=targets[mode])
        assert data['route']=='playwright' and data['mode']==mode and data['target']==targets[mode]
        assert data['controls']==[dict(role=role,label=label)] and not data['truncated']
        return data['ticket']
    def change(entry,mode,action,role,label,**kw):
        ticket=find(mode,role,label)
        with writing() as elapsed:
            safe(root)
            segment=dict(op=action,writeStart=millis(),waitOtherMs=elapsed)
            entry['writes'].append(segment)
            try:
                r=clients[mode](action=action,target=targets[mode],ticket=ticket,label=label,role=role,**kw)
                assert r['route']=='playwright' and r['input_sent']
                if action=='set_text':assert r['retained'] and r['button_enabled']
                entry['actions']+=1
            finally:segment['writeEnd']=millis()
    previous=set()
    for name in options.exclude:
        for k in modes:
            for line in (p/(name+'-'+k+'.jsonl')).read_text().splitlines():
                index=json.loads(line)['index']
                assert index not in previous
                previous.add(index)
    cancel=threading.Event()
    def cases(mode,out):
        receipts=[]
        def arrived():
            # Exactly one POST to this specific resource, in the planned order.
            return [v for v in server.sent if v.startswith('/stored/'+modes[mode]+'/')]
        for row in plans(previous,options.quoted):
            if row['mode']!=mode:continue
            if cancel.is_set() or (p/(options.name+'.drain')).exists():break
            safe(root)
            if row['planned']:
                while os.getloadavg()[0] > 3*os.cpu_count():
                    safe(root)
                    if cancel.is_set() or (p/(options.name+'.drain')).exists():return receipts
                    time.sleep(2)
            entry={k:row[k] for k in ('index','mode','preset','code','planned')}
            entry.update(started=millis(),verified=False,actions=0,writes=[])
            try:
                if not row['planned']:
                    entry['error']='plan rejected'
                    continue
                name,code,button=row['steps']
                change(entry,mode,'set_text','textbox',name,text=code,expect_enabled=button)
                change(entry,mode,'press','button',button)
                find(mode,'button','Stored '+code)
                receipts.append('/stored/'+modes[mode]+'/'+code)
                until=time.monotonic()+2
                while len(arrived())<len(receipts) and time.monotonic()<until:time.sleep(.02)
                assert arrived()==receipts
                safe(root)
                entry.update(receipt=len(receipts),verified=True)
            except Exception as exc:
                entry['error']=type(exc).__name__
                # Keep the result of the independent receiver even when the
                # transport lost its reply. Never infer permission to retry.
                entry['localPosts']=arrived().count('/stored/'+modes[mode]+'/'+row['code'])
                if (root/'chrome-activated').exists():entry['failure']='Chrome activation'
                elif 'Outcome unknown' in str(exc):entry['failure']='input outcome unknown'
                elif 'dispatched' in str(exc):entry['failure']='dispatch unconfirmed'
                elif 'ticket' in str(exc):entry['failure']='ticket expired'
                elif 'connection' in str(exc):entry['failure']='target connection'
                elif entry['actions']==2:entry['failure']='receipt unverified'
                else:entry['failure']='unverified'
                cancel.set()
                raise
            finally:
                entry['ended']=millis()
                out.write(json.dumps(entry)+'\n')
                out.flush()
            if mode in streams and (len(receipts)>=3 or time.monotonic()-start>=19):finish(mode)
            if len(receipts)%20==0:print(mode,len(receipts),flush=True)
        assert len(set(receipts))==len(receipts) and arrived()==receipts
        safe(root)
        return receipts
    with ExitStack() as cleanup:
        out={} if options.motion_only else {k:cleanup.enter_context((p/(options.name+'-'+k+'.jsonl')).open('x')) for k in modes}
        def close(client,token):
            with writing():client(action='close',target=token)
        for mode,color in modes.items():
            client=clients[mode]=cleanup.enter_context(endpoint(archive,root,os.environ.copy()))
            if mode=='background':
                status=client('screen_snapshot',mode='status')
                assert status.get('app') and status['app']!='com.google.Chrome' and not status.get('disabled')
            with writing():
                safe(root)
                state=client(action='open',mode=mode,url=origin+'/'+color)
                targets[mode]=state['target']
                cleanup.callback(close,client,targets[mode])
                assert state['route']=='playwright' and state['mode']==mode and state['truncated']
        assert len(set(targets.values()))==2
        if options.record:
            for mode,t in targets.items():
                safe(root)
                streams[mode]=clients[mode]('record_target',action='start',scope='tab',target=t,seconds=90)['recording']
                cleanup.callback(finish,mode)
        if options.motion_only:
            assert len(streams)==2
            for _ in range(30):
                safe(root)
                time.sleep(.2)
            for mode in modes:finish(mode)
            assert not server.sent
            return
        start=time.monotonic()
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=[pool.submit(cases,m,out[m]) for m in modes]
            received=[v for job in jobs for v in job.result()]
        assert sorted(received)==sorted(server.sent)
        print('Verified local HTTP receipts',len(received),flush=True)

if __name__=='__main__':
    assert __debug__
    parser=argparse.ArgumentParser()
    parser.add_argument('name')
    parser.add_argument('--exclude',nargs='*',default=[])
    parser.add_argument('--record',action='store_true')
    parser.add_argument('--motion-only',action='store_true')
    parser.add_argument('--quoted',action='store_true')
    options=parser.parse_args()
    if options.motion_only:options.record=True
    assert all(re.fullmatch('[a-z0-9-]+',name) for name in [options.name,*options.exclude])
    os.environ['POINTDESK_SAMPLE_OUTPUT']=str(p)
    with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(('127.0.0.1',0),Page) as server:
        root=Path(folder)
        server.sent=[]
        threading.Thread(target=server.serve_forever,daemon=True).start()
        subprocess.run(['xcrun','swiftc','-parse-as-library','-target',os.uname().machine+'-apple-macosx14.0',
                        here.parent/'movie_check.swift','-o',root/'check'],check=True)
        try:
            with observe(root):run(server,root,options)
        finally:server.shutdown()
    print('Closed both tasks. No Chrome activation observed.')
