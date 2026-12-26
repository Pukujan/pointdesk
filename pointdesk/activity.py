"""One ephemeral, local status record per MCP process. Never log a tool payload."""
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import tempfile
import time


class Session:
    def __init__(self, root, client_info, mode):
        self.root = Path(root)
        self.path = self.root / "sessions" / f"{os.getpid()}.json"
        name = client_info.get("name") if isinstance(client_info, dict) else None
        name = "".join(c for c in name if c.isprintable()).strip()[:80] if isinstance(name, str) else ""
        self.data = dict(pid=os.getpid(), client=name or "MCP client", mode=mode,
                         activity="idle", updated=time.time(), last="", lastAt=0.0)
        self.publish()

    def publish(self):
        # Status is informational. An unavailable menu or a read-only volume
        # must not change the outcome of an already dispatched action.
        temporary = None
        try:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.path.parent.mkdir(mode=0o700, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as out:
                temporary = out.name  # private (0600), and on the same volume as the final file
                json.dump(self.data, out, separators=(",", ":"))
            os.replace(temporary, self.path)
            temporary = None
        except OSError:
            pass
        finally:
            if temporary:
                with suppress(OSError):
                    os.unlink(temporary)

    @contextmanager
    def record(self, kind):
        now = time.time()
        self.data.update(activity=kind, updated=now, last=kind, lastAt=now)
        self.publish()
        try:
            yield
        finally:
            self.data.update(activity="idle", updated=time.time())
            self.publish()

    def close(self):
        with suppress(OSError):
            self.path.unlink(missing_ok=True)
