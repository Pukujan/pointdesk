"""Explicit silent recordings. Each worker owns exactly one window or shared page."""
import base64
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import threading
import time

from bridge import DeskError, app_name, encode_text, require, single_line
from web_transport import NativeTarget

SCHEMA = {
    "action":{"type":"string","enum":["start","pause","resume","status","stop"]},
    "scope":{"type":"string","enum":["tab","window"]},
    "app":{"type":"string"}, "window":{"type":"string"},
    "target":{"type":"string","description":"A connected browser_control tab target."},
    "recording":{"type":"string","description":"Returned recording ID."},
    "seconds":{"type":"integer","minimum":1,"maximum":300,"default":30},
}
HELP = ("Only when explicitly asked, record ONE tab (browser_control target) or ONE window (app and window) "
        "as local silent MP4. Start twice for both. Stop by recording ID to finalize. Never widen a scope, "
        "substitute screen capture, or record personal material without authorization. 30 seconds by default.")
VIEW = {
    "app": SCHEMA["app"], "window": SCHEMA["window"], "target": SCHEMA["target"],
    "seconds": {"type":"number","minimum":0.2,"maximum":5,
                "description":"Omit for a still. Supply for a short burst of four timed frames."},
}
VIEW_HELP = ("For a background task, choose the relevant connected tab or Mac window yourself. "
             "Use target_view with a browser_control target OR app and window from workspace_inspect. "
             "Read only that surface without focus, sound, disk storage or a display picker. "
             "If unavailable, never substitute the foreground screen. ")


class Window:
    def __init__(self, desk, app, window, helper):
        app_name(app)
        self.desk, self.app, self.window = desk, app, single_line(window,200)
        self.helper = helper
        self.started = False

    def frame(self):
        require(self.desk.allows(self.app),"Excluded window.")
        self.started = True
        result = self.helper.call("inspect",dict(op="workspace",action="window_frame",app=self.app,window=self.window))
        require(result.get("jpeg"),"Window no longer available.")
        return result["jpeg"]

    def close(self):
        if self.started:
            self.started = False
            try:
                self.helper.call("inspect",dict(op="window_end",window=self.window))
            except DeskError:
                self.helper.close()


def observe(desk, router, args, check=None):
    """On-demand observation of a pinned target. Never mint a pointer action frame."""
    require(desk.workspace and not desk.demo, "Background views require workspace access.")
    desk.gate.check_enabled()
    fields = args.keys()-{"seconds"}
    require(fields in ({"target"},{"app","window"}), "Choose one connected tab or one app window.")
    seconds = args.get("seconds",0)
    require("seconds" not in args or (type(seconds) in (int,float) and 0.2 <= seconds <= 5),
            "Choose 0.2 to 5 seconds for motion.")
    desk.release()
    is_tab = "target" in args
    if is_tab:
        source = router.select(args)
    else:
        helper = NativeTarget(desk)
        source = Window(desk,args["app"],args["window"],helper)
    images, times = [], []
    try:
        start = time.monotonic()
        for i in range(4 if seconds else 1):
            if i:
                time.sleep(max(0,start+i*seconds/3-time.monotonic()))
            if check:
                check()
            desk.gate.check_enabled()
            jpeg = source.frame()
            desk.gate.check_enabled()
            try:
                raw = base64.b64decode(jpeg,validate=True) if isinstance(jpeg,str) and len(jpeg)<=8000000 else b""
            except ValueError:
                raw = b""
            require(raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"),"Invalid target frame.")
            images.append({"type":"image","data":jpeg,"mimeType":"image/jpeg"})
            times.append(round(time.monotonic()-start,3))
        if check:
            check()
        info = dict(scope="tab" if is_tab else "window",times=times,**{k:args[k] for k in fields})
        return [encode_text(info),*images]
    finally:
        if not is_tab:
            source.close()
            helper.close()


class Clip:
    def __init__(self,desk,source,scope,seconds):
        self.desk, self.source, self.scope, self.seconds = desk, source, scope, seconds
        self.key = secrets.token_hex(12)
        self.finish = threading.Event()
        self.paused = threading.Event()
        self.ready = threading.Event()
        self.state = "starting"
        self.count = 0
        self.failure = "Capture or encoder unavailable."
        self.thread = threading.Thread(target=self.run,daemon=True)
        directory = desk.gate.root/"recordings"
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        meta = directory.lstat()
        require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == os.getuid() and not meta.st_mode & 0o077,
                "Recording folder must be private.")
        self.path = directory/(scope+"-"+self.key+".mp4")

    def run(self):
        proc = None
        temp = self.path.with_suffix(".partial.mp4")
        try:
            helper = Path(sys.argv[0]).resolve().with_name("pointdesk-native")
            proc = subprocess.Popen([str(helper),"--encode-video",str(temp)],stdin=subprocess.PIPE,
                                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,umask=0o077)
            start = time.monotonic()
            origin, excluded, last = None, 0, -1
            while not self.finish.is_set() and time.monotonic()-start < self.seconds:
                self.desk.gate.check_enabled()
                self.desk.gate.check()
                if self.paused.is_set():
                    if self.scope=="window":
                        self.source.close()
                    before = time.monotonic()
                    self.finish.wait(0.05)
                    if origin is not None:
                        excluded += time.monotonic()-before
                    continue
                tick = time.monotonic()
                jpeg = self.source.frame()
                self.desk.gate.check_enabled()
                self.desk.gate.check()
                if self.finish.is_set() or self.paused.is_set() or time.monotonic()-start >= self.seconds:
                    continue
                require(isinstance(jpeg,str) and len(jpeg)<8*1024*1024 and
                        base64.b64decode(jpeg,validate=True).startswith(b"\xff\xd8"),"Missing frame.")
                if origin is None:
                    origin = tick
                last = max(last+1,round((tick-origin-excluded)*1000))
                proc.stdin.write((str(last)+" "+jpeg+"\n").encode("ascii"))
                proc.stdin.flush()
                self.count += 1
                self.state = "recording"
                self.ready.set()
                self.finish.wait(max(0,0.2-(time.monotonic()-tick)))
            if self.scope=="window":
                self.source.close()
            self.state = "finalizing"
            proc.stdin.close()
            require(proc.wait(timeout=10)==0 and self.count>=2 and temp.stat().st_size>0,"Encoding failed.")
            self.desk.gate.check_enabled()
            temp.chmod(0o600)
            temp.replace(self.path)
            self.state = "saved"
        except (DeskError,OSError,ValueError,subprocess.SubprocessError) as error:
            if isinstance(error, DeskError):
                self.failure = str(error)
            self.state = "stopped"
        finally:
            if proc and proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc and not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            temp.unlink(missing_ok=True)
            if self.scope=="window":
                self.source.close()
            self.ready.set()

    def report(self):
        state = "paused" if self.paused.is_set() and self.state=="recording" else self.state
        require(state!="stopped","Recording stopped. "+self.failure+" No file or wider capture.")
        result = dict(recording=self.key,scope=self.scope,state=state,frames=self.count,audio=False)
        if state=="saved":
            result["path"] = str(self.path)
        return [encode_text(result)]

    def stop(self):
        self.finish.set()
        self.thread.join(timeout=20)
        require(not self.thread.is_alive(),"Recording is still finalizing. Check status.")


class Recordings:
    def __init__(self, desk, router):
        self.desk, self.router, self.active = desk, router, {}
        self.helper = NativeTarget(desk)

    def run(self,args):
        action = args.get("action")
        if action=="start":
            self.desk.gate.check_enabled()
            self.desk.gate.check()
            scope = args.get("scope")
            seconds = args.get("seconds",30)
            require(type(seconds) is int and 1<=seconds<=300,"Use 1 to 300 seconds.")
            fields = {"target"} if scope=="tab" else {"app","window"}
            require(scope in ("tab","window") and args.keys()-{"action","scope","seconds"}==fields,
                    "Specify one exact tab or window. No other sources.")
            require(len(self.active)<8,"Stop an earlier recording first.")
            if scope=="tab":
                source = self.router.select(args)
                require(source.driver and source.doc,"Tab video needs a connected Playwright tab.")
            else:
                source = Window(self.desk,args["app"],args["window"], self.helper)
                require(self.desk.allows(source.app),"Excluded application.")
            key = (scope,source.key) if scope=="tab" else (scope,source.app,source.window)
            require(all(item.identity!=key for item in self.active.values()),"Already recording this target.")
            clip = Clip(self.desk,source,scope,seconds)
            clip.identity = key
            self.active[clip.key] = clip
            clip.thread.start()
            if not clip.ready.wait(10) or clip.state=="stopped":
                clip.stop()
                del self.active[clip.key]
                raise DeskError(clip.failure + " No screen fallback.")
        else:
            token = args.get("recording")
            require(args.keys()=={"recording","action"} and isinstance(token,str) and token in self.active,
                    "Use the recording ID from this session.")
            clip = self.active[token]
            if action=="stop":
                clip.stop()
                del self.active[token]
            elif action in ("resume","pause"):
                require(clip.state=="recording","Recording is no longer running.")
                if action=="pause":
                    clip.paused.set()
                else:
                    self.desk.gate.check_enabled()
                    self.desk.gate.check()
                    clip.paused.clear()
            else:
                require(action=="status","Unknown recording action.")
        return clip.report()

    def close(self):
        for clip in self.active.values():
            clip.finish.set()
        for clip in self.active.values():
            clip.stop()
        self.active.clear()
        self.helper.close()
