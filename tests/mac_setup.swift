// Run in isolation, with the native bridge replaced by an event collector.
// This web view is never presented and cannot open sign-in or write settings.
import Cocoa
import WebKit

@MainActor class Capture:NSObject, WKScriptMessageHandler {
    var events=[String]()
    var client=""
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let args=message.body as? [String:Any],let name=args["op"] as? String else {return}
        events.append(name)
        if name=="register" {client=args["client"] as? String ?? ""}
    }
}
@main enum Preview {
    @MainActor static func main() async throws {
        let app=NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let input=URL(fileURLWithPath:CommandLine.arguments[1]).standardizedFileURL
        let out=URL(fileURLWithPath:CommandLine.arguments[2]).standardizedFileURL
        let config=WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let capture=Capture()
        config.userContentController.add(capture,name:"pointdesk")
        let size=NSRect(x:0,y:0,width:720,height:596)
        let host=NSWindow(contentRect:size,styleMask:.borderless,backing:.buffered,defer:false)
        let web=WKWebView(frame:size,configuration:config)
        web.setValue(false,forKey:"drawsBackground")
        host.contentView=web
        web.loadFileURL(input.appendingPathComponent("setup.html"),allowingReadAccessTo:input)
        for _ in 0..<100 where capture.events.isEmpty { try await Task.sleep(nanoseconds:50_000_000) }
        guard capture.events==["list"] else { print("setup failed",capture.events);exit(1) }
        func js(_ s:String) async throws { _ = try await web.evaluateJavaScript(s+";void 0") }
        func snap(_ name:String) async throws {
            // WebKit pauses animation clocks while offscreen. Seek to each transition's final frame.
            try await js("document.getAnimations().forEach(a=>a.finish());scene.height=scene.target;scene.draw(52000)")
            try await Task.sleep(nanoseconds:250_000_000)
            let c=WKSnapshotConfiguration()
            c.snapshotWidth=1440
            c.afterScreenUpdates=false
            let img=try await web.takeSnapshot(configuration:c)
            let png=NSBitmapImageRep(data:img.tiffRepresentation!)!.representation(using:.png,properties:[:])!
            try png.write(to:out.appendingPathComponent(name+".png"))
            print(name,png.count)
        }
        try await js("window.fromMac({event:'settings',accounts:[],presets:[]})")
        try await snap("Welcome")
        try await js("$('next').click()")
        try await snap("Modes")
        try await js("$('next').click()")
        try await snap("Providers")
        try await js("$('next').click()")
        precondition(capture.events.last=="signin")
        try await js("document.querySelector('.link').click();document.querySelectorAll('.option')[1].click();$('next').click()")
        try await snap("API")
        try await js("document.querySelectorAll('input')[0].value='https://example.org/v1';document.querySelectorAll('input')[2].value='x';$('next').click()")
        precondition(capture.events.last=="api")
        try await js("mode();document.querySelectorAll('.option')[1].click();$('next').click()")
        try await snap("MCP")
        try await js("$('next').click();$('next').click()")
        precondition(capture.events.last=="register" && capture.client=="codex")
        try await js("agents();document.querySelectorAll('.option')[1].click();$('next').click();$('next').click()")
        precondition(capture.events.last=="register" && capture.client=="antigravity")
        try await js("window.fromMac({event:'registered'})")
        try await snap("Ready")

        // Exercise saved connections and model selection with inert fixture data.
        try await js("route='quick';useAPI=false;window.fromMac({event:'settings',current:'demo',presets:[],accounts:[{id:'demo',name:'Sample connection',kind:'chatgpt',connected:true}]})")
        try await snap("Saved")
        let clips=try await web.evaluateJavaScript("Array.from(document.querySelectorAll('.block')).some(e=>e.scrollHeight>e.clientHeight+1)")
        precondition(clips as? Bool == false)
        try await js("document.querySelector('.fields .link').click()")
        precondition(capture.events.last=="models")
        try await js("window.fromMac({event:'models',account:{id:'demo',name:'Sample connection'},models:['gpt-6-luna']})")
        let model=try await web.evaluateJavaScript("document.querySelector('select').value")
        precondition(model as? String=="gpt-6-luna")
        try await js("$('next').click()")
        precondition(capture.events.last=="choose")
        try await js("window.fromMac({event:'connected',account:{id:'demo'}})")
        try await snap("Access")
        let grants=try await web.evaluateJavaScript("document.querySelectorAll('input:checked').length")
        precondition(grants as? Int == 2)
        try await js("$('next').click()")
        precondition(capture.events.last=="save")
        // A waveform click can take over the untouched landing page. It must
        // preserve a typed form and never silently start a microphone.
        try await js("window.fromMac({event:'saved'});welcome()")
        let moved=try await web.evaluateJavaScript("window.enterQuick('voice')")
        precondition(moved as? Bool == true)
        let label=try await web.evaluateJavaScript("$('next').textContent")
        precondition(label as? String=="Start voice")
        try await js("window.enterQuick('keyboard');$('next').click()")
        precondition(capture.events.last=="save")
        try await js("api();document.querySelector('input').value='https://example.org/v1'")
        let kept=try await web.evaluateJavaScript("!window.enterQuick('voice') && document.querySelector('input').value==='https://example.org/v1'")
        precondition(kept as? Bool == true)
    }
}
