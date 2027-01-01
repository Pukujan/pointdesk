"""Optional macOS integration test. Launches only a temporary AppKit sample.

Run manually after building PointDesk. Requires existing Accessibility access.
The regular sample app may appear in the Dock. No global input. The optional
--fixture-capture builds a test-only helper limited to the sample window.
"""
import argparse
import base64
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
import zipapp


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


def exercise(root, server, fixture_capture=False):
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
        if (root / "fixture-active").exists():
            raise RuntimeError("The sample took focus. Stopped the background test.")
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

    def workspace(action, *, reject=None, **values):
        check()
        if observer.poll() is not None or (root / "closed").exists():
            raise RuntimeError("Sample is no longer running.")
        write = action in ("set_text", "press", "press_sequence", "quit")
        reply = rpc("tools/call", name="workspace_action" if write else "workspace_inspect",
                    arguments=dict(values, action=action, app=bundle_id))
        check()
        data = json.loads(reply["content"][0]["text"])
        if reject is not None:
            if not reply.get("isError") or reject not in data.get("error", ""):
                raise RuntimeError(f"Expected the sample to reject {action} with {reject!r}")
            return
        if reply.get("isError") or data.get("simulated") or (write and data.get("ok") is not True):
            raise RuntimeError(f"Sample {action} failed: {data.get('error', 'unexpected reply')}")
        return data

    # The server's HOME is the disposable sample directory. No changes to
    # the user's logging choice, and no user logs read by this test.
    diagnostics = root / ".pointdesk" / "timings"
    diagnostics.mkdir(parents=True, mode=0o700)
    (diagnostics / "enabled").touch(mode=0o600)
    signal.alarm(10)
    rpc("initialize", protocolVersion="2025-06-18", capabilities={},
        clientInfo={"name": "pointdesk_background_test", "version": "1"})
    rpc("notifications/initialized")
    tools = {t["name"]: t["inputSchema"] for t in rpc("tools/list")["tools"]}
    if not {"workspace_action", "workspace_inspect"} <= tools.keys():
        raise RuntimeError("Expected a PointDesk build with workspace tools.")
    actions = tools["workspace_action"]["properties"]["action"]["enum"]
    browser = "scope" in tools["workspace_inspect"]["properties"]
    if browser:
        (root / "browser").touch()
    if fixture_capture:
        (root / "capture").touch()
    signal.alarm(0)
    launcher = build_sample(root, bundle_id)
    with subprocess.Popen([str(launcher), "--launch"], cwd=root) as observer:
        signal.alarm(20)
        try:
            wait_for("bound", "ready")
            if fixture_capture:
                for reserve in (False, True):
                    start = time.monotonic()
                    reply = rpc("tools/call", name="screen_snapshot",
                                arguments={"mode": "current", "for_action": reserve})
                    check()
                    info = json.loads(reply["content"][0]["text"])
                    if reply.get("isError"):
                        raise RuntimeError("Sample capture failed: " + info["error"])
                    if (info["synthetic"] or ("frame_id" in info) != reserve or
                            max(info["width"], info["height"]) > 1920 or
                            not reply["content"][1]["data"].startswith("/9j/")):
                        raise RuntimeError("Missing sample image or wrong reservation state.")
                    elapsed = round((time.monotonic() - start)*1000)
                    image = base64.b64decode(reply["content"][1]["data"], validate=True)
                    if subprocess.run([str(launcher), "--check-image"], input=image, timeout=3).returncode:
                        raise RuntimeError("The sample's green field was missing from the JPEG.")
                    print("PASS: Sample-only capture", "warm" if reserve else "cold",
                          elapsed, "ms")
            windows = workspace("windows")["windows"]
            if (len(windows) != 1 or windows[0]["title"] != "PointDesk " + root.name[:8]
                    or windows[0]["minimized"] or not windows[0]["id"]):
                raise RuntimeError("Refusing a window other than the unique sample.")
            window = windows[0]["id"]
            labels = [item["label"] for item in workspace("controls", window=window)["controls"]]
            if labels.count("Sample text") != 1 or labels.count("Check sample") != 1:
                raise RuntimeError("Expected exactly one sample field and button.")
            workspace("set_text", window=window, label="Sample text", background=False, text="sample-" + root.name[-8:])
            workspace("press", window=window, label="Check sample")
            wait_for("verified")
            buttons = ["1", "5", "0", "0", "0", "Add", "5", "0", "0", "0", "Equals"]
            start = time.monotonic()
            if "press_sequence" in actions:
                result = workspace("press_sequence", labels=buttons)
                assert result["pressed"] == len(buttons)
            else:
                for name in buttons:
                    workspace("press", window=window, label=name)
            wait_for("sequence-ok")
            print("11 verified keypad presses took", round(1000*(time.monotonic()-start)), "ms",
                  "(single request)" if "press_sequence" in actions else "(individual requests)")
            if browser:
                wait_for("browser-ready")
                if not workspace("controls", window=window)["truncated"]:
                    raise RuntimeError("Missing oversized synthetic page.")
                toolbar = dict(window=window, scope="toolbar")
                page = dict(window=window, scope="web")
                bar = workspace("controls", **toolbar)
                if bar["truncated"] or not {"Address and search bar", "New Tab"} <= {
                        item["label"] for item in bar["controls"]}:
                    raise RuntimeError("Expected the complete native toolbar.")
                workspace("press", window=window, label="New Tab", reject="Multiple enabled")
                workspace("press", **page, role="link", label="Repeated", reject="Multiple enabled")
                workspace("press", **page, role="link", label="Allow", reject="No enabled link")
                workspace("press", **toolbar, label="Show all posts", reject="No enabled button")
                workspace("press", **page, label="Show all experiences", reject="No enabled button")
                workspace("set_text", **toolbar, label="Address and search bar", role="field",
                          text="https://sample.invalid/")
                workspace("press", **toolbar, label="New Tab")
                wait_for("tab")
                for label, role, event in [("Show all posts", "button", "posts"),
                                           ("Show all experiences", "link", "experiences")]:
                    match = workspace("controls", **page, label=label, role=role)
                    if match["truncated"] or match["controls"] != [dict(label=label, role=role)]:
                        raise RuntimeError("Expected one exact enabled page control.")
                    workspace("press", **page, label=label, role=role)
                    wait_for(event)
                print("PASS: Long page, toolbar, button, link, protected and duplicate targets.")
            if "quit" in actions:
                workspace("quit")
            else:
                (root / "stop").touch()
            wait_for("closed")
            if observer.wait(timeout=4):
                raise RuntimeError("Sample observer failed.")
            check()
            if browser:
                raw = (diagnostics / "actions.jsonl").read_text()
                entries = [json.loads(line) for line in raw.splitlines()]
                scans = {entry.get("control_scan") for entry in entries}
                if not {"unique", "ambiguous", "truncated", "missing"} <= scans:
                    raise RuntimeError("Missing diagnostic outcomes for native lookups.")
                if any(s in raw for s in ("Show all", "New Tab", "sample.invalid", bundle_id, window)):
                    raise RuntimeError("Private sample data appeared in the timing log.")
                if fixture_capture:
                    captures = [row for row in entries if row["operation"] == "screen_snapshot.current"]
                    if len(captures) != 2 or not all({"source_ms", "frame_ms", "encode_ms"} <= row.keys()
                                                     for row in captures):
                        raise RuntimeError("Missing capture-stage diagnostics.")
                print("PASS: Diagnostic outcomes and redaction.")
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
    parser.add_argument("--fixture-capture", action="store_true",
                        help="Compile from source with only the temporary window available to ScreenCaptureKit.")
    options = parser.parse_args()
    archive = options.app_path.resolve()
    if sys.platform != "darwin":
        print("SKIP: requires macOS")
        return
    if os.geteuid() == 0:
        parser.error("Run as a regular user.")
    if not options.fixture_capture and (not archive.is_file() or not archive.with_name("pointdesk-native").is_file()):
        parser.error("Build PointDesk first or supply --app-path /path/to/pointdesk.pyz")
    signal.signal(signal.SIGALRM, timeout)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve() / str(uuid.uuid4())
        root.mkdir(mode=0o700)
        if options.fixture_capture:
            source = Path(__file__).resolve().parents[1]
            archive = root / "pointdesk.pyz"
            helper = root / "pointdesk-native"
            zipapp.create_archive(source / "pointdesk", archive,
                                  filter=lambda p: p.suffix in (".py", ".cjs"))
            subprocess.run(["xcrun", "swiftc", "-parse-as-library", "-swift-version", "5",
                            "-D", "POINTDESK_FIXTURE_ONLY", str(source / "native/Mac.swift"),
                            str(source / "tests/mac_fixture_filter.swift"), "-o", str(helper)],
                           check=True, timeout=90)
        env = dict(PATH=os.defpath, HOME=str(root), TMPDIR=str(root))
        with subprocess.Popen(["/usr/bin/python3", "-I", str(archive), "--workspace"],
                              cwd=root, env=env, text=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as server:
            try:
                exercise(root, server, options.fixture_capture)
            finally:
                signal.alarm(0)
                server.stdin.close()
                try:
                    server.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    server.terminate()


if __name__ == "__main__":
    main()
