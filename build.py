"""Build a portable PointDesk distribution from source. No downloads."""
import argparse
from pathlib import Path
import platform
import plistlib
import subprocess
import shutil
import sys
import os
import tempfile
import zipapp
import zipfile


def universal(work, output, sources):
    slices = []
    for arch in ("arm64", "x86_64"):
        part = work / (output.name + "-" + arch)
        subprocess.run(["xcrun", "swiftc", "-parse-as-library", "-swift-version", "5",
                        "-target", arch + "-apple-macosx14.0", "-O", *sources,
                        "-o", str(part)], check=True)
        slices.append(part)
    subprocess.run(["xcrun", "lipo", "-create", *slices, "-output", output], check=True)


def build_mac(work, presets=None):
    helper = work / "pointdesk-native"
    universal(work, helper, ["native/Mac.swift"])
    subprocess.run(["codesign", "--force", "--sign", "-", "--identifier",
                    "local.pointdesk.native", helper], check=True)

    app = work / "PointDesk.app"
    contents = app / "Contents"
    executable = contents / "MacOS/PointDesk"
    resources = contents / "Resources"
    executable.parent.mkdir(parents=True)
    resources.mkdir()
    for name in ("setup", "live"):
        shutil.copytree(Path("native") / name, resources / name, ignore=shutil.ignore_patterns(".*", "presets.json"))
    if presets:
        shutil.copyfile(presets, resources / "live/presets.json")
    (resources / "LICENSE").write_bytes(Path("LICENSE").read_bytes())
    info = dict(CFBundleIdentifier="local.pointdesk.controls", CFBundleName="PointDesk",
                CFBundleExecutable="PointDesk", CFBundlePackageType="APPL",
                CFBundleVersion="0.6.2", CFBundleShortVersionString="0.6.2",
                CFBundleIconFile="PointDesk.icns", LSMinimumSystemVersion="14.0",
                NSMicrophoneUsageDescription="PointDesk uses your microphone only for Live or when you choose to record narration for agent review.",
                NSHighResolutionCapable=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    universal(work, executable, sorted(Path("native/menu").glob("*.swift")))
    iconset = work / "PointDesk.iconset"
    iconset.mkdir()
    subprocess.run([executable, "--iconset", iconset], check=True, timeout=30)
    subprocess.run(["xcrun", "iconutil", "-c", "icns", "-o",
                    resources / info["CFBundleIconFile"], iconset], check=True)
    return helper, app


def build_windows(work):
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319"
    compiler = framework / "csc.exe"
    shared = ["System.Drawing", "System.Windows.Forms", "System.Web.Extensions"]
    helper = work / "pointdesk-native.exe"
    app = work / "PointDesk.exe"
    for target, source, output, refs in [
        ("exe", "Windows.cs", helper, shared + ["UIAutomationClient", "UIAutomationTypes", "WindowsBase"]),
        ("winexe", "Tray.cs", app, shared),
    ]:
        subprocess.run([compiler, "/nologo", "/target:" + target, "/platform:x64", "/optimize+",
                        "/lib:" + str(framework / "WPF"), *["/r:" + r + ".dll" for r in refs],
                        "/out:" + str(output), Path("native") / source], check=True)
    return helper, app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="also install for this user")
    parser.add_argument("--client", choices=["codex", "antigravity", "claude-code", "cursor", "claude-desktop"])
    parser.add_argument("--allow-app", action="append", default=[])
    parser.add_argument("--foreground", action="store_true")
    parser.add_argument("--workspace", action="store_true")
    parser.add_argument("--exclude-app", action="append", default=[])
    parser.add_argument("--out", help="Output directory, defaults to dist")
    parser.add_argument("--presets", type=Path, help="Optional local connection labels and models. Never put keys here.")
    opts = parser.parse_args()
    if opts.presets:
        import json
        for item in json.loads(opts.presets.read_text()):
            if not {"id","name","base","model"} <= item.keys() <= {"id","name","base","model","vault"}:
                parser.error("Use name, id, base, model and an optional vault label only.")
    if (opts.client or opts.allow_app or opts.foreground or opts.workspace or opts.exclude_app) and not opts.install:
        parser.error("Client settings only apply with --install")
    if (opts.allow_app or opts.foreground or opts.workspace or opts.exclude_app) and not opts.client:
        parser.error("Input must be scoped to a client")
    if sys.version_info < (3, 9):
        parser.error("Use Python 3.9 or newer")
    root = Path(__file__).resolve().parent
    os.chdir(root)
    dist = (root / (opts.out or "dist")).resolve()
    dist.mkdir(parents=True, exist_ok=True)
    archive = dist / "pointdesk.pyz"
    with tempfile.TemporaryDirectory(dir=dist) as temp:
        work = Path(temp)
        if sys.platform == "darwin":
            helper, app = build_mac(work, opts.presets)
        elif sys.platform == "win32" and platform.machine().upper() in ("AMD64", "X86_64"):
            helper, app = build_windows(work)
        else:
            parser.error("Build on macOS 14+ or Windows x64")
        zipapp.create_archive(root / "pointdesk", work / archive.name,
                              filter=lambda p: p.suffix in (".py", ".cjs") and p.name != "agent_chrome.cjs", compressed=True)
        with zipfile.ZipFile(work / archive.name, "a", zipfile.ZIP_DEFLATED) as runtime:
            runtime.write(root / "LICENSE", "LICENSE")
        if app.is_dir():
            resources = app / "Contents/Resources"
            for f in (helper, work / archive.name):
                shutil.copy2(f, resources / f.name)
            subprocess.run(["codesign", "--force", "--sign", "-", app], check=True)
        # macOS cannot rename over a nonempty bundle. Keep the previous one until
        # its complete, signed replacement is ready on the same volume.
        destination = dist / app.name
        previous = work / "previous.app"
        if app.is_dir() and destination.is_dir():
            destination.replace(previous)
        try:
            app.replace(destination)
        except OSError:
            if previous.exists():
                previous.replace(destination)
            raise
        helper.replace(dist / helper.name)
        (work / archive.name).replace(archive)
    print("Built", archive, "and", destination, flush=True)
    if opts.install:
        cmd = [sys.executable, "-I", str(archive), "install"]
        if opts.client:
            cmd += ["--client", opts.client]
        if opts.foreground:
            cmd.append("--foreground")
        if opts.workspace:
            cmd.append("--workspace")
        for app in opts.exclude_app:
            cmd += ["--exclude-app", app]
        for app in opts.allow_app:
            cmd += ["--allow-app", app]
        subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
