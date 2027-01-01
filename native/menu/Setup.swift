import AppKit
import WebKit

// Only read the index. The worker owns credentials and validates the chosen
// account again before it accepts a turn. MCP registration is independent.
struct AssistantState {
    private struct Index: Decodable {
        let ids: [String]
        let current: String?
    }
    let hasAccounts: Bool
    let hasDefault: Bool

    init(directory: URL = Access.shared.root.appendingPathComponent("assistant")) {
        let file = directory.appendingPathComponent("preferences.json")
        let info = try? file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        guard info?.isRegularFile == true, info?.isSymbolicLink != true,
              (info?.fileSize ?? Int.max) <= 262144,
              let data = try? Data(contentsOf: file),
              let index = try? JSONDecoder().decode(Index.self, from: data) else {
            hasAccounts = false
            hasDefault = false
            return
        }
        hasAccounts = !index.ids.isEmpty
        guard let id = index.current, index.ids.contains(id),
              id.range(of: #"^(api|account)-[a-f0-9]{64}$"#, options: .regularExpression) != nil else {
            hasDefault = false
            return
        }
        let profile = directory.appendingPathComponent(id + ".json")
        let attrs = try? profile.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
        hasDefault = attrs?.isRegularFile == true && attrs?.isSymbolicLink != true
    }

    func shouldWelcome(defaults: UserDefaults = .standard, connected: Bool) -> Bool {
        !hasAccounts && !connected && defaults.string(forKey: "assistantMode") == nil
            && !defaults.bool(forKey: "dismissedWelcome")
    }
}

enum AssistantRuntime {
    static let resources = Bundle.main.resourceURL!
    static let archive = resources.appendingPathComponent("pointdesk.pyz")
    static let worker = resources.appendingPathComponent("live/worker.cjs")
    static let node: URL? = {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return ["\(home)/.local/node/bin/node", "/opt/homebrew/bin/node",
                "/usr/local/bin/node", "\(home)/.local/bin/node"]
            .map { URL(fileURLWithPath:$0) }
            .first { FileManager.default.isExecutableFile(atPath:$0.path) }
    }()
    static func usage() { NSWorkspace.shared.open(URL(string:"https://chatgpt.com/settings/usage")!) }
}

@MainActor
final class SetupPanel: NSWindow {
    override var canBecomeKey: Bool { true }
}

@MainActor
final class Setup: NSObject, WKScriptMessageHandler, WKNavigationDelegate, NSWindowDelegate {
    enum Entry: String { case welcome, settings, voice, keyboard }
    private var window: SetupPanel?
    private var page: WKWebView?
    private var worker: LivePipe?
    private var registering = false
    private var entry: Entry = .welcome
    private var complete = false
    private let folder = AssistantRuntime.resources.appendingPathComponent("setup")
    private let show: @MainActor (SetupPanel) -> Void
    var onFinish: ((String)->Void)?
    var onStart: ((Bool)->Void)?

    init(show: @escaping @MainActor (SetupPanel) -> Void = { $0.makeKeyAndOrderFront(nil) }) {
        self.show = show
        super.init()
    }

    func requestQuick(withMic: Bool, state: AssistantState = AssistantState()) {
        if complete && isPresented { dismiss() }
        if !isPresented && state.hasDefault { onStart?(withMic) }
        else { present(withMic ? .voice : .keyboard) }
    }

    var isPresented: Bool { window != nil }
    func present(_ destination: Entry = .settings) {
        if let window {
            // A waveform click may arrive over an untouched first-run page.
            // Never discard an account form or a pending sign-in.
            if entry != destination && (destination == .voice || destination == .keyboard) {
                page?.evaluateJavaScript("window.enterQuick('\(destination.rawValue)')") { [weak self, weak window] moved, _ in
                    if moved as? Bool == true, let window, self?.window === window {
                        if self?.entry == .welcome { UserDefaults.standard.set(true, forKey: "dismissedWelcome") }
                        self?.entry = destination
                    }
                }
            }
            show(window)
            return
        }
        entry = destination
        complete = false
        let frame = NSRect(x:0,y:0,width:720,height:596)
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.userContentController.addUserScript(WKUserScript(
            source: "window.pointDeskEntry = '\(destination.rawValue)'",
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
        configuration.userContentController.add(self, name:"pointdesk")
        let web = WKWebView(frame:frame, configuration:configuration)
        web.setValue(false, forKey:"drawsBackground")
        web.navigationDelegate = self
        page = web
        let panel = SetupPanel(contentRect:frame,styleMask:[.borderless],backing:.buffered,defer:false)
        panel.delegate = self
        panel.title = "Set up PointDesk"
        panel.backgroundColor = .clear
        panel.isOpaque = false
        panel.hasShadow = true
        panel.isReleasedWhenClosed = false
        panel.contentView = web
        panel.center()
        window = panel
        web.loadFileURL(folder.appendingPathComponent("setup.html"),allowingReadAccessTo:folder)
        show(panel)
    }
    func windowWillClose(_ notification:Notification) {
        page?.configuration.userContentController.removeScriptMessageHandler(forName:"pointdesk")
        page = nil
        window = nil
        worker?.stop()
        worker = nil
        if entry == .welcome { UserDefaults.standard.set(true, forKey: "dismissedWelcome") }
    }
    func dismiss() { window?.close() }
    func webView(_ webView:WKWebView, decidePolicyFor navigationAction:WKNavigationAction,
                 decisionHandler:@escaping (WKNavigationActionPolicy)->Void) {
        let allowed = navigationAction.request.url?.standardizedFileURL == folder.appendingPathComponent("setup.html").standardizedFileURL
        decisionHandler(allowed && navigationAction.targetFrame?.isMainFrame == true ? .allow : .cancel)
    }
    private func reply(_ event:[String:Any]) {
        if let kind=event["event"] as? String {
            if kind=="open" {
                guard let str=event["url"] as? String, let url=URL(string:str),
                      url.scheme=="https",url.host=="auth.openai.com",url.path=="/api/accounts/authorize",
                      url.user==nil,url.password==nil,url.port==nil else { return }
                NSWorkspace.shared.open(url)
                return
            }
            if kind=="saved" {
                complete = true
                onFinish?("quick")
                if entry == .voice || entry == .keyboard {
                    let microphone = entry == .voice
                    dismiss()
                    onStart?(microphone)
                    return
                }
            }
            if kind=="registered" { complete = true; onFinish?("mcp") }
        }
        page?.callAsyncJavaScript("window.fromMac(data)",arguments:["data":event],in:nil,in:.page,
                                 completionHandler:nil)
    }
    private func register(_ client:String, control:Bool) {
        guard !registering, ["codex","antigravity"].contains(client), let source = page else {return}
        registering = true
        let archive = AssistantRuntime.archive.path
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        DispatchQueue.global(qos:.userInitiated).async { [weak self,weak source] in
            let p=Process(), log=Pipe()
            p.executableURL=URL(fileURLWithPath:"/usr/bin/python3")
            p.arguments=["-I",archive,"install","--client",client]+(control ? ["--workspace"] : [])
            p.environment=ProcessInfo.processInfo.environment.merging(["PATH":"\(home)/.local/node/bin:\(home)/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"]){_,new in new}
            p.standardInput=FileHandle.nullDevice
            p.standardOutput=FileHandle.nullDevice
            p.standardError=log
            var ok=false, existing=false
            do {
                try p.run()
                let report=String(decoding:log.fileHandleForReading.readDataToEndOfFile(),as:UTF8.self)
                p.waitUntilExit()
                ok=p.terminationStatus==0
                existing=report.contains("already registered") || report.contains("different PointDesk entry")
            } catch {}
            let message=existing ? "This client already has PointDesk. Its existing settings were preserved." :
                "Registration failed. Check the client installation and local settings."
            let result:[String:Any] = ok ? ["event":"registered"] : ["event":"error","text":message]
            DispatchQueue.main.async { [weak self,weak source] in
                self?.registering=false
                if let source,source===self?.page {self?.reply(result)}
            }
        }
    }
    func userContentController(_ controller:WKUserContentController,didReceive message:WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.webView === page,
              let args=message.body as? [String:Any],let op=args["op"] as? String else {return}
        switch op {
        case "drag":
            if let event=NSApp.currentEvent, event.type == .leftMouseDown {window?.performDrag(with:event)}
        case "close","finish": dismiss()
        case "usage": AssistantRuntime.usage()
        case "privacy":
            // Navigate only on a user click. macOS handles the choice.
            let panes=["screen":"ScreenCapture","mic":"Microphone","access":"Accessibility"]
            guard let key=args["pane"] as? String,let pane=panes[key],
                  let url=URL(string:"x-apple.systempreferences:com.apple.preference.security?Privacy_"+pane) else { return }
            NSWorkspace.shared.open(url)
        case "register": register(args["client"] as? String ?? "",control:args["control"] as? Bool ?? false)
        case "list","signin","api","save","activate","disconnect","choose","models","cancel":
            if op == "activate" && entry != .voice && entry != .keyboard { return }
            guard let node=AssistantRuntime.node else {
                let text="Quick tasks needs Node.js 20.11 or later on this Mac. MCP is still available."
                if op=="list" {reply(["event":"settings","accounts":[],"presets":[],"unavailable":text])}
                else {reply(["event":"error","text":text])}
                return
            }
            if worker == nil {
                let child=LivePipe()
                worker=child
                do {
                    try child.start(program:node,arguments:[AssistantRuntime.worker.path,"setup"]) {
                        [weak self,weak child] event in
                        DispatchQueue.main.async {
                            guard let self, let child, self.worker === child else {return}
                            if event["event"] as? String == "exit" {
                                self.worker=nil
                                self.reply(["event":"error","text":"Setup disconnected. Check the Node.js runtime."])
                            } else {self.reply(event)}
                        }
                    }
                } catch {worker=nil;reply(["event":"error","text":"Couldn’t start the connection helper."]);return}
            }
            worker?.send(args)
        default: return
        }
    }
}
