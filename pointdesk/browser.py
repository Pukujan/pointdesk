"""Compatibility for old Agent Chrome flags. Only operate on tabs owned by this MCP session."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from urllib.parse import urlsplit

from bridge import DeskError, require, single_line
from timings import measure

CHROME = "com.google.Chrome"
BRAVE = "com.brave.Browser"
ROLES = ("button", "link", "textbox", "searchbox", "combobox")
PAGE_DESCRIPTION = "Legacy only. One exact HTTP(S) URL already opened by browser_control in this task."


def plan(desk, args, change):
    require(desk.agent_chrome and args.get("app") == CHROME and not desk.demo,
            "A page URL only targets a configured Agent Chrome. Use named native controls for personal Brave.")
    action = args["action"]
    require(action in (("press", "set_text", "enter") if change else ("controls",)),
            "This action does not accept a page URL.")
    url = address(args["url"])
    request = dict(op="page", app=CHROME, action=action, url=url)
    if change:
        label = single_line(args.get("label"), 200)
        require(label.strip(), "Use an exact nonempty accessible name.")
        role = args.get("role", "button" if action == "press" else "textbox")
        require(role in (ROLES[:2] if action == "press" else ROLES[2:]), "Use the exact page control role.")
        request.update(label=label, role=role)
        if action == "set_text":
            request["text"] = single_line(args.get("text"))
    require(set(args) <= request.keys() - {"op"}, "Do not mix native window IDs and page actions.")
    return request


def address(value, *, allow_extensions=False):
    url = single_line(value, 4096)
    if allow_extensions and url in ("brave://extensions/", "brave://extensions"):
        return url
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme in ("http", "https") and parsed.hostname and "@" not in parsed.netloc
                 and "\\" not in url and not any(char.isspace() for char in url) and parsed.port != 0)
    except ValueError:
        valid = False
    require(valid, "Use a full HTTP(S) address without credentials.")
    return url


def load_config(path):
    """Only a local process owner can supply the Playwright paths, never an MCP caller."""
    file = Path(path)
    meta = file.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_uid == os.geteuid() and not meta.st_mode & 0o077
            and meta.st_size <= 8192, "Agent Chrome settings must be a private file.")
    cfg = json.loads(file.read_bytes())
    require(isinstance(cfg, dict) and set(cfg) == {"node", "playwright", "profile"} and
            all(isinstance(s, str) and Path(s).is_absolute() and s == str(Path(s).resolve()) for s in cfg.values()),
            "Use resolved absolute paths in Agent Chrome settings.")
    return cfg


def paired_pid(profile):
    # The installed browser, listening process and exact dedicated profile must
    # all agree. A localhost port alone does not identify a signed-in profile.
    def output(*args):
        return subprocess.check_output(args, timeout=2, stderr=subprocess.DEVNULL, text=True)
    listing = output("/usr/sbin/lsof", "-nP", "-iTCP:9222", "-sTCP:LISTEN", "-Fpn")
    ids = re.findall(r"^p([0-9]+)$", listing, re.M)
    require(len(ids) == 1 and re.findall(r"^n(.+)$", listing, re.M) == ["127.0.0.1:9222"],
            "Cannot verify a unique loopback Agent Chrome listener.")
    pid = ids[0]
    info = output("/bin/ps", "-ww", "-p", pid, "-o", "uid=,command=").strip().split(None, 1)
    exe = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    require(len(info) == 2 and info[0] == str(os.getuid()) and info[1].startswith(exe + " "),
            "Agent Chrome does not own the listener.")
    cmd = info[1]
    for option, value in (("user-data-dir", profile), ("remote-debugging-address", "127.0.0.1"),
                          ("remote-debugging-port", "9222")):
        prefix = " --" + option + "="
        require(cmd.count(prefix) == 1 and prefix + value + " " in cmd + " ",
                "The browser profile or endpoint changed. No action taken.")
    return int(pid)


def run(desk, request):
    require(desk.workspace and not desk.demo and desk.allows(CHROME) and request["app"] == CHROME,
            "Agent Chrome is unavailable.")
    router = getattr(desk,"router",None)
    require(router, "Use browser_control on this connection.")
    matches = [t for t in router.targets.values() if t.browser=="agent-chrome"
               and t.doc and t.doc["url"]==request["url"]]
    require(len(matches)==1,"Expected one owned Agent Chrome target. Use browser_control with its target handle.")
    target = matches[0]
    with measure("playwright_ms"):
        if request["action"]=="controls":
            return target.inspect({})
        return target.write(dict(request,ticket=target.ticket))
