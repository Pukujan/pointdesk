"""Actions requested by the speaker. The screen supplies targets, never a task."""
import json
import re
import time

from bridge import DeskError, KEYS, SHORTCUTS, require
import workspace


def compact(text):
    return " ".join(text.strip().split())


def key(text):
    return compact(text.casefold()).strip(' .!?,:;“”"')


def parse_step(phrase):
    clean = re.sub(r"^(?:(?:can|could|would) you |please |and )+", "", phrase.strip(), flags=re.I)
    # Normalize command wording only. Keep dictated text and search strings exact.
    word = key(clean)
    if not word.startswith(("type ", "search ")):
        word = re.sub(r"(?:,? (?:please|for me))+$", "", word)
    if re.fullmatch(r"(?:open|create|start) (?:a )?new (tab|window)", word):
        return dict(action="shortcut", key="new_"+word.split()[-1])
    match = re.fullmatch(r"(?:scroll|page) (?:the page )?(up|down)(?: (a little|a bit|a lot|\d+)(?: lines?)?)?", word)
    if match:
        size = match[2] or ""
        lines = int(size) if size.isdigit() else {"a lot": 14, "a little": 2, "a bit": 2}.get(size, 6)
        return dict(action="scroll", lines=lines if match[1] == "down" else -lines)
    m = re.fullmatch(r"(?:(double|right)[ -])?(?:click|tap)(?: on)?(?: (.+))?", word)
    if m:
        result = {"action": "click"}
        if m[1] == "double":
            result["count"] = 2
        if m[1] == "right":
            result["button"] = "right"
        label = m[2] or ""
        label = re.sub(r"^the | button$", "", label).strip('“”"')
        if label not in ("", "here", "there", "it", "that", "this", "at the pointer", "at my cursor",
                         "where i'm pointing", "where i am pointing", "that one", "this one"):
            result["label"] = label
        return result
    search = clean.rstrip(" .?!")
    m = (re.fullmatch(r"search(?: in)? brave(?: browser)?(?: for)? (.+)", search, re.I)
         or re.fullmatch(r"search(?: for)? (.+?) (?:in|on) brave(?: browser)?", search, re.I))
    if m:
        return dict(action="search", app="com.brave.Browser", text=m[1].strip())
    m = re.fullmatch(r"(?:open|launch|switch to|bring up|show me|show|bring) (?:the )?(.+?)"
                     r"(?: (?:to (?:the )?)?(?:front|foreground))?", word)
    if m:
        name = re.sub(r"^(?:up )?(?:the )?", "", m[1])
        name = re.sub(r" (?:app|application)$", "", name)
        return dict(action="app", name=name)
    m = re.fullmatch(r"(?:press|hit) (?:the )?(.+?)(?: key)?", word)
    if m:
        name = m[1]
        chord = re.fullmatch(r"(?:command|control|cmd) ([a-z])", name)
        if chord:
            name = {"l": "address_bar", "t": "new_tab", "n": "new_window", "s": "save",
                    "v": "paste", "c": "copy", "z": "undo", "a": "select_all",
                    "f": "find"}.get(chord[1], name)
        name = {"return": "enter", "esc": "escape"}.get(name, name)
        name = name.replace(" arrow", "").replace(" ", "_")
        if name in KEYS + SHORTCUTS:
            return {"action": "key" if name in KEYS else "shortcut", "key": name}
    m = re.fullmatch(r"type (.+)", clean, re.I)
    if m:
        return dict(action="type", text=m[1].strip('“”"'))
    if word.replace(" ", "_") in ("new_tab", "new_window", "close_tab", "zoom_in", "zoom_out", "reload"):
        return dict(action="shortcut", key=word.replace(" ", "_"))
    return None


def plan(text):
    # Parse the entire instruction before sending any input. Never invent a
    # follow-on action when the last requested step has already been sent.
    # Keep a query containing words like "then" intact.
    search = parse_step(text)
    if search and search["action"] == "search":
        return [search]
    parts = re.split(r"(?:,?\s+(?:and\s+)?then\s+|,?\s+and\s+(?=(?:press|click|tap|scroll|open|hit)\b))",
                     text.strip(), flags=re.I)
    actions = [parse_step(s) for s in parts]
    if all(actions):
        return actions
    if any(actions):
        raise DeskError("I couldn't identify every step. Nothing was sent.")
    return []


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
