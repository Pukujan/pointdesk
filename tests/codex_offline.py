"""Optional macOS integration test: local Codex app-server and PointDesk --demo only."""
import base64
from itertools import count
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile


ARCHIVE = Path(__file__).resolve().parents[1] / os.environ.get("POINTDESK_TEST_BUILD", "dist") / "pointdesk.pyz"
SERVER = "pointdesk"


def verify(proc, cwd):
    ids = count(1)

    def call(method, **params):
        msg = {"method": method, "params": params}
        if method != "initialized":
            msg["id"] = next(ids)
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        if "id" not in msg:
            return
        for line in proc.stdout:
            reply = json.loads(line)
            if reply.get("id") != msg["id"]:
                continue  # Ignore app-server notifications.
            if "error" in reply:
                raise RuntimeError(f"{method} failed with RPC code {reply['error']['code']}")
            return reply["result"]
        raise RuntimeError(f"Codex disconnected during {method}")

    def tool(name, **args):
        result = call("mcpServer/tool/call", threadId=thread, server=SERVER,
                      tool=name, arguments=args)
        if result.get("isError"):
            raise RuntimeError(f"{name} failed in demo mode")
        content = result["content"]
        text, = [item["text"] for item in content if item["type"] == "text"]
        return json.loads(text), [item for item in content if item["type"] == "image"]

    call("initialize", clientInfo={"name": "pointdesk_demo_test", "version": "1.0"})
    call("initialized")
    thread = call("thread/start", cwd=cwd, ephemeral=True, sandbox="read-only",
                  approvalPolicy="never")["thread"]["id"]
    servers = call("mcpServerStatus/list", threadId=thread, serverName=SERVER)["data"]
    tools = next((s["tools"] for s in servers if s["name"] == SERVER), {})
    for name in ("screen_snapshot", "desktop_action", "workspace_inspect", "workspace_action"):
        if not tools.get(name, {}).get("description", "").startswith("DEMO."):
            raise RuntimeError(f"Refusing to proceed without the demo version of {name}")

    frame, images = tool("screen_snapshot", mode="current", for_action=True)
    if frame.get("synthetic") is not True or not frame.get("frame_id"):
        raise RuntimeError("Expected a reserved synthetic frame")
    image, = images
    jpeg = base64.b64decode(image["data"], validate=True)
    if (image["mimeType"] != "image/jpeg" or not jpeg.startswith(b"\xff\xd8\xff")
            or not jpeg.endswith(b"\xff\xd9")):
        raise RuntimeError("Expected a complete JPEG from the synthetic frame")
    result, _ = tool("desktop_action", action="click", frame_id=frame["frame_id"])
    if (result.get("action") != "click" or result.get("simulated") is not True
            or result.get("input_sent") is not False):
        raise RuntimeError("Expected a simulated click with no input sent")
    apps, _ = tool("workspace_inspect", action="list", query="sample")
    app, = apps["apps"]
    result, _ = tool("workspace_action", action="launch", app=app["app"])
    if not result.get("simulated") or result.get("input_sent") is not False:
        raise RuntimeError("Expected a simulated launch")
    print("PASS: Codex discovered four demo tools, received a JPEG, simulated a click and launched a mock app.")


def timeout(*_):
    raise TimeoutError("Codex smoke test timed out")


def main():
    if sys.platform != "darwin" or not shutil.which("codex"):
        print("SKIP: requires macOS and the Codex CLI")
        return
    if not ARCHIVE.is_file() or not ARCHIVE.with_name("pointdesk-native").is_file():
        raise SystemExit("Run python3 build.py first")
    with tempfile.TemporaryDirectory() as root:
        env = dict(PATH=os.environ["PATH"], HOME=root, CODEX_HOME=root, TMPDIR=root)
        args = json.dumps(["-I", str(ARCHIVE), "--demo"], ensure_ascii=False)
        cmd = ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)",
               "codex", "app-server", "--stdio", "-c", 'cli_auth_credentials_store="file"',
               "-c", 'mcp_oauth_credentials_store="file"',
               "-c", f'mcp_servers.{SERVER}.command="/usr/bin/python3"',
               "-c", f"mcp_servers.{SERVER}.args={args}",
               "-c", f"mcp_servers.{SERVER}.required=true"]
        with subprocess.Popen(cmd, cwd=root, env=env, text=True, start_new_session=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            signal.signal(signal.SIGALRM, timeout)
            signal.alarm(30)
            try:
                verify(proc, root)
            finally:
                signal.alarm(0)
                proc.stdin.close()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)


if __name__ == "__main__":
    main()
