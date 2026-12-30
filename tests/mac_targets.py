"""Optional Mac end-to-end fixtures. Only the installed background MCP wrapper and local test pages."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import itertools
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipapp

from mac_background import build_sample

SOURCE = Path(__file__).resolve().parents[1]
HTML = """<!doctype html><html><head><style>
#spot {width:100px;height:100px;position:fixed;top:0;background:COLOR;pointer-events:none;z-index:20}
#editor {border:1px solid #ccc;min-height:3em}
#editor:empty::before {content:"Write a message"}
</style></head><body><div id="spot"></div><div id="list"></div>
<div contenteditable="true" role="textbox" aria-label="Draft" id="editor"></div>
<button id="send" disabled>Send</button>
<script>
for(let i=0;i<180;i++){
 const row=document.createElement('div');row.innerHTML='<button>Other '+i+'</button>';
 document.querySelector('#list').appendChild(row);
}
const edit = document.querySelector('#editor'), send=document.querySelector('#send');
let draft='', rendered=false;
edit.oninput=e=>{
 draft=edit.innerText; send.disabled=!draft;
 sessionStorage.setItem('draft',draft);
 edit.replaceChildren(document.createTextNode(draft));
 rendered = e.isTrusted;
};
send.onclick=()=>{
 if (!rendered || !draft || draft!==edit.innerText || draft!==sessionStorage.getItem('draft')) return;
 send.disabled=true;
 const result=document.createElement('button');
 result.textContent='Stored '+draft;document.body.appendChild(result);
 fetch('/sent'+location.pathname,{method:'POST'});
};
setInterval(()=>document.querySelector('#spot').style.left=(Date.now()%1300)/16+'%',65);
</script></body></html>"""


class Page(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type","text/html")
        self.end_headers()
        color = "#16ed40" if self.path=="/green" else "#ed14ed"
        self.wfile.write(HTML.replace("COLOR",color).encode())

    def do_POST(self):
        self.server.sent.append(self.path)
        self.send_response(204)
        self.end_headers()


@contextmanager
def endpoint(archive,root,env):
    proc = subprocess.Popen([sys.executable,"-I",str(archive),"--workspace"],cwd=root,env=env,
                            stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    ids = itertools.count(1)
    def rpc(method,**params):
        packet = dict(jsonrpc="2.0",id=next(ids),method=method,params=params)
        proc.stdin.write(json.dumps(packet)+"\n")
        proc.stdin.flush()
        reply = json.loads(proc.stdout.readline())
        assert reply.get("id")==packet["id"] and "result" in reply,reply.get("error")
        return reply["result"]
    def tool(name="browser_control",**args):
        result = rpc("tools/call",name=name,arguments=args)
        body = json.loads(result["content"][0]["text"])
        if result["isError"]:
            raise RuntimeError(body["error"])
        return body
    try:
        init = rpc("initialize",protocolVersion="2025-06-18")
        assert "browser_control" in init["instructions"]
        print("Testing MCP", init["serverInfo"]["version"],flush=True)
        yield tool
    finally:
        proc.stdin.close()
        proc.wait(timeout=25)
        proc.stdout.close()


def movie(root, result, color):
    assert result["state"]=="saved" and not result["audio"], result["state"]
    path = Path(result["path"])
    assert path.is_file() and path.stat().st_mode & 0o077 == 0
    try:
        subprocess.run([str(root/"check"),str(path),color],check=True)
        if os.environ.get("POINTDESK_SAMPLE_OUTPUT"):
            dest = Path(os.environ["POINTDESK_SAMPLE_OUTPUT"])/(result["scope"]+"-"+color+".mp4")
            with dest.open("xb") as output:
                output.write(path.read_bytes())
    finally:
        if path.name.endswith(result["recording"]+".mp4"):
            path.unlink()


@contextmanager
def observe(root):
    with subprocess.Popen([str(root/"check"),"--observe",str(root)]) as observer:
        try:
            deadline = time.monotonic()+4
            while not (root/"watching").exists():
                assert time.monotonic()<deadline
                time.sleep(0.05)
            yield
        finally:
            (root/"finished").touch()
            assert observer.wait(timeout=4)==0
            assert not (root/"chrome-activated").exists(),"Chrome was activated during the sample"


def pages(root, archive):
    server = ThreadingHTTPServer(("127.0.0.1",0), Page)
    server.sent = []
    threading.Thread(target=server.serve_forever,daemon=True).start()
    origin = "http://127.0.0.1:"+str(server.server_port)
    try:
        with observe(root), endpoint(archive,root,os.environ.copy()) as call:
            def inspect(target,label):
                return call(action="controls",target=target,label=label)
            def write(info,action,**args):
                assert info["route"]=="playwright"
                return call(action=action,target=info["target"],ticket=info["ticket"],**args)
            def front():
                return call("screen_snapshot",mode="status").get("app")
            owner = front()
            assert owner
            def check_focus():
                assert not (root/"chrome-activated").exists(),"Chrome activated during the sample"
                assert front()==owner,"Foreground changed during test"
                assert not (root/"chrome-activated").exists(),"Chrome activated during the sample"

            one = call(action="open",url=origin+"/green")
            two = call(action="open",url=origin+"/pink",mode="minimized")
            assert one["target"]!=two["target"] and one["truncated"]
            assert one["mode"]=="background" and two["mode"]=="minimized"
            target = one["target"]
            def record(action,**args):
                return call("record_target",action=action,**args)
            first = record("start",scope="tab",target=target,seconds=90)["recording"]
            second = record("start",scope="tab",target=two["target"],seconds=90)["recording"]
            check_focus()
            assert not inspect(target,"Send")["controls"]
            field = inspect(target,"Draft")
            assert write(field,"set_text",role="textbox",label="Draft",text="sample",expect_enabled="Send")["button_enabled"]
            check_focus()
            assert not inspect(two["target"],"Send")["controls"]
            button = inspect(target,"Send")
            assert len(button["controls"])==1
            assert write(button,"press",role="button",label="Send")["input_sent"]
            assert len(inspect(target,"Stored sample")["controls"])==1
            assert server.sent==["/sent/green"]
            assert not inspect(two["target"],"Stored sample")["controls"]
            check_focus()
            paused = record("pause",recording=first)
            time.sleep(0.35)
            assert record("status",recording=first)["frames"]==paused["frames"]
            record("resume",recording=first)
            time.sleep(1.35)
            a = record("stop",recording=first)
            b = record("stop",recording=second)
            for row in (one,two):
                call(action="close",target=row["target"])
            check_focus()
            print("PASS two isolated tabs, different modes, input event, retained draft, one local submit, same foreground app")
            movie(root,a,"green")
            movie(root,b,"pink")
    finally:
        server.shutdown()
        server.server_close()


def windows(root):
    # Build a fixture-only server and point just the test browser family at
    # our own random bundle. No permissions, installed files or browsers change.
    app = "org.pointdesk.installer-sample."+root.name
    helper = root/"pointdesk-native"
    archive = root/"pointdesk.pyz"
    source = root/"pointdesk"
    shutil.copytree(SOURCE/"pointdesk",source)
    routing = source/"web.py"
    routing.write_text(routing.read_text().replace('"com.brave.Browser"',json.dumps(app)))
    zipapp.create_archive(source,archive,filter=lambda p:p.suffix in (".py",".cjs"))
    subprocess.run(["xcrun","swiftc","-parse-as-library","-swift-version","5",
                    "-target",os.uname().machine+"-apple-macosx14.0","-D","POINTDESK_FIXTURE_ONLY",
                    str(SOURCE/"native/Mac.swift"),str(SOURCE/"tests/mac_fixture_filter.swift"),
                    "-o",str(helper)],check=True)
    launcher = build_sample(root,app)
    for flag in ("motion","capture"):
        (root/flag).touch()
    def check():
        assert not any((root/f).exists() for f in ("wrong-value","focus-changed","fixture-active","invalid-target"))
    def wait_for(name):
        until = time.monotonic()+5
        while not (root/name).exists():
            check()
            assert time.monotonic()<until,name
            time.sleep(0.05)
    with endpoint(archive,root,dict(PATH=os.defpath,HOME=str(root),TMPDIR=str(root))) as call:
        observer = subprocess.Popen([str(launcher),"--launch"])
        try:
            wait_for("ready")
            wait_for("bound")
            rows = call("workspace_inspect",action="windows",app=app)["windows"]
            assert len(rows)==2
            green, pink = (next(x["id"] for x in rows if x["title"]==title)
                           for title in ("PointDesk "+root.name[:8],"Cover"))
            def capture(window):
                return call("record_target",action="start",scope="window",app=app,window=window)["recording"]
            time.sleep(0.4)
            a = capture(green)
            b = capture(pink)
            check()
            target = call(action="controls",browser="brave",window=green,label="Draft")
            assert target["route"]=="accessibility" and len(target["controls"])==1
            def write(info,action,**args):
                return call(action=action,target=info["target"],ticket=info["ticket"],**args)
            check()
            assert write(target,"set_text",role="textbox",label="Draft",text="sample",expect_enabled="Send")["button_enabled"]
            ready = call(action="controls",target=target["target"],role="button",label="Send")
            assert len(ready["controls"])==1
            assert write(ready,"press",role="button",label="Send")["input_sent"]
            wait_for("posted")
            stale = call(action="controls",target=target["target"],label="Send")
            (root/"switch").touch()
            wait_for("switched")
            try:
                write(stale,"press",role="button",label="Send")
            except RuntimeError as exc:
                assert "changed" in str(exc),str(exc)
            else:
                raise AssertionError("Document replacement was not detected")
            check()
            time.sleep(1.4)
            for token,color in ((a,"green"),(b,"pink")):
                movie(root,call("record_target",action="stop",recording=token),color)
            check()
            print("PASS isolated windows, background editor, unique native click and same-URL replacement guard")
        finally:
            (root/"stop").touch()
            observer.wait(timeout=6)


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()/str(uuid.uuid4())
        root.mkdir(mode=0o700)
        subprocess.run(["xcrun","swiftc","-parse-as-library","-target",os.uname().machine+"-apple-macosx14.0",str(SOURCE/"tests/movie_check.swift"),"-o",str(root/"check")],check=True)
        if sys.argv[1]=="--window":
            windows(root)
        else:
            pages(root, Path(sys.argv[1]).resolve())
