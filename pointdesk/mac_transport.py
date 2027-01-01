"""One lazy Mac helper per stdio client. A failed operation is never replayed."""
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time

from bridge import DeskError, require
from timings import begin_native, measure, native_result, transport_failure

# A late image is unsafe to use for input. Never extend this deadline for
# progress messages, and never recycle the process after a partial response.
CAPTURE_TIMEOUT = 4
CAPTURE_STAGES = {b"@source": "source", b"@frame": "frame", b"@encode": "encode"}


class MacTransport:
    def __init__(self, executable=None, timeout=12):
        self.program = executable or Path(sys.argv[0]).resolve().with_name("pointdesk-native")
        self.timeout = timeout
        self.process = None

    def close(self):
        p, self.process = self.process, None
        if p is None:
            return
        p.stdin.close()
        try:
            p.wait(timeout=0.3)
        except subprocess.TimeoutExpired:
            # This is our own private child. Never signal an app being controlled.
            p.kill()
            p.wait()
        finally:
            p.stdout.close()

    def __call__(self, request):
        if self.process and self.process.poll() is not None:
            self.close()
        if begin_native(self.process is None):
            request = dict(request, timings=True)
        with measure("native_ms"):
            return self.call(request)

    def call(self, request):
        capture = request.get("op") == "capture"
        self.capture_stage = "startup" if capture else None
        if capture:
            request = dict(request, captureProgress=True)
        try:
            if not self.process:
                require(self.program.is_file(), "Missing PointDesk helper.")
                self.process = subprocess.Popen([str(self.program), "--stdio"], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                for pipe in (self.process.stdin, self.process.stdout):
                    os.set_blocking(pipe.fileno(), False)
            response = self.exchange(self.process, request)
            data = json.loads(response)
            if not isinstance(data, dict):
                raise ValueError("Invalid reply")
        except (ValueError, OSError, subprocess.SubprocessError, RecursionError) as error:
            timeout = isinstance(error, TimeoutError)
            transport_failure(timeout, self.capture_stage)
            if capture and timeout and self.process and self.process.poll() is None:
                self.process.kill()
            self.close()
            if capture:
                issue = "timed out" if timeout else "disconnected"
                raise DeskError(f"Screen capture {issue} during {self.capture_stage}. "
                                "No image or action token returned. No input sent.") from error
            raise DeskError("Mac helper disconnected or timed out. Outcome unknown. Do not repeat input.") from error
        native_result(data.pop("_timings", None))
        if "error" in data:
            if capture:
                # End any interrupted native stream along with its private helper.
                self.close()
            raise DeskError(str(data["error"])[:400])
        return data

    def exchange(self, p, request):
        outgoing = memoryview(json.dumps(request, separators=(",", ":")).encode() + b"\n")
        result = bytearray()
        until = time.monotonic() + (min(self.timeout, CAPTURE_TIMEOUT) if self.capture_stage else self.timeout)
        with selectors.DefaultSelector() as selector:
            selector.register(p.stdin, selectors.EVENT_WRITE)
            while True:
                remaining = until - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError
                if outgoing:
                    sent = os.write(p.stdin.fileno(), outgoing)
                    outgoing = outgoing[sent:]
                    if not outgoing:
                        selector.unregister(p.stdin)
                        selector.register(p.stdout, selectors.EVENT_READ)
                    continue
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    raise BrokenPipeError
                result.extend(chunk)
                if len(result) > 20 * 1024 * 1024:
                    raise ValueError("Mac response too large")
                # Progress and the JSON image may share a pipe read, or a
                # marker may span two reads. Only accept known stage names.
                while self.capture_stage and result.startswith(b"@") and b"\n" in result:
                    marker, _, result = result.partition(b"\n")
                    stage = CAPTURE_STAGES.get(bytes(marker))
                    if stage is None:
                        raise ValueError("Invalid capture stage")
                    self.capture_stage = stage
                if result.endswith(b"\n"):
                    return result
