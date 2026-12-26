"""Local setup is separate from the MCP endpoint. Only explicit CLI subcommands write files."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from bridge import VERSION, app_name, require

CLIENTS = ("codex", "antigravity", "cursor", "claude-code", "claude-desktop")


def entry(archive, apps=(), demo=False, foreground=False, workspace=False, exclude=()):
    args = ["-I", str(archive)]
    if demo:
        args.append("--demo")
    if foreground:
        args.append("--foreground")
    if workspace:
        args.append("--workspace")
    for value in exclude:
        app_name(value)
        args += ["--exclude-app", value]
    for value in apps:
        app_name(value)
        args += ["--allow-app", value]
    return {"command": str(Path(sys.executable).absolute()), "args": args}


def client_path(name):
    home = Path.home()
    if name == "claude-desktop":
        parent = Path(os.environ["APPDATA"]) if os.name == "nt" else home / "Library/Application Support"
        return parent / "Claude/claude_desktop_config.json"
    if name == "cursor":
        return home / ".cursor/mcp.json"
    if name == "antigravity":
        new = home / ".gemini/config/mcp_config.json"
        legacy = home / ".gemini/antigravity/mcp_config.json"
        return legacy if legacy.exists() and not new.exists() else new
    raise ValueError("Unsupported JSON client")


def register_json(path, spec):
    # Preserve unrelated servers, including secrets, without printing the config.
    path = Path(path)
    require(not path.is_symlink(), "Refusing to replace a linked client configuration.")
    before = path.read_bytes() if path.exists() else None
    doc = json.loads(before.decode("utf-8-sig")) if before is not None else {}
    require(isinstance(doc, dict), "Expected an object in the client configuration.")
    servers = doc.setdefault("mcpServers", {})
    require(isinstance(servers, dict), "Expected an mcpServers object.")
    if "pointdesk" in servers:
        require(servers["pointdesk"] == spec,
                "A different PointDesk entry exists. Review it in the client before replacing it.")
        return
    servers["pointdesk"] = spec
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write((json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    f = Path(tmp.name)
    try:
        require((path.read_bytes() if path.exists() else None) == before, "Client configuration changed. Retry setup.")
        if before is not None:
            backup = path.with_name(path.name + ".before-pointdesk")
            with os.fdopen(os.open(str(backup), os.O_CREAT | os.O_WRONLY | os.O_EXCL |
                                  getattr(os, "O_BINARY", 0), 0o600), "wb") as out:
                out.write(before)
        f.replace(path)
    finally:
        f.unlink(missing_ok=True)


def register(client, spec):
    if client in ("codex", "claude-code"):
        command = "codex" if client == "codex" else "claude"
        exe = shutil.which(command)
        if not exe and client == "codex" and sys.platform == "darwin":
            candidate = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex")
            if candidate.is_file():
                exe = str(candidate)
        require(exe, "Missing client CLI. Use the config command and add the entry in the app.")
        base = [exe, "mcp"]
        check = subprocess.run(base + ["get", "pointdesk"], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        require(check.returncode != 0, "PointDesk is already registered. Review the existing entry in the client.")
        scope = [] if client == "codex" else ["--scope", "user", "--transport", "stdio"]
        subprocess.run(base + ["add", *scope, "pointdesk", "--", spec["command"], *spec["args"]], check=True)
    else:
        register_json(client_path(client), spec)
    print("Registered PointDesk for", client)


def install(archive, client, apps, demo, foreground=False, workspace=False, exclude=()):
    binary = "pointdesk-native.exe" if os.name == "nt" else "pointdesk-native"
    dest = Path.home() / ".pointdesk" / VERSION
    path = dest / "pointdesk.pyz"
    spec = entry(path, apps, demo, foreground, workspace, exclude)
    require(archive.name == "pointdesk.pyz" and archive.with_name(binary).is_file(),
            "Extract both the archive and native helper before installation.")
    dest.mkdir(parents=True, mode=0o700, exist_ok=True)
    for name in (binary, archive.name):
        source, output = archive.with_name(name), dest / name
        require(not output.is_symlink(), "Refusing to replace a symbolic link.")
        if output.exists():
            require(source.read_bytes() == output.read_bytes(), "This version is already installed with different files.")
        else:
            shutil.copy2(source, output)
    print("Installed", path)
    if client:
        register(client, spec)
    else:
        print(json.dumps({"mcpServers": {"pointdesk": spec}}, indent=2))
