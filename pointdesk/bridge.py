"""Local desktop operations. No TCP listener or desktop polling."""
import base64
import contextlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import unicodedata

VERSION = "0.3.1"
SHORTCUTS = ("copy", "paste", "cut", "select_all", "undo", "redo", "find", "save",
             "new_window", "new_tab", "close_tab", "address_bar", "reload", "zoom_in", "zoom_out")
TTL = 20
KEYS = ("enter", "escape", "tab", "backspace", "up", "down", "left", "right")


class DeskError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise DeskError(message)


def app_name(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_ .+-]{0,190}", value)
            and value == value.strip() and "." in value and not value.endswith("."),
            "Use an exact Mac bundle ID or Windows executable name, without wildcards.")
    return value.casefold()


def capture_reply(raw):
    """Only complete, known stage markers may appear in a timeout diagnosis."""
    names = {b"@source": "source", b"@frame": "frame", b"@encode": "encode"}
    stage = "startup"
    while raw.startswith(b"@") and b"\n" in raw:
        marker, _, raw = raw.partition(b"\n")
        if marker not in names:
            raise DeskError("Invalid capture progress. No input sent.")
        stage = names[marker]
    return stage, raw


def native(request):
    filename = "pointdesk-native.exe" if os.name == "nt" else "pointdesk-native"
    program = Path(sys.argv[0]).resolve().parent / filename
    require(program.is_file(), "Native helper missing. Build or extract both files together.")
    capture = sys.platform == "darwin" and request.get("op") == "capture"
    if capture:
        request = dict(request, captureProgress=True)
    try:
        result = subprocess.run([str(program)], input=json.dumps(request).encode(),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=4 if capture else 12, check=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        raw = capture_reply(result.stdout)[1] if capture else result.stdout
        data = json.loads(raw.decode("utf-8-sig"))
    except subprocess.TimeoutExpired as error:
        if capture:
            stage, _ = capture_reply(error.stdout or b"")
            raise DeskError(f"Screen capture timed out during {stage}. No image or action token returned. No input sent.") from error
        raise DeskError("Native helper timed out. Do not retry input automatically.") from error
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise DeskError("Native helper failed or timed out. Do not retry input automatically.") from error
    require(isinstance(data, dict), "Unexpected helper response.")
    if "error" in data:
        raise DeskError(str(data["error"])[:400])
    return data


def encode_text(value):
    return {"type": "text", "text": json.dumps(value, ensure_ascii=False, separators=(",", ":"))}


def frame_info(frame):
    for key in ("app", "target", "display"):
        require(isinstance(frame.get(key), str) and frame[key], "Cannot identify the current display or app.")
    for dimension, position in (("width", "x"), ("height", "y")):
        length, coordinate = frame.get(dimension), frame.get(position)
        require(type(length) is int and 0 < length <= 1920 and type(coordinate) is int
                and 0 <= coordinate < length, "Invalid frame geometry.")
    require(frame.get("mime") == "image/jpeg" and isinstance(frame.get("data"), str)
            and len(frame["data"]) < 16_000_000, "Unexpected image format.")
    try:
        jpeg = base64.b64decode(frame["data"], validate=True)
    except ValueError:
        raise DeskError("Invalid image data.") from None
    require(jpeg.startswith(b"\xff\xd8\xff") and jpeg.endswith(b"\xff\xd9"), "Incomplete image.")
    return {key: frame[key] for key in ("app", "target", "display", "width", "height", "x", "y")}


class Gate:
    """Coordinate input leases, the input-only pause and the master off switch."""
    def __init__(self, directory):
        self.root = Path(directory)
        self.path = self.root / "input.lock"
        self.paused = self.root / "paused"
        self.disabled = self.root / "disabled"

    @contextlib.contextmanager
    def locked(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(str(self.path), flags, 0o600), "r+b", buffering=0) as handle:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise DeskError("Another agent is using the desktop. No input sent.") from None
            # Closing releases the OS lock, even after a failed or interrupted operation.
            yield handle

    @staticmethod
    def read(handle):
        handle.seek(0)
        raw = handle.read(512)
        if not raw:
            return None
        try:
            obj = json.loads(raw)
            age = time.monotonic() - obj["at"]
            if 0 <= age < TTL:
                return obj["id"]
        except (ValueError, TypeError, KeyError):
            raise DeskError("Invalid control lock. Pause and resume PointDesk to reset it.") from None
        return None

    @staticmethod
    def write(handle, token):
        handle.seek(0)
        if token:
            handle.write(json.dumps({"id": token, "at": time.monotonic()}).encode("ascii"))
        handle.truncate()

    def enable(self, enabled):
        with self.locked() as handle:
            self.write(handle, None)
            if enabled:
                self.paused.unlink(missing_ok=True)
            else:
                self.paused.touch(mode=0o600)

    def check(self):
        require(not self.paused.exists(), "PointDesk input was paused locally.")

    def check_enabled(self):
        require(not self.disabled.exists(), "PointDesk is turned off locally.")


def single_line(value, limit=512):
    require(isinstance(value, str) and 0 < len(value) <= limit
            and not any(unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in value)
            and len(value.encode("utf-16-le")) <= limit * 2,
            f"Use plain single-line text up to {limit} UTF-16 units.")
    return value


def validate_action(args, frame):
    kind = args.get("action")
    fields = {"click": {"x", "y", "button", "count"}, "scroll": {"x", "y", "lines"},
              "type": {"text"}, "key": {"key"}, "shortcut": {"key"}}
    require(isinstance(kind, str) and kind in fields, "Unknown action.")
    require(set(args) <= fields[kind] | {"action", "frame_id"}, "Unexpected action fields.")
    out = {"op": "act", "action": kind}
    for field in ("app", "target", "display", "width", "height"):
        out[field] = frame[field]
    if kind in ("click", "scroll"):
        require(("x" in args) == ("y" in args), "Supply both coordinates or neither.")
        for name, size in (("x", "width"), ("y", "height")):
            v = args.get(name, frame[name])
            require(type(v) is int and 0 <= v < frame[size], "Point outside the captured frame.")
            out[name] = v
    if kind == "click":
        out["button"] = args.get("button", "left")
        require(out["button"] in ("left", "right"), "Invalid button.")
        count = args.get("count", 1)
        require(type(count) is int and count in (1, 2), "Click count must be 1 or 2.")
        out["count"] = count
    elif kind == "scroll":
        v = args.get("lines")
        require(type(v) is int and 0 < abs(v) <= 20, "Use 1–20 lines, positive down or negative up.")
        out["lines"] = v
    elif kind in ("key", "shortcut"):
        require(args.get("key") in (KEYS if kind == "key" else SHORTCUTS), "Unsupported key or shortcut.")
        out["key"] = args["key"]
    else:
        out["text"] = single_line(args.get("text"))
    return out


class Desktop:
    def __init__(self, allowed=(), *, demo=False, foreground=False, workspace=False, exclude=(),
                 root=None, invoke=native):
        self.allowed = {app_name(app) for app in allowed}
        self.demo = demo
        self.workspace = workspace or demo
        self.foreground = foreground or workspace
        self.excluded = {app_name(app) for app in exclude}
        require(sum((bool(self.allowed), demo, foreground, workspace)) <= 1,
                "Choose one of demo, workspace, foreground or selected applications.")
        require(not self.excluded or self.foreground, "App exclusions require foreground or workspace mode.")
        self.gate = Gate(root if root is not None else Path.home() / ".pointdesk")
        self.invoke = invoke
        self.pending = None
        self.session = None

    @property
    def mode(self):
        if self.workspace:
            return "workspace"
        if self.foreground:
            return "foreground"
        return "selected" if self.allowed else "view"

    def live(self, kind, request):
        self.gate.check_enabled()
        with (self.session.record(kind) if self.session else contextlib.nullcontext()):
            result = self.invoke(request)
        if kind != "control":
            self.gate.check_enabled()  # Discard an in-flight read if switched off.
        return result

    @property
    def has_input(self):
        return self.demo or self.foreground or bool(self.allowed)

    def allows(self, name):
        return (isinstance(name, str) and name.casefold() not in ("", "unavailable", "unknown", "pointdesk.test")
                and name.casefold() not in self.excluded
                and (self.foreground or name.casefold() in self.allowed))

    def snapshot(self, args):
        mode = args.get("mode")
        wants = args.get("for_action", False)
        require(set(args) <= {"mode", "for_action"} and mode in ("test", "status", "current")
                and type(wants) is bool, "Choose test, status or current. for_action is optional.")
        require(not wants or (mode == "current" and self.has_input),
                "Only an input-enabled current snapshot can reserve the desktop.")
        if mode == "status":
            disabled = self.gate.disabled.exists()
            data = {"app": "pointdesk.test" if self.demo else None, "capture": False, "control": False}
            if not self.demo and not disabled:
                current = self.invoke({"op": "status"})
                disabled = self.gate.disabled.exists()
                if not disabled:
                    data = current
            info = {key: data.get(key) for key in ("app", "capture", "control")}
            info.update({key: data[key] for key in ("accessibility", "post_events") if key in data})
            info.update(version=VERSION, demo=self.demo, disabled=disabled,
                        input_configured=self.foreground or bool(self.allowed),
                        foreground_mode=self.foreground, workspace_mode=self.workspace and not self.demo,
                        paused=self.gate.paused.exists(), app_allowed=self.allows(info["app"]))
            return [encode_text(info)]
        # A later view in this session always invalidates its earlier action token.
        if self.pending:
            self.release()
        synthetic = self.demo or mode == "test"
        with (self.gate.locked() if wants else contextlib.nullcontext()) as handle:
            if wants:
                self.gate.check()
                require(self.gate.read(handle) is None, "Another agent reserved input. No action taken.")
            frame = self.invoke({"op": "test"}) if synthetic else self.live("capture", {"op": "capture"})
            context = frame_info(frame)
            info = {key: context[key] for key in ("app", "width", "height", "x", "y")}
            info.update(synthetic=synthetic, disabled=self.gate.disabled.exists(),
                        origin="top left", pointer="cyan ring")
            if wants:
                require(self.demo or self.allows(context["app"]),
                        "The foreground app has not been enabled for input.")
                require(self.demo or all(context[k] not in ("unavailable", "synthetic")
                                         for k in ("display", "target")),
                        "No stable foreground window is available for control.")
                token = secrets.token_hex(12)
                self.gate.write(handle, token)
                self.pending = (token, context)
                info.update(frame_id=token, expires_in_seconds=TTL)
        return [encode_text(info), {"type": "image", "mimeType": frame["mime"], "data": frame["data"]}]

    def action(self, args):
        require(self.has_input and self.pending and self.pending[0] == args.get("frame_id"),
                "A fresh frame reserved by this client is required.")
        token, frame = self.pending
        with self.gate.locked() as handle:
            self.gate.check()
            require(self.gate.read(handle) == token, "Frame expired or input reservation was revoked.")
            self.pending = None
            self.gate.write(handle, None)
            request = validate_action(args, frame)
            if self.demo:
                return [encode_text({"simulated": True, "action": request["action"], "input_sent": False})]
            require(self.allows(frame["app"]), "This app is not enabled for input.")
            result = self.live("control", request)
            require(result.get("ok") is True, "Could not confirm input. Do not repeat automatically.")
            return [encode_text({"input_sent": True, "action": request["action"],
                                 "note": "Effect not verified. Check the result before further actions."})]

    def release(self):
        if self.pending:
            token, _ = self.pending
            with self.gate.locked() as handle:
                if self.gate.read(handle) == token:
                    self.gate.write(handle, None)
            self.pending = None
