// Receive close events from real WebKit, then check the launch decision
// in an independent process. The parent gives this bundle a unique domain.
import AppKit
import WebKit

@main @MainActor enum RelaunchCheck {
    enum Issue:Error {case test}
    static func check(_ ok: Bool)throws {if !ok {throw Issue.test}}
    static func wait(_ predicate:()async throws->Bool)async throws {
        for _ in 0..<300 {
            if try await predicate(){return}
            try await Task.sleep(nanoseconds:30_000_000)
        }
        throw Issue.test
    }
    static func main()async {
        do {try await exercise()}catch{print("Relaunch check failed");exit(1)}
    }
    static func exercise()async throws {
        let app=NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let mode=CommandLine.arguments[1]
        let root=Bundle.main.bundleURL.deletingLastPathComponent()
        let id=Bundle.main.bundleIdentifier!
        try check(id.hasPrefix("local.pointdesk.test.reopen.") && root.lastPathComponent.hasPrefix("pd-reopen-"))
        let defaults=UserDefaults.standard
        let state=AssistantState(directory:root.appendingPathComponent("empty"))
        try check(!state.hasAccounts && !state.hasDefault && !state.shouldWelcome(connected:true))
        if mode=="check" {
            try check(!state.shouldWelcome(connected:false) && defaults.bool(forKey:"dismissedWelcome"))
            defaults.removePersistentDomain(forName:id)
            try check(defaults.synchronize() && state.shouldWelcome(connected:false))
            return
        }
        try check(mode=="launch" && state.shouldWelcome(connected:false))
        var panel:SetupPanel?
        let setup=Setup(show:{panel=$0})
        defer {setup.dismiss()}
        setup.present(.welcome)
        guard let web=panel?.contentView as? WKWebView else {throw Issue.test}
        func js(_ expression:String)async throws {
            _=try await web.evaluateJavaScript(expression+";void 0")
        }
        func verify(_ expression:String)async throws {
            try await wait {
                (try? await web.evaluateJavaScript(expression)) as? Bool == true
            }
            try check(panel?.isVisible==false && !app.isActive)
        }
        try await verify("ready && document.querySelector('h1').textContent==='Your Mac, by voice'")
        try await js("$('close').click()")
        try await wait {!setup.isPresented}
        try check(defaults.bool(forKey:"dismissedWelcome") && defaults.synchronize())
        setup.present(.settings)
        guard let page=panel?.contentView as? WKWebView else {throw Issue.test}
        func test(_ query:String)async throws {
            try await wait {(try? await page.evaluateJavaScript(query)) as? Bool == true}
            try check(panel?.isVisible==false && !app.isActive)
        }
        func run(_ expression:String)async throws {
            _=try await page.evaluateJavaScript(expression+";void 0")
        }
        try await test("ready && document.querySelector('h1').textContent==='How will you use PointDesk?'")
        try await run("$('next').click();document.querySelectorAll('.option')[1].click();$('next').click()")
        try await test("document.querySelector('h1').textContent==='Connect an API'")
        try await run("$('next').click()")
        try await test("$('problem')?.textContent==='Enter the API base URL and model ID.'")
        for (base,message) in [
            ("not-an-address","Enter a full API base URL."),
            ("http://example.invalid","Use HTTPS or a local server on this Mac."),
            ("https://example.invalid/?x=1","Use HTTPS or a local server on this Mac.")
        ] {
            try await run("""
              if(!document.querySelector('input')) api();
              document.querySelector('input').value='\(base)';
              document.querySelector('input[placeholder="Model ID"]').value='example';
              $('next').click()
            """)
            try await test("$('problem')?.textContent.startsWith('\(message)') && !$('next').disabled")
            try await run("api()")
        }
        try await run("$('close').click()")
        try await wait {!setup.isPresented}
        try check(!app.isActive)
    }
}
