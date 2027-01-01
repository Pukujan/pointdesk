"""Local model tools, response decoding and native dispatch."""
import json
import re
import time

from bridge import DeskError, KEYS, SHORTCUTS, require
import workspace


def compact(text):
    return " ".join(text.strip().split())


def key(text):
    return compact(text.casefold()).strip(' .!?,:;“”"')


def function(name, description, properties, required=()):
    return dict(name=name, description=description, parameters=dict(
        type="object", properties=properties, required=list(required), additionalProperties=False))


TEXT = {"type": "string"}
TOOLS = [
    function("open_app", "Open or bring forward a Mac application.", {"name": TEXT}, ["name"]),
    function("press_key", "Send a key or shortcut.", {"key": dict(type="string", enum=list(KEYS+SHORTCUTS))}, ["key"]),
    function("scroll", "Signed lines. Positive scrolls down, negative scrolls up.",
             {"lines": dict(type="integer", minimum=-20, maximum=20)}, ["lines"]),
    function("click", "Click a named label. Omit label to click at the pointer.",
             {"label": TEXT, "button": dict(type="string", enum=["left", "right"]),
              "count": dict(type="integer", enum=[1, 2])}),
    function("type_text", "Type the exact text into the active field.", {"text": TEXT}, ["text"]),
    function("search_brave", "Search the web using Brave.", {"text": TEXT}, ["text"]),
]
# The local model emits tagged function calls (see its tokenizer template).
# Decode that protocol only. A user's utterance and a prose reply are never commands.
_CALL = re.compile(r"<tool_call>\s*<function=(\w+)>(.*?)</function>\s*</tool_call>", re.S)
_PARAM = re.compile(r"<parameter=(\w+)>\n?(.*?)\n?</parameter>", re.S)
_INVALID = "The local model returned an incomplete action. No input sent."


def tool_calls(output):
    text = output.strip()
    if "<tool_call>" not in text:
        return []
    actions = []
    while text:
        call = _CALL.match(text)
        require(call, _INVALID)
        name, body = call.groups()
        schema = next((tool["parameters"] for tool in TOOLS if tool["name"] == name), None)
        require(schema, _INVALID)
        args = {}
        body = body.strip()
        while body:
            field = _PARAM.match(body)
            require(field, _INVALID)
            k, value = field.groups()
            prop = schema["properties"].get(k)
            require(k not in args and prop and value and "<tool_call>" not in value, _INVALID)
            if prop["type"] == "integer":
                require(re.fullmatch(r"[+-]?[0-9]{1,2}", value), _INVALID)
                value = int(value)
                require(value and prop.get("minimum", value) <= value <= prop.get("maximum", value), _INVALID)
            if "enum" in prop:
                require(value in prop["enum"], _INVALID)
            args[k] = value
            body = body[field.end():].strip()
        require(set(schema["required"]) <= args.keys(), _INVALID)
        if name == "open_app":
            actions.append(dict(action="app", name=key(args["name"])))
        elif name == "press_key":
            actions.append(dict(action="key" if args["key"] in KEYS else "shortcut", **args))
        elif name == "search_brave":
            actions.append(dict(action="search", app="com.brave.Browser", **args))
        else:
            actions.append(dict(action="type" if name == "type_text" else name, **args))
        text = text[call.end():].strip()
    return actions


class AppLookupError(DeskError):
    """No application was resolved. No input has been dispatched."""


def app_target(desk, name):
    alias = {"brave": "brave browser", "chrome": "google chrome",
             "settings": "system settings", "vs code": "visual studio code"}
    wanted = alias.get(name, name)
    apps = json.loads(workspace.inspect(desk, {"action": "list", "query": wanted})[0]["text"])["apps"]
    matches = [a for a in apps if key(a["name"]) in (wanted, name) or key(a["app"]) == wanted]
    if len(matches) != 1:
        raise AppLookupError("I couldn't identify that app. Use its full name.")
    return matches[0]


def execute(desk, actions, check, initial=None, wait=time.sleep, *, pin=False):
    sent = 0
    notice = None
    try:
        for step in actions:
            check()
            if sent:
                wait(0.34)
                check()
            if step["action"] == "search":
                result = json.loads(workspace.perform(desk, step)[0]["text"])
                notice = "Opened the search in Brave." if result.get("search_url_confirmed") else (
                    "Sent the search. I couldn't verify the page.")
                initial = None
            elif step["action"] == "app":
                target = app_target(desk, step["name"])
                check()
                payload = {"action": "activate", "app": target["app"]}
                if not target["running"]:
                    payload.update(action="launch", background=False)
                result = json.loads(workspace.perform(desk, payload)[0]["text"])
                if result.get("front"):
                    notice = target["name"] + " is in front."
                initial = None
            else:
                view = desk.snapshot({"mode": "current", "for_action": True})
                try:
                    metadata = json.loads(view[0]["text"])
                    context = desk.pending[1]
                    if initial and (pin or sent == 0):
                        require(initial["target"] == context["target"] and initial["app"] == context["app"]
                                and initial["display"] == context["display"],
                                "The window changed while you spoke. Please point again.")
                    request = dict(step, frame_id=metadata["frame_id"])
                    label = request.pop("label", None)
                    if label:
                        match = desk.live("inspect", dict(context, op="locate", jpeg=view[1]["data"], label=label))
                        request.update(x=match["x"], y=match["y"])
                    elif initial and sent == 0 and step["action"] in ("click", "scroll"):
                        request.update(x=initial["x"], y=initial["y"])
                    check()
                    desk.action(request)
                finally:
                    desk.release()
            sent += 1
    except DeskError as error:
        if sent:
            raise DeskError(f"Stopped after {sent} of {len(actions)} steps. {error}") from error
        raise
    return (notice or "Sent one action.") if sent == 1 else f"Sent {sent} actions."
