"""Test the packaged MCP client against a synthetic Mac recorder. No real pixels."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix="pd-test-", dir="/tmp") as home:
    env = dict(os.environ, HOME=home)
    root = Path(home) / ".pointdesk"
    subprocess.run([sys.executable, "-I", sys.argv[2], "timings", "on"], env=env, check=True)
    host = subprocess.Popen([sys.argv[1], str(root)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, env=env)
    agent = subprocess.Popen([sys.executable, "-I", sys.argv[2], "--workspace"], env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def rpc(method, **params):
        agent.stdin.write(json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params)) + "\n")
        agent.stdin.flush()
        message = json.loads(agent.stdout.readline())
        assert "result" in message, str(message)[:250]
        return message["result"]

    def query(mode, error=False, **options):
        request = rpc("tools/call", name="screen_replay", arguments=dict(mode=mode, **options))
        meta = json.loads(request["content"][0]["text"])
        assert request["isError"] is error, str(meta)[:250]
        pictures = []
        for item in request["content"][1:]:
            assert item["type"] == "image" and item["mimeType"] == "image/jpeg"
            data = base64.b64decode(item["data"], validate=True)
            assert data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9")
            pictures.append(data)
        assert "frame_id" not in meta
        return meta, pictures

    try:
        for line in host.stdout:
            print(line.strip())
            if line.strip() == "READY":
                break
        else:
            raise RuntimeError("Fixture failed")
        init = rpc("initialize", protocolVersion="2025-06-18", clientInfo={"name": "test"})
        print("Packaged MCP", init["serverInfo"]["version"])
        tools = {t["name"]: t for t in rpc("tools/list")["tools"]}
        assert tools["screen_replay"]["annotations"]["readOnlyHint"]
        assert "press_sequence" in tools["workspace_action"]["inputSchema"]["properties"]["action"]["enum"]
        assert "press_sequence" in init["instructions"]
        status, images = query("status")
        assert status["state"] == "review" and status["elapsed"] == 4 and not images
        assert len(status["speech_ranges"]) == 1 and status["marks"] == [1.3]
        meta, marked = query("mark")
        assert len(marked) == 1 and meta["times"] == [1.3]
        meta, still = query("still", anchor="speech")
        assert len(still) == 1 and abs(meta["times"][0] - 2.05) < .05
        meta, frames = query("motion", seconds=3.5, count=7, ago=.2)
        assert len(set(frames)) == 7 and meta["times"][0] < 2 < meta["times"][-1]
        assert not list((root / "replay").glob("*.mp4"))
        paths = []
        for i in range(4):
            audio = bool(i % 2)
            meta, _ = query("clip", seconds=2.3, end=3.1, **({"audio": True} if audio else {}))
            path = Path(meta["clip"])
            assert path.parent == root / "replay" and path.stat().st_size > 512
            assert path.stat().st_mode & 0o777 == 0o600 and meta["audio"] is audio
            assert (b"soun" in path.read_bytes()) is audio
            paths.append(path)
        assert not paths[0].exists() and paths[-1].exists()
        query("still", end=55, error=True)
        query("mark", back=1, error=True)
        query("record", error=True)
        (root / "disabled").touch()
        query("status", error=True)
        (root / "disabled").unlink()
        host.stdin.write("expire\n")
        host.stdin.flush()
        assert host.wait(timeout=15) == 0
        print(host.stdout.read().strip())
        assert not any(p.exists() for p in paths)
        assert query("status")[0]["state"] == "off"
        query("clip", error=True)
        print("PASS: packaged stdio MCP, review, mark, voice, 7 frames, audio opt-in, limits, stop, offline")
    finally:
        agent.stdin.close()
        host.stdin.close()
        for process in (host, agent):
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    rows = [json.loads(line) for line in (root / "timings/actions.jsonl").read_text().splitlines()]
    assert any(row["operation"] == "screen_replay.motion" and row["replay_ms"] >= 0 for row in rows)
    assert any(row["operation"] == "screen_replay.invalid" and row["outcome"] == "error" for row in rows)
    assert not any(key in row for row in rows for key in ("audio", "clip", "images", "text", "arguments", "error"))
    print("PASS: replay diagnostics captured timings and failures without recording content")
