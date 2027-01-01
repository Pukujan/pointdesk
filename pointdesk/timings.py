"""Opt-in, bounded local timings. Never serialize MCP arguments or replies."""
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import stat
import time

# Per-user files shared by all the stdio processes. No telemetry or background worker.
LIMIT = 256 * 1024
FILES = ("previous.jsonl", "actions.jsonl")
CLIENTS = {"codex-mcp-client": "codex", "antigravity-client": "antigravity"}
STAGES = ("lookup_ms", "verify_ms", "dispatch_ms", "confirm_ms", "first_dispatch_ms", "execute_ms",
          "source_ms", "frame_ms", "encode_ms")
_current = ContextVar("pointdesk_request_timing", default=None)


def milliseconds(start, end):
    return round(max(0, end - start) * 1000, 2)


def begin_native(cold):
    event = _current.get()
    if event is not None:
        event["helper"] = "cold" if cold else "warm"
        event["prepare_ms"] = milliseconds(event["_start"], time.monotonic())
        return True
    return False


def native_result(stats):
    event = _current.get()
    if event is None or not isinstance(stats, dict):
        return
    for field in STAGES:
        value = stats.get(field)
        if type(value) in (int, float) and 0 <= value <= 120_000:
            event[field] = round(value, 2)
    count = stats.get("pressed")
    if type(count) is int and 0 <= count <= 32:
        event["pressed"] = count
    scan = stats.get("control_scan")
    if scan in ("truncated", "missing", "ambiguous", "unique"):
        event["control_scan"] = scan


def transport_failure(timeout, capture_stage=None):
    event = _current.get()
    if event is not None:
        event["transport"] = "timeout" if timeout else "disconnected"
        if capture_stage in ("startup", "source", "frame", "encode"):
            event["capture_stage"] = capture_stage


@contextmanager
def measure(stage):
    event = _current.get()
    if event is None:
        yield
        return
    start = time.monotonic()
    try:
        yield
    finally:
        event[stage] = milliseconds(start, time.monotonic())


def private_file(path):
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags, 0o600)
    meta = os.fstat(fd)
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or (os.name != "nt" and
            (meta.st_uid != os.geteuid() or meta.st_mode & 0o077)):
        os.close(fd)
        raise PermissionError("Timing file must be private.")
    return os.fdopen(fd, "ab", buffering=0)


class TimingLog:
    def __init__(self, root):
        self.folder = Path(root) / "timings"
        self.enabled = self.folder / "enabled"
        self.client = "other"
        self.session = secrets.token_hex(4)
        self.previous = None

    @contextmanager
    def locked(self):
        # Never take the desktop input lock or delay another client's action.
        meta = self.folder.lstat()
        if not stat.S_ISDIR(meta.st_mode) or (os.name != "nt" and
                (meta.st_uid != os.geteuid() or meta.st_mode & 0o077)):
            raise PermissionError("Timing directory must be private.")
        with private_file(self.folder / "write.lock") as handle:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def configure(self, command):
        if command == "on":
            self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        if not self.folder.exists():
            return False
        with self.locked():
            if command == "on":
                with private_file(self.enabled):
                    pass
            elif command == "off":
                self.enabled.unlink(missing_ok=True)
            elif command == "clear":
                for name in (*FILES, "voice.jsonl", "voice.jsonl.1", "recording.jsonl", "recording.jsonl.1"):
                    (self.folder / name).unlink(missing_ok=True)
            return self.enabled.is_file()

    def append(self, event):
        row = json.dumps(event, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"
        with self.locked():
            if not self.enabled.is_file():
                return
            path = self.folder / FILES[1]
            with private_file(path) as handle:
                if os.fstat(handle.fileno()).st_size + len(row) <= LIMIT:
                    handle.write(row)
                    return
            path.replace(self.folder / FILES[0])
            with private_file(path) as handle:
                handle.write(row)

    @contextmanager
    def request(self, packet, tools, start):
        method = packet.get("method") if isinstance(packet, dict) else None
        if method not in ("initialize", "tools/list", "tools/call") or packet.get("id") is None:
            yield None
            return
        params = packet.get("params")
        params = params if isinstance(params, dict) else {}
        if method == "initialize":
            info = params.get("clientInfo")
            name = info.get("name") if isinstance(info, dict) else None
            self.client = CLIENTS.get(name, "other") if isinstance(name, str) else "other"
        try:
            active = self.enabled.is_file()
        except OSError:
            active = False
        if not active:
            self.previous = None
            yield None
            return
        event = dict(_start=start, at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                     client=self.client, session=self.session, operation=method, outcome="error")
        if method == "tools/call":
            # Only known names and fixed enum members can reach the log. Never
            # guess which potentially sensitive keys to redact from a payload.
            name = params.get("name")
            tool = tools.get(name) if isinstance(name, str) else None
            args = params.get("arguments")
            if tool and isinstance(args, dict):
                props = tool["inputSchema"]["properties"]
                key = "action" if "action" in props else "mode"
                options = props.get(key, {}).get("enum", ())
                action = args.get(key)
                event["operation"] = name + "." + (action if action in options else "invalid")
            if self.previous is not None:
                event["gap_ms"] = milliseconds(self.previous, start)
        token = _current.set(event)
        try:
            yield event
        finally:
            _current.reset(token)
            end = time.monotonic()
            if method == "tools/call":
                self.previous = end
            event["total_ms"] = milliseconds(event.pop("_start"), end)
            # The reply is already flushed. Logging failures cannot change an
            # action's outcome or cause another attempt.
            with suppress(OSError, ValueError):
                self.append(event)
