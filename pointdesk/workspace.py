"""Address an application by ID and a window by opaque ID. No arbitrary commands."""
import sys
import web

from bridge import app_name, encode_text, require, single_line

READ = ("list", "windows", "controls")
WRITE = ("launch", "activate", "minimize", "restore", "close", "quit", "press", "set_text")
WINDOW = ("controls", "minimize", "restore", "close", "press", "set_text")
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
    if action in WINDOW or (action == "activate" and "window" in args):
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
        if name == "com.brave.Browser" and (action, request.get("label", "").casefold()) in (
                ("set_text", "address and search bar"), ("press", "new tab")):
            require(request.get("scope") != "web", "Use toolbar for this Brave control.")
            request["scope"] = "toolbar"
    if action == "set_text":
        request["text"] = single_line(args.get("text"))
    if action == "launch":
        request["background"] = args.get("background", True)
        require(type(request["background"]) is bool, "background must be a boolean.")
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
    request = plan(desk, args, change=True)
    # Changing app state makes any old foreground snapshot unsafe to reuse.
    if desk.pending:
        desk.release()
    with desk.gate.locked() as handle:
        desk.gate.check()
        require(desk.gate.read(handle) is None, "Another agent reserved an action. No input sent.")
        result = dispatch(desk, "control", request)
        require(result.get("ok") is True, "Result uncertain. Check the app before doing anything else.")
        return [encode_text(result)]
