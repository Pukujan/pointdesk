"""Optional macOS integration test. Launches only a temporary AppKit sample.

Run manually after building PointDesk. Requires existing Accessibility access.
The regular sample app may appear in the Dock. No screen capture or global input.
"""
import argparse
from itertools import count
import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid


def build_sample(root, bundle_id):
    launcher = root / "launch"
    app = root / "Sample.app"
    binary = app / "Contents/MacOS/Sample"
    binary.parent.mkdir(parents=True)
    subprocess.run(["xcrun", "swiftc", "-parse-as-library", "-swift-version", "5",
                    str(Path(__file__).with_name("mac_fixture.swift")), "-o", str(launcher)],
                   check=True, timeout=90)
    shutil.copy2(launcher, binary)
    info = dict(CFBundleIdentifier=bundle_id, CFBundleName="PointDesk Sample",
                CFBundleExecutable="Sample", CFBundlePackageType="APPL",
                CFBundleVersion="1", NSPrincipalClass="NSApplication")
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)],
                   check=True, timeout=10)
    return launcher


def exercise(root, server):
    bundle_id = "org.pointdesk.installer-sample." + root.name
    ids = count(1)

    def rpc(method, **params):
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        if method != "notifications/initialized":
            msg["id"] = next(ids)
        server.stdin.write(json.dumps(msg) + "\n")
        server.stdin.flush()
        if "id" not in msg:
            return
        for line in server.stdout:
            reply = json.loads(line)
            if reply.get("id") == msg["id"]:
                if "error" in reply:
                    raise RuntimeError(f"{method} failed")
                return reply["result"]
        raise RuntimeError("Workspace server disconnected. Check the --workspace build.")

    def check():
        if (root / "focus-changed").exists():
            raise RuntimeError("Focus changed. Stopped the background test.")
        if (root / "invalid-target").exists():
            raise RuntimeError("The sample is not the sole matching process.")
        if (root / "wrong-value").exists():
            raise RuntimeError("The button received the wrong field value.")

    def wait_for(*markers):
        while True:
            check()
            if all((root / name).exists() for name in markers):
                return
            if observer.poll() is not None:
                raise RuntimeError("Sample exited before " + ", ".join(markers))
            time.sleep(0.04)

    def workspace(action, **values):
        check()
        if observer.poll() is not None or (root / "closed").exists():
            raise RuntimeError("Sample is no longer running.")
        write = action in ("set_text", "press", "quit")
        reply = rpc("tools/call", name="workspace_action" if write else "workspace_inspect",
                    arguments=dict(values, action=action, app=bundle_id))
        check()
        data = json.loads(reply["content"][0]["text"])
        if reply.get("isError") or data.get("simulated") or (write and data.get("ok") is not True):
            raise RuntimeError(f"Sample {action} failed: {data.get('error', 'unexpected reply')}")
        return data

    signal.alarm(10)
    rpc("initialize", protocolVersion="2025-06-18", capabilities={},
        clientInfo={"name": "pointdesk_background_test", "version": "1"})
    rpc("notifications/initialized")
    tools = {t["name"]: t["inputSchema"] for t in rpc("tools/list")["tools"]}
    if not {"workspace_action", "workspace_inspect"} <= tools.keys():
        raise RuntimeError("Expected a PointDesk build with workspace tools.")
    actions = tools["workspace_action"]["properties"]["action"]["enum"]
    signal.alarm(0)
    launcher = build_sample(root, bundle_id)
    with subprocess.Popen([str(launcher), "--launch"], cwd=root) as observer:
        signal.alarm(20)
        try:
            wait_for("bound", "ready")
            windows = workspace("windows")["windows"]
            if (len(windows) != 1 or windows[0]["title"] != "PointDesk " + root.name[:8]
                    or windows[0]["minimized"] or not windows[0]["id"]):
                raise RuntimeError("Refusing a window other than the unique sample.")
            window = windows[0]["id"]
            labels = [item["label"] for item in workspace("controls", window=window)["controls"]]
            if labels.count("Sample text") != 1 or labels.count("Check sample") != 1:
                raise RuntimeError("Expected exactly one sample field and button.")
            workspace("set_text", window=window, label="Sample text", text="sample-" + root.name[-8:])
            workspace("press", window=window, label="Check sample")
            wait_for("verified")
            if "quit" in actions:
                workspace("quit")
            else:
                (root / "stop").touch()
            wait_for("closed")
            if observer.wait(timeout=4):
                raise RuntimeError("Sample observer failed.")
            check()
            print("PASS: Sample verified its background field and button, then exited without changing focus.")
        finally:
            signal.alarm(0)
            (root / "stop").touch()


def timeout(*_):
    raise TimeoutError("Background fixture timed out")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-path", type=Path, help="Path to the built pointdesk.pyz",
                        default=Path(__file__).resolve().parents[1] / "dist/pointdesk.pyz")
    archive = parser.parse_args().app_path.resolve()
    if sys.platform != "darwin":
        print("SKIP: requires macOS")
        return
    if os.geteuid() == 0:
        parser.error("Run as a regular user.")
    if not archive.is_file() or not archive.with_name("pointdesk-native").is_file():
        parser.error("Build PointDesk first or supply --app-path /path/to/pointdesk.pyz")
    signal.signal(signal.SIGALRM, timeout)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve() / str(uuid.uuid4())
        root.mkdir(mode=0o700)
        env = dict(PATH=os.defpath, HOME=str(root), TMPDIR=str(root))
        with subprocess.Popen(["/usr/bin/python3", "-I", str(archive), "--workspace"],
                              cwd=root, env=env, text=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as server:
            try:
                exercise(root, server)
            finally:
                signal.alarm(0)
                server.stdin.close()
                try:
                    server.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    server.terminate()


if __name__ == "__main__":
    main()
