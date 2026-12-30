"""Two scoped Playwright connections. No endpoint discovery or shared-tab enumeration."""
import json
import os
from pathlib import Path
import select
import socket
import stat
import subprocess
import tempfile
import threading
import time

from bridge import DeskError, require

LIMIT = 8 * 1024 * 1024


class Offline(Exception):
    """Transport unavailable. Not evidence that a write failed."""


def read_packet(stream):
    deadline = time.monotonic() + 9
    data = bytearray()
    while len(data) < LIMIT:
        if not select.select([stream], [], [], max(0, deadline-time.monotonic()))[0]:
            break
        chunk = os.read(stream.fileno(), 65536)
        if not chunk:
            break
        data.extend(chunk)
        if data.endswith(b"\n"):
            value = json.loads(data)
            if isinstance(value, dict):
                return value
            break
    raise Offline()


class Task:
    """One installed Agent Chrome MCP connection and one owned hidden tab per job."""
    def __init__(self, mode):
        self.lock = threading.Lock()
        self.number = 0
        self.task = None
        self.process = None
        self.scratch = tempfile.TemporaryDirectory(prefix="pointdesk-task-")
        launcher = Path.home()/".local/bin/agent-playwright-mcp"
        try:
            self.process = subprocess.Popen([str(launcher)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, bufsize=0,cwd=self.scratch.name)
            self.rpc("initialize", {"protocolVersion":"2025-06-18","capabilities":{},
                                    "clientInfo":{"name":"pointdesk","version":"1"}})
            self.rpc("notifications/initialized", {})
            result = json.loads(self.tool("browser_mode", {"mode":mode}))
            require(result.get("background") is True and result.get("mode") == mode
                    and result.get("agent_task") and result.get("blocked") is False,
                    "No verified background task available.")
            self.task = result["agent_task"]
        except (ValueError, AttributeError, OSError, Offline, DeskError) as exc:
            self.close()
            raise DeskError("Agent Chrome background task unavailable. No other browser selected.") from exc

    def rpc(self, method, params):
        self.number += 1
        packet = dict(jsonrpc="2.0", method=method, params=params)
        if not method.startswith("notifications/"):
            packet["id"] = self.number
        data = json.dumps(packet).encode()+b"\n"
        if self.process.stdin.write(data) != len(data):
            raise Offline()
        if "id" in packet:
            msg = read_packet(self.process.stdout)
            if msg.get("id") != self.number or "result" not in msg:
                raise Offline()
            return msg["result"]

    def tool(self, name, args):
        if self.task:
            args = dict(args, agent_task=self.task)
        with self.lock:
            try:
                result = self.rpc("tools/call", dict(name=name,arguments=args))
                if result.get("isError"):
                    raise Offline()
                return result["content"][0]["text"]
            except (OSError, KeyError, IndexError, AttributeError, TypeError, ValueError) as exc:
                raise Offline() from exc

    def call(self, request):
        code = __loader__.get_data(str(Path(__file__).with_name("page.cjs"))).decode()
        fn = code.split("module.exports")[0]
        # Only a constant, packaged function runs in the host. Never interpret arguments as code.
        source = ("async page => { " + fn +
                  "if(page.context().pages().length!==1)return {refused:'changed'};"
                  "return operate(page," + json.dumps(request,ensure_ascii=True) + ");}")
        result = self.tool("browser_run_code_unsafe", {"code":source})
        if not result.startswith("### Result\n"):
            raise Offline()
        try:
            value = json.loads(result.split("\n",2)[1])
            if not isinstance(value,dict):
                raise Offline()
            return value
        except ValueError as exc:
            raise Offline() from exc

    def close(self):
        proc = self.process
        if not proc:
            self.scratch.cleanup()
            return
        if self.task and proc.poll() is None:
            try:
                self.tool("browser_close", {})
            except Offline:
                pass
        proc.stdin.close()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=3)
        proc.stdout.close()
        self.scratch.cleanup()
        self.process = None


class Pair:
    """A local, manually approved tab. Never initiate pairing from a tool call."""
    def __init__(self, root, tab):
        self.lock = threading.Lock()
        self.directory = root/"tabs"
        self.path = self.directory/(tab+".sock")

    def call(self, request):
        try:
            for path, check in ((self.directory,stat.S_ISDIR),(self.path,stat.S_ISSOCK)):
                meta = path.lstat()
                require(check(meta.st_mode) and meta.st_uid == os.getuid() and not meta.st_mode & 0o077,
                        "Untrusted tab connection. No fallback.")
            with self.lock, socket.socket(socket.AF_UNIX) as stream:
                stream.settimeout(7)
                stream.connect(str(self.path))
                stream.sendall(json.dumps(request).encode()+b"\n")
                return read_packet(stream)
        except (ValueError, OSError) as exc:
            raise Offline() from exc


class NativeTarget:
    """One private helper keeps the original document's AX object across requests."""
    def __init__(self,desk):
        self.desk = desk
        self.proc = None
        self.lock = threading.Lock()

    def call(self, kind, request):
        import sys
        from bridge import native
        if self.desk.invoke is not native and type(self.desk.invoke).__module__ != "mac_transport":
            return self.desk.live(kind,request)
        with self.lock:
            if request["op"]!="window_end":
                self.desk.gate.check_enabled()
            try:
                if not self.proc:
                    helper = Path(sys.argv[0]).resolve().with_name("pointdesk-native")
                    self.proc = subprocess.Popen([str(helper),"--stdio"],stdin=subprocess.PIPE,
                                                 stdout=subprocess.PIPE,bufsize=0,stderr=subprocess.DEVNULL)
                packet = json.dumps(request).encode()+b"\n"
                if self.proc.stdin.write(packet)!=len(packet):
                    raise Offline()
                reply = read_packet(self.proc.stdout)
            except (Offline,ValueError,OSError) as exc:
                self.close()
                raise DeskError("Target helper disconnected. Outcome unknown. No retry.") from exc
            if reply.get("error"):
                raise DeskError(reply["error"])
            if request["op"]!="window_end":
                self.desk.gate.check_enabled()
            return reply

    def close(self):
        if self.proc:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=0.4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()
            self.proc = None
