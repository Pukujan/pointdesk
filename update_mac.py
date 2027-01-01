"""Check or replace a running, locally signed PointDesk.app without changing TCC or MCP."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
APP = Path.home() / "Applications/PointDesk.app"
DATA = Path.home() / ".pointdesk"
PRESETS = Path("Contents/Resources/live/presets.json")
PREFS = DATA / "assistant/preferences.json"
STATUS = DATA / "health/mac-access.json"
FLAGS = ("accessibility", "keyboard", "screen", "microphone")
ID = "local.pointdesk.controls"
SIGN = "/usr/bin/codesign"


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def run(*args, timeout=30):
    return subprocess.run(args, check=True, timeout=timeout, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT).stdout


def optional(path):
    require(not path.is_symlink(), "Unexpected symlink in PointDesk settings")
    return path.read_bytes() if path.exists() else None


def version(value):
    require(isinstance(value, str) and re.fullmatch(r"\d+\.\d+\.\d+", value), "Bad app version")
    return tuple(map(int, value.split(".")))


def identity(app):
    require(app.is_dir() and not app.is_symlink(), "Expected a local app bundle")
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    require(info["CFBundleIdentifier"] == ID and info["CFBundleExecutable"] == "PointDesk",
            "Wrong app identity")
    name = info["CFBundleShortVersionString"]
    version(name)
    rule = run(SIGN, "-dr-", app).partition("designated => ")[2].strip()
    pattern = 'identifier "' + re.escape(ID) + r'" and certificate leaf = H"[0-9a-fA-F]{40}"'
    require(re.fullmatch(pattern, rule), "Missing stable PointDesk signing identity")
    run(SIGN, "--verify", "--all-architectures", "--strict", "--deep", "-R=" + rule, app)
    return name, rule


def running_hash(pid, app=APP):
    digest = ctypes.create_string_buffer(20)
    require(ctypes.CDLL(None).csops(pid, 5, digest, 20) == 0, "Failed to read running signature")
    signed = run(SIGN, "-dvvv", "--arch", platform.machine(), app / "Contents/MacOS/PointDesk")
    require("CDHash=" + digest.raw.hex() in signed, "Running binary differs from the installed copy")
    return digest.raw.hex()


def check_report(report, status, name, since):
    require(report.get("pid") == status["pid"] and report.get("version") == name
            and since <= report.get("time", 0) <= time.time(), "Stale or unrelated permission report")
    require(report.get("enabled") is status["enabled"] and report.get("busy") is False,
            "PointDesk is in use or access changed")
    flags = report.get("grants", {})
    require(all(type(flags.get(key)) is bool for key in FLAGS), "Incomplete permission report")
    return flags


def regressions(before, after):
    return [k for k in FLAGS if before.get(k) and not after[k]]


def observe(monitor, status, name):
    started = time.time()
    run(monitor, "refresh")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        raw = optional(STATUS)
        if raw:
            report = json.loads(raw)
            if report.get("time", 0) >= started:
                return check_report(report, status, name, started)
        time.sleep(.1)
    raise RuntimeError("PointDesk did not return a fresh permission report")


def idle(monitor):
    status = json.loads(run(monitor, "status"))
    require(status["ready"] and not status["busy"], "PointDesk has an active task or open window")
    require(not (DATA / "replay/agent.sock").exists(), "Recording is in use")
    children = run("/bin/ps", "-axo", "ppid=").split()
    require(str(status["pid"]) not in children, "PointDesk still has a running worker")
    lock = DATA / "input.lock"
    if lock.exists():
        import fcntl
        with os.fdopen(os.open(lock, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            require(not f.read(1), "PointDesk has a pending input")
    return status


def exchange(left, right):
    # RENAME_SWAP on the same filesystem. There is never a missing bundle.
    if ctypes.CDLL(None, use_errno=True).renamex_np(os.fsencode(left), os.fsencode(right), 2):
        raise OSError(ctypes.get_errno(), "PointDesk exchange failed")


def launch(monitor, previous):
    if previous["enabled"]:
        run(monitor, "restore-enabled")
    run("/usr/bin/open", "-g", APP)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            if json.loads(run(monitor, "status"))["ready"]:
                break
        except subprocess.CalledProcessError as e:
            if e.returncode != 2:
                raise
        time.sleep(.2)
    else:
        raise RuntimeError("PointDesk did not finish launching")
    time.sleep(1)
    state = idle(monitor)
    require(state["pid"] != previous["pid"] and
            all(state[key] == previous[key] for key in ("enabled", "paused")),
            "The app did not preserve the previous access state")
    print("Verified running app", state, "CDHash", running_hash(state["pid"]), flush=True)
    return state


def stop(monitor, state):
    require(idle(monitor) == state, "PointDesk changed before the restart")
    run(monitor, str(state["pid"]), "stop")


def replace(monitor, candidate, old, new, state, settings, baseline):
    stop(monitor, state)
    swapped = False
    try:
        require(optional(PREFS) == settings, "Settings changed during quit")
        exchange(APP, candidate)
        swapped = True
        require(identity(APP) == new, "Installed version mismatch")
        current = launch(monitor, state)
        after = observe(monitor, current, new[0])
        require(optional(PREFS) == settings, "Voice settings changed during launch")
        lost = regressions(baseline, after)
        require(not lost, "Lost permission after restart: " + ", ".join(lost))
        require(idle(monitor) == current, "App changed during verification")
        print("Running app permissions", after)
        if not after["accessibility"] or not after["keyboard"]:
            print("Mac control needs attention. Open Fix access in PointDesk.")
    except BaseException:
        # Do not quit a new session if someone started work during launch.
        print("Update did not verify. Checking whether the previous app can be restored.", flush=True)
        try:
            active = idle(monitor)
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 2:
                raise
        else:
            require(swapped and identity(APP) == new, "Unexpected running app. Backup retained.")
            running_hash(active["pid"])
            stop(monitor, active)
        if swapped:
            exchange(APP, candidate)
        require(identity(APP) == old, "Cannot verify previous app")
        restored = launch(monitor, state)
        if version(old[0]) >= (0, 6, 9):
            print("Restored app permissions", observe(monitor, restored, old[0]))
        print("Restored PointDesk", old[0], flush=True)
        raise


def back_up(was, now, settings):
    backup = Path(tempfile.mkdtemp(dir=DATA, prefix="before-" + now + "-"))
    archive = backup / ("PointDesk-" + was + ".zip")
    run("/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", APP, archive)
    run("/usr/bin/unzip", "-tq", archive)
    if settings is not None:
        with open(backup / "preferences.json", "xb", opener=lambda p, f: os.open(p, f, 0o600)) as file:
            file.write(settings)
    print("Verified backup", archive, flush=True)
    return backup


def update(source, install, required):
    old = identity(APP)
    new = identity(source)
    require(old[1] == new[1], "Update refused because the signing identity changed")
    require(version(new[0]) > version(old[0]) >= (0, 6, 8), "Expected a newer signed local build")
    require(optional(source / PRESETS) == optional(APP / PRESETS), "The update would change model presets")
    with tempfile.TemporaryDirectory(dir=APP.parent, prefix=".pointdesk-update-") as tmp:
        monitor = Path(tmp) / "monitor"
        run("/usr/bin/xcrun", "swiftc", "-parse-as-library", "-swift-version", "5",
            ROOT / "native/menu/Access.swift", ROOT / "native/menu/Permissions.swift",
            ROOT / "native/UpdateMonitor.swift", "-o", monitor, timeout=120)
        state = idle(monitor)
        print("Current app", old[0], state, "CDHash", running_hash(state["pid"]))
        settings = optional(PREFS)
        baseline = dict.fromkeys(required, True)
        if version(old[0]) >= (0, 6, 9):
            grants = observe(monitor, state, old[0])
            print("Current permissions", grants)
            baseline.update({k: v for k, v in grants.items() if v})
        else:
            print("0.6.8 predates in-app health checks. Required grants:", list(required))
        candidate = Path(tmp) / "PointDesk.app"
        run("/usr/bin/ditto", source, candidate)
        require(identity(candidate) == new and optional(candidate / PRESETS) == optional(APP / PRESETS),
                "Staged app failed verification")
        print("Verified matching signing requirements and presets for", new[0], flush=True)
        if not install:
            print("Preflight only. No app changes.")
            return
        back_up(old[0], new[0], settings)
        require(optional(PREFS) == settings and identity(APP) == old, "Installation changed during backup")
        if version(old[0]) >= (0, 6, 9):
            baseline.update({k: True for k, v in observe(monitor, state, old[0]).items() if v})
        replace(monitor, candidate, old, new, state, settings, baseline)


def from_source(install, required):
    # Keep personal connection presets out of the distributable dist/ directory.
    identity(APP)
    with tempfile.TemporaryDirectory(prefix="pointdesk-build-") as tmp:
        args = [sys.executable, "-IB", ROOT / "build.py", "--out", tmp]
        if optional(APP / PRESETS) is not None:
            args.extend(["--presets", APP / PRESETS])
        run(*args, timeout=600)
        update(Path(tmp) / "PointDesk.app", install, required)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, nargs="?", help="Tested PointDesk.app. Omit to build privately from source.")
    parser.add_argument("--install", action="store_true", help="Back up, install, restart and verify")
    parser.add_argument("--require", choices=FLAGS, action="append", default=[])
    opts = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Only macOS supports this update flow")
    if opts.bundle:
        update(opts.bundle, opts.install, opts.require)
    else:
        from_source(opts.install, opts.require)
