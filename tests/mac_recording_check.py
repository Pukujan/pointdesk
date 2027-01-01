"""Validate the latest private check from the installed app. Never start capture."""
import json
from pathlib import Path
import plistlib


def verify(rows, version):
    runs = [row["run"] for row in rows if row.get("diagnostic") is True]
    if not runs:
        raise ValueError("No private Record check in the timing log.")
    events = [row for row in rows if row["run"] == runs[-1]]
    if any(row.get("scope") != "display" or row.get("microphone") is not False
           or row.get("version") != version or row.get("diagnostic") is not True for row in events):
        raise ValueError("Expected the installed version, full display, private check and no microphone.")
    stages = [row["stage"] for row in events]
    if "accessDenied" in stages:
        raise ValueError("macOS denied the installed recorder access to the display.")
    # A keyframe can arrive just before startCapture returns on a busy screen.
    required = ["start", "display", "bridge", "encoder", "streamStart",
                "streamReady", "recording", "checkPassed", "discard"]
    if stages.count("firstFrame") != 1 or [s for s in stages if s != "firstFrame"] != required:
        raise ValueError("Incomplete or failed recording check.")
    if not stages.index("streamStart") < stages.index("firstFrame") < stages.index("recording"):
        raise ValueError("Recording was announced before the first stored frame.")
    first, passed, discarded = events[stages.index("firstFrame")], events[-2], events[-1]
    if (first["frames"] != 1 or first["encoded_bytes"] <= 0 or passed["frames"] < 2
            or passed["encoded_bytes"] <= first["encoded_bytes"]
            or not 0 <= first["elapsed_ms"] < passed["elapsed_ms"] <= discarded["elapsed_ms"]):
        raise ValueError("Missing video or invalid timing metadata.")
    return dict(version=version, started=events[0]["at"], first_frame_ms=first["elapsed_ms"],
                frames=passed["frames"], encoded_bytes=passed["encoded_bytes"],
                cleared_ms=discarded["elapsed_ms"])


if __name__ == "__main__":
    root = Path.home()
    app = root / "Applications/PointDesk.app/Contents"
    version = plistlib.loads((app / "Info.plist").read_bytes())["CFBundleShortVersionString"]
    directory = root / ".pointdesk/timings"
    rows = []
    for name in ("recording.jsonl.1", "recording.jsonl"):
        path = directory / name
        if path.is_file():
            rows.extend(json.loads(line) for line in path.read_bytes().splitlines())
    print(json.dumps(verify(rows, version), indent=2))
