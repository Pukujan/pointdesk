"""PointDesk | On-demand screen context for local MCP clients."""
import argparse
import contextlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from bridge import Desktop, DeskError, Gate, VERSION, require
from protocol import serve
from setup_clients import CLIENTS, entry, install, register


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="serve",
                        choices=["serve", "config", "install", "register", "pause", "resume", "doctor"])
    parser.add_argument("--client", choices=CLIENTS, help="Only install/register modify a client")
    parser.add_argument("--allow-app", action="append", default=[], metavar="ID",
                        help="Opt into foreground input for this app ID or executable. Repeat for more.")
    parser.add_argument("--demo", action="store_true", help="Synthetic frames and dry-run input only")
    parser.add_argument("--foreground", action="store_true",
                        help="Enable input in ordinary foreground apps without a list of app IDs")
    parser.add_argument("--workspace", action="store_true",
                        help="Enable foreground input, app management and accessible background controls")
    parser.add_argument("--exclude-app", action="append", default=[], metavar="ID",
                        help="Prevent input and window operations for an app. Repeat for more.")
    parser.add_argument("--version", action="version", version=VERSION)
    options = parser.parse_args()
    path = Path(sys.argv[0]).resolve()
    mode, apps, demo = options.command, options.allow_app, options.demo
    workspace, excluded = options.workspace, options.exclude_app
    if excluded and not (workspace or options.foreground):
        parser.error("--exclude-app requires --workspace or --foreground")
    if sum((bool(apps), demo, options.foreground, workspace)) > 1:
        parser.error("Choose one of --demo, --foreground, --workspace or --allow-app")
    if mode not in ("install", "register") and options.client:
        parser.error("Use --client only with install or register")
    if mode in ("pause", "resume"):
        Gate(Path.home() / ".pointdesk").enable(mode == "resume")
        print("PointDesk live input", "paused" if mode == "pause" else "resumed")
    elif mode == "config":
        print(json.dumps({"mcpServers": {"pointdesk": entry(path, apps, demo, options.foreground, workspace, excluded)}}, indent=2))
    elif mode == "register":
        require(options.client, "Choose --client")
        register(options.client, entry(path, apps, demo, options.foreground, workspace, excluded))
    elif mode == "install":
        require(not (apps or options.foreground or workspace) or options.client, "Provide --client when enabling input during installation.")
        install(path, options.client, apps, demo, options.foreground, workspace, excluded)
    else:
        with tempfile.TemporaryDirectory() if demo else contextlib.nullcontext() as folder:
            desk = Desktop(apps, demo=demo, foreground=options.foreground, workspace=workspace,
                           exclude=excluded, root=folder)
            if mode == "doctor":
                print(desk.snapshot({"mode": "status"})[0]["text"])
            else:
                serve(desk, sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    try:
        main()
    except (OSError, DeskError, subprocess.CalledProcessError, ValueError) as exc:
        sys.exit(str(exc))
