"""An explicit, project-scoped handoff from Live to the installed Codex CLI."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import threading

from bridge import require


def command(project, thread, image):
    args = ["codex", "exec"]
    if thread:
        args.append("resume")
    else:
        args += ["--cd", project]
    args += ["--json", "--skip-git-repo-check"]
    if image:
        args += ["--image", str(image)]
    return args + ["--"] + ([thread] if thread else []) + ["-"]


class Coding:
    def __init__(self, send):
        self.send = send
        self.threads = {}
        self.process = None
        self.lock = threading.RLock()

    def start(self, project, instruction, jpeg=None):
        require(project and Path(project).is_absolute() and Path(project).is_dir(),
                "Choose a Codex project folder in PointDesk first.")
        project = str(Path(project).resolve())
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([str(Path.home()/".local/node/bin"), str(Path.home()/".local/bin"),
            "/opt/homebrew/bin", "/usr/local/bin", env.get("PATH", ""),
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin"])
        require(shutil.which("codex", path=env["PATH"]), "I couldn't find the Codex CLI on this Mac.")
        with self.lock:
            require(self.process is None, "Codex is still working on the previous request.")
            directory = tempfile.TemporaryDirectory(prefix="pointdesk-")
            try:
                image = Path(directory.name)/"view.jpg" if jpeg else None
                if image:
                    image.write_bytes(jpeg)
                args = command(project, self.threads.get(project), image)
                proc = subprocess.Popen(args, cwd=project, env=env, start_new_session=True,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
            except BaseException:
                directory.cleanup()
                raise
            self.process = proc
            self.send("coding", text="Working in " + Path(project).name, busy=True)
            threading.Thread(target=self.finish, args=(proc, directory, project, instruction), daemon=True).start()

    def finish(self, proc, directory, project, instruction):
        answer, thread = "", ""
        try:
            with directory, proc:
                proc.stdin.write(instruction + "\n")
                proc.stdin.close()
                for line in proc.stdout:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    if event.get("type") == "thread.started":
                        thread = event.get("thread_id")
                    item = event.get("item") or {}
                    if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                        answer = str(item.get("text", ""))
        except OSError:
            answer = ""
        with self.lock:
            if self.process is not proc:
                return
            self.process = None
            if thread:
                self.threads[project] = thread
            if proc.returncode or not answer:
                answer = "Codex couldn't finish. Check the CLI sign-in and project access."
            self.send("coding", text=answer[:3000], busy=False)

    def cancel(self):
        with self.lock:
            proc, self.process = self.process, None
            if not proc:
                return False
            if proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGTERM)
            self.send("coding", text="Codex stopped. Changes already made may remain.", busy=False)
        return True
