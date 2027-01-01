"""Opt-in Mac integration run. Uses a generated question, real installed
speech assets and a named test preset in a private build, no live input.
Usage: python3 -IB tests/mac_voice_start.py path/PointDesk.app nano output
"""
import argparse
import json
import os
import pathlib
import plistlib
import platform
import shutil
import subprocess
import wave

Path = pathlib.Path
source = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("built", type=Path)
parser.add_argument("preset", choices=["nano", "flash"])
parser.add_argument("output", type=Path)


def run(*args):
    subprocess.run(args, check=True, timeout=120)


def main():
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    bundle = root / "Voice Test.app" / "Contents"
    mac = bundle / "MacOS"
    mac.mkdir(parents=True)
    resources = bundle / "Resources"
    shutil.copytree(args.built / "Contents/Resources", resources)
    live = resources / "live"
    # A separate root is mandatory for BOTH setup and subsequent worker launches.
    (live / "worker.cjs").rename(live / "implementation.cjs")
    store = root / "assistant"
    (live / "worker.cjs").write_text(
        "require('./implementation.cjs').main(" + json.dumps(str(store)) + ");\n")
    info = dict(CFBundleExecutable="Check", CFBundleIdentifier="local.pointdesk.test.voice",
                CFBundleName="Voice Test", CFBundlePackageType="APPL", LSBackgroundOnly=True)
    (bundle / "Info.plist").write_bytes(plistlib.dumps(info))
    run(shutil.which("node") or str(Path.home() / ".local/node/bin/node"), "-e", """
        const dir = process.argv[1], {Store}=require(dir+'/store.cjs');
        const {apiProfile,profileId}=require(dir+'/models.cjs');
        const store=new Store(process.argv[2]);
        const ids=['nano','flash'].map(preset=>{
          const p=apiProfile({preset}),id=profileId(p);
          store.write(id,p);
          return id;
        });
        store.write('preferences',{ids,control:false,visual:false});
    """, live, store)
    run("/usr/bin/say", "-v", "Samantha", "-r", "176", "-o", root / "sample.aiff",
        "What is twenty one times three? Answer with just the number.")
    run("/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1",
        root / "sample.aiff", root / "speech.wav")
    with wave.open(str(root / "speech.wav"), "rb") as f:
        (root / "speech.pcm").write_bytes(f.readframes(f.getnframes()))
    files = ["Live", "LiveCard", "Pill", "Access", "Speech", "Transcription", "Setup"]
    run("xcrun", "swiftc", "-parse-as-library", "-swift-version", "5",
        "-target", platform.machine() + "-apple-macosx14.0",
        *(source / "native/menu" / (name + ".swift") for name in files),
        source / "tests/mac_voice_start.swift", "-o", mac / "Check")
    run(mac / "Check", args.preset)
    saved = json.loads((store / "preferences.json").read_text())
    assert saved["current"] == saved["ids"][int(args.preset == "flash")]
    assert saved["control"] and saved["visual"]
    assert saved["accessById"][saved["current"]] == {"control": True, "visual": True}
    assert (os.stat(store).st_mode & 0o077) == 0


if __name__ == "__main__":
    main()
