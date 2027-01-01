"""Session-scoped browser targets. Only pre-dispatch failures can change driver."""
import hashlib
import re
import secrets
import time
from urllib.parse import urlsplit

from bridge import DeskError, encode_text, require, single_line
from web_transport import Task, Pair, Offline, NativeTarget

APPS = {"agent-chrome":"com.google.Chrome", "chrome":"com.google.Chrome",
        "brave":"com.brave.Browser", "chromium":"org.chromium.Chromium",
        "edge":"com.microsoft.edgemac", "firefox":"org.mozilla.firefox", "safari":"com.apple.Safari"}
ROLES = ("button","link","textbox","searchbox","combobox")
GUIDANCE = ("Use browser_control first for page actions. Unspecified browser: signed-in Agent Chrome, "
            "open a new background task with the requested url. Preserve a selected browser, profile, "
            "window or tab: controls with browser=current or the exact browser and window, plus tab for "
            "an explicitly shared tab. Use tabs with a browser name to find already connected pages, "
            "including hidden sharing sessions. Choose the matching target yourself. "
            "Playwright first, then verified same-target background computer use. "
            "Never switch sessions or retry uncertain input. Use workspace tools for browser chrome and Mac apps. ")
SCHEMA = {
    "action":{"type":"string","enum":["open","tabs","controls","press","set_text","enter","close"]},
    "browser":{"type":"string","enum":[*APPS,"current"]},
    "url":{"type":"string","description":"open only. Explicit HTTP(S) destination in a new Agent Chrome task."},
    "window":{"type":"string","description":"Exact window ID from workspace_inspect."},
    "tab":{"type":"string","description":"Existing tab code from a user-approved Playwright connection."},
    "profile":{"type":"string","description":"Exact paired profile directory name. No profile switching."},
    "mode":{"type":"string","enum":["background","minimized"]},
    "target":{"type":"string","description":"Immutable tab handle from open or controls."},
    "ticket":{"type":"string","description":"One-use authorization from the latest controls result for this target."},
    "role":{"type":"string","enum":list(ROLES)}, "label":{"type":"string","maxLength":200},
    "text":{"type":"string","maxLength":512},
    "expect_enabled":{"type":"string","maxLength":200,"description":"For a reactive editor, verify this exact "
                      "button becomes enabled after set_text. Never presses the button."},
}
BIND = {"browser","profile","window","tab","mode"}
UNKNOWN = "Outcome unknown. Check this exact target before further action. Never repeat input automatically."
DENIED = "Protected, ambiguous, disabled or changed target. No fallback or retry."
MISSING = "No verified background connection to that tab. No other window or profile selected."


def address(value):
    value = single_line(value,4096)
    try:
        url = urlsplit(value)
        valid = (url.scheme in ("http","https") and url.hostname and url.port != 0 and
                 "@" not in url.netloc and "\\" not in value and not any(x.isspace() for x in value))
    except ValueError:
        valid = False
    require(valid, "Use an exact HTTP(S) address without credentials.")
    return value


def check_name(args):
    if "role" in args:
        require(args["role"] in ROLES, "Unsupported control role.")
    if "label" in args:
        name = single_line(args["label"],200).strip()
        require(name and not re.search(r"password|passcode|one.time code|recovery key|verification code|security code|credit card|^(always allow|allow|grant access|authorize|open system settings)\b",name,re.I),
                DENIED)


def checked(reply):
    require(isinstance(reply,dict) and "refused" not in reply and "error" not in reply, DENIED)
    return reply


class Target:
    def __init__(self, desk, browser, mode, window=None):
        self.desk, self.browser, self.mode, self.window = desk, browser, mode, window
        self.app = APPS[browser]
        self.helper = NativeTarget(desk)
        self.key = secrets.token_hex(16)
        self.driver = self.doc = self.anchor = self.ticket = None
        self.paired = self.by_window = False
        self.bounds = None
        self.choices = set()
        self.title = ""
        self.guard()

    def guard(self, write=False):
        self.desk.gate.check_enabled()
        require(self.desk.workspace and not self.desk.demo and self.desk.allows(self.app), DENIED)
        if write:
            self.desk.gate.check()

    def native(self, action, **params):
        request = dict(op="workspace",action=action,app=self.app,window=self.window,**params)
        if self.mode=="minimized":
            request["stayMinimized"] = True
        if self.anchor:
            request["pageGuard"] = self.anchor
        return self.helper.call("inspect" if action in ("page_target","controls","window_status") else "control",request)

    def bind(self, args):
        # Pairing is deliberate. A private tab code retains the exact page object even
        # after another tab is selected. Never use a URL alone to identify a tab.
        if args.get("browser")=="current":
            self.window = self.native("window_status",current=True).get("window")
            require(self.window,MISSING)
        tab = args.get("tab")
        if "tab" not in args and self.browser in ("brave","chrome","edge","chromium"):
            tag = hashlib.sha256((self.browser+":"+self.window).encode()).hexdigest()[:10]
            matches = []
            for entry in (self.desk.gate.root/"tabs").glob(tag+"*.sock"):
                if not re.fullmatch("[a-f0-9]{32}",entry.stem):
                    continue
                try:
                    info = checked(Pair(self.desk.gate.root,entry.stem).call({"action":"identity"}))
                except Offline:
                    continue
                if info.get("visible") and ("profile" not in args or args["profile"]==info.get("profile")):
                    matches.append(entry.stem)
            require(len(matches)<=1,"Several tabs match. Use the exact shared tab code.")
            if matches:
                tab = matches[0]
                args = dict(args,tab=tab)
                self.by_window = True
        if "tab" in args:
            require(isinstance(tab,str) and re.fullmatch("[a-f0-9]{32}",tab)
                    and self.browser in ("brave","chrome","edge","chromium"), MISSING)
            self.driver = Pair(self.desk.gate.root,tab)
            try:
                hello = checked(self.driver.call(dict(action="identity")))
            except Offline as exc:
                raise DeskError(MISSING) from exc
            require(hello.get("tab")==tab and hello.get("browser")==self.browser
                    and hello.get("window")==self.window and hello.get("doc")
                    and ("profile" not in args or args["profile"]==hello.get("profile")),MISSING)
            require(not self.by_window or hello.get("visible"),DENIED)
            self.doc, self.paired = hello["doc"], True
            self.bounds = hello.get("bounds")
            self.check_window()
            # Native fallback is possible only when we observed the paired, active
            # document in this window. A hidden page cannot borrow its neighbour.
            if hello.get("visible") and self.mode != "minimized":
                state = self.native("page_target")
                require(state.get("url")==self.doc["url"],DENIED)
                self.anchor = state["guard"]
        else:
            require("profile" not in args, "A selected profile requires a matching shared tab.")
            state = self.native("page_target", current=args.get("browser")=="current")
            require(state.get("window") and state.get("guard"),MISSING)
            self.window, self.anchor = state["window"], state["guard"]

    def check_window(self):
        state = self.native("window_status")
        bounds = state.get("bounds")
        require(state.get("unique") and state.get("window")==self.window
                and isinstance(bounds,list) and isinstance(self.bounds,list)
                and len(bounds)==len(self.bounds)==4
                and all(type(a) in (int,float) and type(b) in (int,float) and abs(a-b)<=2
                        for a,b in zip(bounds,self.bounds)), DENIED)

    def alive(self):
        self.guard()
        if self.paired:
            self.check_window()
        elif self.anchor:
            self.native("page_target")
        else:
            require(self.driver is not None, MISSING)

    def inspect(self, filters):
        self.ticket = None
        self.alive()
        reply = None
        if self.driver:
            try:
                reply = checked(self.driver.call(dict(action="controls",doc=self.doc,**filters)))
                require(reply.get("doc") and (not self.doc or self.doc==reply["doc"]),DENIED)
                self.doc = reply["doc"]
                self.title = str(reply.get("title",""))[:180]
                if self.anchor and reply.get("unavailable")=="missing" and reply.get("dispatched") is False:
                    reply = None
            except Offline:
                pass
        if reply is None:
            require(self.anchor,MISSING)
            native = dict(filters,scope="web")
            if native.get("role") in ROLES[2:]:
                native["role"]="field"
            reply = self.native("controls",**native)
            route = "accessibility"
        else:
            route = "playwright"
        self.guard()
        controls = [{"label":x["label"],"role":"textbox" if x["role"]=="field" else x["role"]}
                    for x in reply.get("controls",[])]
        self.choices = {(x["role"],x["label"]) for x in controls}
        self.ticket = secrets.token_hex(16)
        self.expires = time.monotonic()+45
        self.route = route
        return dict(route=route,browser=self.browser,window=self.window,mode=self.mode,target=self.key,
                    title=self.title, ticket=self.ticket,controls=controls,truncated=bool(reply.get("truncated")))

    def verify_after_failure(self, data):
        # A transport disconnect cannot tell us whether a click was delivered.
        # Limit the outcome check to a read. Never infer a failed send from a missing label.
        try:
            state = self.inspect(dict(role=data["role"],label=data["label"]))
            return "The control is still present." if state["controls"] else "Control no longer enabled or present."
        except (DeskError,Offline,OSError):
            return "The target could not be verified."
        finally:
            self.ticket = None

    def enabled(self, label, route):
        fields = dict(action="controls",role="button",label=label)
        if route=="playwright":
            try:
                row = checked(self.driver.call(dict(fields,doc=self.doc)))
            except Offline as exc:
                raise DeskError(MISSING) from exc
            require(row.get("doc")==self.doc,DENIED)
        else:
            row = self.native(**fields,scope="web")
        items = row.get("controls")
        require(isinstance(items,list) and not row.get("truncated") and len(items)<=1,DENIED)
        return items==[dict(role="button",label=label)]

    def receipt(self, reply, route, expect):
        if expect:
            try:
                require(self.enabled(expect,route),DENIED)
            except DeskError as exc:
                raise DeskError("Edit dispatched but the button transition was not verified. "
                                "Check the draft. Do not repeat or submit.") from exc
        return dict(ok=True,input_sent=True,route=route,retained=reply.get("retained"),
                    application_verified=reply.get("application_verified"),
                    button_enabled=bool(expect) or None,
                    note="Check app state before further actions. No submission is inferred from a field value.")

    def write(self, args):
        require(self.ticket and self.ticket==args.get("ticket") and self.expires>time.monotonic(),
                "Use fresh controls for this target. A ticket expires after 45 seconds or one action.")
        self.ticket = None
        action = args["action"]
        role = args.get("role","button" if action=="press" else "textbox")
        label = args.get("label")
        require(role in (ROLES[:2] if action=="press" else ROLES[2:]) and (role,label) in self.choices,
                "Inspect the exact enabled role and label in this target first.")
        data = dict(action=action,role=role,label=label)
        if action=="set_text":
            data["text"] = single_line(args.get("text"))
        self.alive()
        self.guard(True)
        expect = args.get("expect_enabled")
        if "expect_enabled" in args:
            check_name(dict(label=expect))
            require(not self.enabled(expect,self.route),"Expected a disabled button before editing. No input sent.")
        if self.driver and self.route=="playwright":
            try:
                ready = checked(self.driver.call(dict(action="identity",doc=self.doc)))
                require(ready.get("doc")==self.doc,DENIED)
            except Offline:
                ready = None
            if ready:
                self.guard(True)
                try:
                    result = checked(self.driver.call(dict(data,doc=self.doc)))
                except Offline:
                    result = {}
                if result.get("ok") is True and result.get("input_sent") is True:
                    return self.receipt(result,"playwright",expect)
                if not (result.get("unavailable")=="missing" and result.get("dispatched") is False):
                    raise DeskError(UNKNOWN+" "+self.verify_after_failure(data))
        require(self.anchor and action!="enter",MISSING)
        if self.paired:
            self.native("page_target")
        if expect and self.route=="playwright":
            require(not self.enabled(expect,"accessibility"),DENIED)
        self.guard(True)
        native = dict(data, scope="web", role="field" if action=="set_text" else role)
        answer = self.native(**native)
        require(answer.get("ok") is True, UNKNOWN)
        return self.receipt(answer,"accessibility",expect)

    def frame(self):
        self.alive()
        require(self.driver and self.doc, "Tab recording needs an explicitly connected Playwright page.")
        try:
            reply = checked(self.driver.call(dict(action="frame",doc=self.doc)))
        except Offline as exc:
            raise DeskError(MISSING) from exc
        require(reply.get("jpeg"),MISSING)
        self.guard()
        return reply["jpeg"]

    def close(self):
        self.ticket = None
        self.helper.close()
        if self.driver and not self.paired:
            self.driver.close()


class Router:
    def __init__(self, desk):
        self.desk = desk
        self.targets = {}
        self.legacy = {}
        self.selections = {}

    def tabs(self, args):
        """Discover only this session's pages and deliberately shared tab sockets."""
        self.desk.gate.check_enabled()
        browser = args.get("browser","agent-chrome")
        require(args.keys() <= {"action","browser","window","profile"} and
                isinstance(browser,str) and browser in APPS, "Specify a browser and optional window or profile.")
        require(self.desk.workspace and self.desk.allows(APPS[browser]),DENIED)
        window, profile = args.get("window"), args.get("profile")
        if window is not None:
            single_line(window,200)
        if profile is not None:
            single_line(profile,200)
        pages = []
        for obj in self.targets.values():
            if obj.browser != browser or not obj.driver or not obj.doc:
                continue
            if (window is not None and obj.window != window) or profile is not None:
                continue
            pages.append(dict(target=obj.key,window=obj.window,mode=obj.mode,title=obj.title,
                              site=urlsplit(obj.doc["url"]).hostname))
        if browser in ("brave","chrome","edge","chromium"):
            for entry in (self.desk.gate.root/"tabs").glob("*.sock"):
                if not re.fullmatch("[a-f0-9]{32}",entry.stem):
                    continue
                if window and not entry.stem.startswith(hashlib.sha256((browser+":"+window).encode()).hexdigest()[:10]):
                    continue
                try:
                    info = checked(Pair(self.desk.gate.root,entry.stem).call({"action":"identity","describe":True}))
                except (Offline,DeskError):
                    continue
                if info.get("browser")!=browser or info.get("tab")!=entry.stem or not isinstance(info.get("doc"),dict):
                    continue
                if window and info.get("window")!=window or profile and info.get("profile")!=profile:
                    continue
                if not isinstance(info.get("window"),str) or not isinstance(info["doc"].get("url"),str):
                    continue
                try:
                    site = urlsplit(info["doc"]["url"]).hostname
                except ValueError:
                    continue
                self.selections[entry.stem] = info["doc"]
                pages.append(dict(tab=entry.stem,window=info["window"],visible=bool(info.get("visible")),
                                  site=site,title=str(info.get("title",""))[:180]))
        self.desk.gate.check_enabled()
        return [encode_text(dict(browser=browser,tabs=pages))]

    def named_page(self, request):
        """Keep old workspace page calls on the same pinned driver between read and write."""
        app, window = request["app"], request["window"]
        browser = next((k for k,v in APPS.items() if v==app and k!="agent-chrome"), None)
        require(browser,"Use a supported browser.")
        slot = (app,window)
        fields = {k: request[k] for k in ("label","role") if k in request}
        if fields.get("role")=="field":
            fields["role"]="textbox"
        check_name(fields)
        target = self.legacy.pop(slot,None)
        if request["action"]=="controls":
            if target:
                target.close()
            require(len(self.legacy)<16,"Too many open window targets.")
            target = self.bind(dict(browser=browser,window=window),False)
            try:
                result = target.inspect(fields)
            except Exception:
                target.close()
                raise
            self.legacy[slot] = target
            return dict(scope="web", route=result["route"], truncated=result["truncated"],
                        controls=[dict(label=item["label"],role="field" if item["role"] in ROLES[2:]
                                       else item["role"]) for item in result["controls"]])
        require(target,"Inspect this exact window with scope=web before page input.")
        try:
            if "text" in request:
                fields["text"] = request["text"]
            return target.write(dict(fields, action=request["action"], ticket=target.ticket))
        finally:
            target.close()

    def select(self, args):
        key = args.get("target")
        require(isinstance(key,str) and key in self.targets,"Unknown target. No other browser selected.")
        return self.targets[key]

    def bind(self,args,opening):
        require(len(self.targets)<16,"Close an unused target first.")
        mode = args.get("mode","background")
        require(mode in ("background","minimized"),"Only background or minimized tasks are supported.")
        browser = args.get("browser","agent-chrome")
        if browser=="current":
            current = self.desk.live("inspect",{"op":"status"}).get("app")
            browser = next((k for k,v in APPS.items() if v==current and k!="agent-chrome"),None)
        require(isinstance(browser,str) and browser in APPS,"Select a supported browser.")
        if opening:
            require(browser=="agent-chrome" and not ({"window","profile","tab"} & args.keys()),
                    "Open only creates a new Agent Chrome task. For an existing tab use controls.")
            url = address(args.get("url"))
            obj = Target(self.desk,browser,mode)
            obj.guard(True)
            obj.driver = Task(mode)
            try:
                obj.guard(True)
                obj.driver.tool("browser_navigate",{"url":url})
            except (Offline,DeskError) as exc:
                obj.close()
                raise DeskError("Could not confirm navigation. No retry or browser switch.") from exc
        else:
            require(browser!="agent-chrome", "Use open for a new Agent Chrome task or select the existing browser and window.")
            require(("window" in args or args.get("browser")=="current") and
                    not ("tab" in args and "window" not in args),"Select the exact window or use browser=current.")
            window = single_line(args["window"],200) if "window" in args else None
            obj = Target(self.desk,browser,mode,window)
            try:
                obj.bind(args)
                if "tab" in args and args["tab"] in self.selections:
                    require(self.selections[args["tab"]]==obj.doc, "The shared tab navigated. Inspect its identity again.")
            except Exception:
                obj.close()
                raise
        return obj

    def run(self,args):
        action = args.get("action")
        require(action in SCHEMA["action"]["enum"], "Unknown browser operation.")
        if action=="tabs":
            return self.tabs(args)
        opening = action=="open"
        reading = action=="controls"
        fields = {"action","target"}
        if opening or (reading and "target" not in args):
            fields = {"action",*BIND}
        if opening:
            fields.add("url")
        if reading or action in ("set_text","press","enter"):
            fields.update(["label","role"])
        if action in ("set_text","press","enter"):
            fields.add("ticket")
        if action=="set_text":
            fields.update(["text","expect_enabled"])
        require(args.keys()<=fields,"Do not mix target selectors or unrelated fields.")
        check_name(args)
        if action=="close":
            obj = self.select(args)
            del self.targets[obj.key]
            obj.close()
            return [encode_text({"released":True})]
        if not reading:
            self.desk.release()
            with self.desk.gate.locked() as lock:
                self.desk.gate.check()
                require(not self.desk.gate.read(lock),"Another agent reserved input.")
                if not opening:
                    return [encode_text(self.select(args).write(args))]
                obj = self.bind(args,True)
        else:
            obj = self.select(args) if "target" in args else self.bind(args,False)
        try:
            result = obj.inspect({k:args[k] for k in ("label","role") if k in args})
        except Exception:
            if obj.key not in self.targets:
                obj.close()
            raise
        self.targets[obj.key] = obj
        return [encode_text(result)]

    def close(self):
        for target in (*self.targets.values(),*self.legacy.values()):
            target.close()
        self.targets.clear()
        self.legacy.clear()
        self.selections.clear()
