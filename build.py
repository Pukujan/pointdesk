"""Build a portable PointDesk distribution from source. No downloads."""
import argparse
from pathlib import Path
import platform
import subprocess
import sys
import os
import tempfile
import zipapp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="also install for this user")
    parser.add_argument("--client", choices=["codex", "antigravity", "claude-code", "cursor", "claude-desktop"])
    parser.add_argument("--allow-app", action="append", default=[])
    parser.add_argument("--foreground", action="store_true")
    parser.add_argument("--workspace", action="store_true")
    parser.add_argument("--exclude-app", action="append", default=[])
    parser.add_argument("--out", help="Output directory, defaults to dist")
    opts = parser.parse_args()
    if (opts.client or opts.allow_app or opts.foreground or opts.workspace or opts.exclude_app) and not opts.install:
        parser.error("Client settings only apply with --install")
    if (opts.allow_app or opts.foreground or opts.workspace or opts.exclude_app) and not opts.client:
        parser.error("Input must be scoped to a client")
    if sys.version_info < (3, 9):
        parser.error("Use Python 3.9 or newer")
    root = Path(__file__).resolve().parent
    os.chdir(root)
    dist = (root / (opts.out or "dist")).resolve()
    dist.mkdir(exist_ok=True)
    archive = dist / "pointdesk.pyz"
    with tempfile.TemporaryDirectory(dir=dist) as temp:
        work = Path(temp)
        if sys.platform == "darwin":
            binary = "pointdesk-native"
            slices = [work / arch for arch in ("arm64", "x86_64")]
            for output in slices:
                subprocess.run(["xcrun", "swiftc", "-parse-as-library", "-swift-version", "5",
                                "-target", output.name + "-apple-macosx14.0", "-O", "native/Mac.swift",
                                "-o", str(output)], check=True)
            subprocess.run(["xcrun", "lipo", "-create", *map(str, slices), "-output", str(work / binary)], check=True)
            subprocess.run(["codesign", "--force", "--sign", "-", "--identifier", "local.pointdesk.native",
                            str(work / binary)], check=True)
        elif sys.platform == "win32" and platform.machine().upper() in ("AMD64", "X86_64"):
            binary = "pointdesk-native.exe"
            framework = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319"
            compiler = framework / "csc.exe"
            refs = ["System.Drawing", "System.Windows.Forms", "System.Web.Extensions",
                    "UIAutomationClient", "UIAutomationTypes", "WindowsBase"]
            subprocess.run([str(compiler), "/nologo", "/target:exe", "/platform:x64", "/optimize+",
                            "/lib:" + str(framework / "WPF"), *["/r:" + r + ".dll" for r in refs],
                            "/out:" + str(work / binary), str(root / "native" / "Windows.cs")], check=True)
        else:
            parser.error("Build on macOS 14+ or Windows x64")
        zipapp.create_archive(root / "pointdesk", work / archive.name,
                              filter=lambda p: p.suffix == ".py", compressed=True)
        (work / binary).replace(dist / binary)
        (work / archive.name).replace(archive)
    print("Built", archive, flush=True)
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
