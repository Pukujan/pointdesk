"""Address an application by ID and a window by opaque ID. No arbitrary commands."""
import sys
import web
import time
import browser

from bridge import app_name, encode_text, require, single_line

READ = ("list", "windows", "controls")
WRITE = ("launch", "activate", "minimize", "restore", "close", "quit", "press", "set_text")
if sys.platform == "darwin":
    READ += ("extensions",)
    WRITE += ("search", "press_sequence", "open_extensions", "enter")
WINDOW = ("controls", "minimize", "restore", "close", "press", "set_text", "extensions", "open_extensions", "enter")
LABELED = ("press", "set_text")
MAC_ROLES = ("button", "link", "field")
MAC_SCOPES = ("window", "toolbar", "web")


def plan(desk, args, *, change):
    require(desk.workspace, "Workspace tools are not enabled.")
    action = args.get("action")
    require(action in (WRITE if change else READ), "Unsupported workspace operation.")
    request = {"op": "workspace", "action": action}
    if action == "list":
        require(set(args) <= {"action", "query"}, "List accepts only an optional query.")
        if "query" in args:
            single_line(args["query"], 100)
        return request
    name = args.get("app")
    app_name(name)
    require(desk.allows(name) or (desk.demo and name == "pointdesk.test"),
            "This application is excluded from PointDesk control.")
    request["app"] = name
    if "url" in args:
        return browser.plan(desk, args, change)
    if action in ("extensions", "open_extensions", "enter"):
        require(name == browser.BRAVE and not desk.demo, "This operation requires a personal Brave window.")
    if action == "enter":
        require(set(args) == {"app", "window", "action", "expected_url"},
                "Specify the exact address already in the Brave address bar.")
        request["expectedURL"] = browser.address(args["expected_url"], allow_extensions=True)
        args = {k: v for k, v in args.items() if k != "expected_url"}
    if action == "press_sequence":
        require(set(args) <= {"action", "app", "labels", "window", "open_first"}, "Unexpected sequence fields.")
        labels = args.get("labels")
        require(isinstance(labels, list) and 1 <= len(labels) <= 32, "Use 1–32 button labels.")
        for label in labels:
            single_line(label, 200)
            require(label.strip(), "Supply exact non-empty button labels.")
        request["labels"] = labels
        show = args.get("open_first", False)
        require(type(show) is bool, "open_first must be boolean.")
        request["openFirst"] = show
        args = {k: v for k, v in args.items() if k != "open_first"}
    if action in WINDOW or (action in ("activate", "press_sequence") and "window" in args):
        request["window"] = single_line(args.get("window"))
    native_controls = (sys.platform == "darwin" and not desk.demo
                       and action in ("controls", "press", "set_text"))
    if action in LABELED or (native_controls and "label" in args):
        label = single_line(args.get("label"), 200)
        require(label.strip(), "Use an exact, nonempty control label.")
        request["label"] = label
    if native_controls:
        if "role" in args:
            roles = {"press": ("button", "link"), "set_text": ("field",), "controls": MAC_ROLES}
            require(args["role"] in roles[action], "Use a native button or link for press and field for set_text.")
            request["role"] = args["role"]
        if "scope" in args:
            require(args["scope"] in MAC_SCOPES, "Choose window, toolbar or web for native controls.")
            request["scope"] = args["scope"]
        # A web page can copy a browser's labels. Never resolve these against page content.
        if name == browser.BRAVE and (action, request.get("label", "").casefold()) in (
                ("set_text", "address and search bar"), ("press", "new tab")):
            require(request.get("scope") != "web", "Use toolbar for this Brave control.")
            request["scope"] = "toolbar"
    if action in ("set_text", "search"):
        request["text"] = single_line(args.get("text"))
        if action == "search":
            require(request["text"].strip(), "A search query is required.")
    if action in ("launch", "search"):
        request["background"] = args.get("background", action == "launch")
    if "background" in args:
        require(type(args["background"]) is bool, "background must be a boolean.")
        # Some MCP hosts include optional booleans on unrelated calls. Label
        # operations always address the named element without activating it.
        if action in LABELED:
            args = {k: v for k, v in args.items() if k != "background"}
    require(set(args) <= request.keys() - {"op"}, "Unexpected fields for this workspace action.")
    return request


def simulated(request):
    action = request["action"]
    require(action == "list" or request["app"] == "pointdesk.test", "Select the demo app.")
    if "window" in request:
        require(request["window"] == "sample", "Unknown demo window.")
    if action == "list":
        return {"apps": [{"name": "Sample", "app": "pointdesk.test", "running": True, "front": False}]}
    if action == "windows":
        return {"windows": [{"id": "sample", "title": "Test window", "minimized": False}]}
    if action == "controls":
        return {"controls": [{"label": "Check sample", "role": "button"},
                             {"label": "Sample text", "role": "field"}]}
    return {"ok": True, "simulated": True, "input_sent": False, "action": action}


def dispatch(desk, kind, request):
    if desk.demo:
        return simulated(request)
    if (request.get("scope") == "web" and request.get("app") in web.APPS.values()
            and hasattr(desk, "router")):
        return desk.router.named_page(request)
    return desk.live(kind, request)


def inspect(desk, args):
    request = plan(desk, args, change=False)
    result = dispatch(desk, "inspect", request)
    if request["action"] == "list":
        query = args.get("query", "").casefold().strip()
        rows = [app for app in result["apps"]
                if (desk.demo or desk.allows(app["app"]))
                and (query in app["app"].casefold() or query in app["name"].casefold())]
        rows.sort(key=lambda app: (not app["front"], not app["running"], app["name"].casefold()))
        result = {"apps": rows[:100], "truncated": len(rows) > 100 or bool(result.get("truncated"))}
    if desk.demo:
        result["simulated"] = True
    return [encode_text(result)]


def perform(desk, args):
    start = time.monotonic()
    request = plan(desk, args, change=True)
    # Changing app state makes any old foreground snapshot unsafe to reuse.
    if desk.pending:
        desk.release()
    with desk.gate.locked() as handle:
        desk.gate.check()
        require(desk.gate.read(handle) is None, "Another agent reserved an action. No input sent.")
        result = dispatch(desk, "control", request)
        require(result.get("ok") is True, "Result uncertain. Check the app before doing anything else.")
        result["elapsed_ms"] = round(1000 * (time.monotonic() - start))
        if request["action"] == "set_text":
            result.update(submitted=False, note="Set field only. No Enter or submit was sent.")
        return [encode_text(result)]
