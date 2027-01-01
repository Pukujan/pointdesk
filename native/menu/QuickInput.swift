import AppKit
import ApplicationServices
import Carbon.HIToolbox

// A typed Live tool executed by the app that owns the user's macOS consent.
// Launch Services and keyboard events have no dependency on screen capture.
enum QuickInput {
    struct Request: Decodable {
        let app, url, key, text: String?
    }
    struct Failure: Error {
        let message: String
        init(_ message: String) {self.message=message}
    }
    static let codes: [String: Int] = [
        "a":0,"s":1,"d":2,"f":3,"h":4,"g":5,"z":6,"x":7,"c":8,"v":9,"b":11,
        "q":12,"w":13,"e":14,"r":15,"y":16,"t":17,"1":18,"2":19,"3":20,"4":21,
        "6":22,"5":23,"=":24,"9":25,"7":26,"-":27,"8":28,"0":29,"]":30,"o":31,
        "u":32,"[":33,"i":34,"p":35,"l":37,"j":38,"'":39,"k":40,";":41,"\\":42,
        ",":43,"/":44,"n":45,"m":46,".":47,"`":50,"plus":24,"equal":24,"minus":27,
        "return":36,"enter":36,"tab":48,"space":49,"backspace":51,"delete":51,"escape":53,
        "esc":53,"forwarddelete":117,"home":115,"end":119,"pageup":116,"pagedown":121,
        "left":123,"right":124,"down":125,"up":126,"f1":122,"f2":120,"f3":99,"f4":118,
        "f5":96,"f6":97,"f7":98,"f8":100,"f9":101,"f10":109,"f11":103,"f12":111,
        "f13":105,"f14":107,"f15":113,"f16":106,"f17":64,"f18":79,"f19":80,"f20":90
    ]
    static func chord(_ value: String) throws -> (CGKeyCode, CGEventFlags) {
        let name=value.lowercased().replacingOccurrences(of:" ",with:"").replacingOccurrences(of:"arrow",with:"")
        var parts=(name.hasSuffix("++") ? String(name.dropLast())+"plus":name).components(separatedBy:"+")
        guard let last=parts.popLast(),let key=codes[last] else {throw Failure("Unknown key name.")}
        var mask:CGEventFlags = last=="plus" ? [.maskShift] : []
        for mod in parts {
            switch mod {
            case "command","cmd","⌘":mask.insert(.maskCommand)
            case "option","alt","opt","⌥":mask.insert(.maskAlternate)
            case "shift","⇧":mask.insert(.maskShift)
            case "control","ctrl","⌃":mask.insert(.maskControl)
            case "fn":mask.insert(.maskSecondaryFn)
            default:throw Failure("Unknown keyboard modifier.")
            }
        }
        return (CGKeyCode(key),mask)
    }

    static func checkAccess() throws {
        guard Access.shared.enabled,!FileManager.default.fileExists(atPath:Access.shared.root.appendingPathComponent("paused").path)
        else { throw Failure("PointDesk input is paused.") }
    }

    @MainActor static func perform(_ request:Request) async throws -> [String:Any] {
        try checkAccess()
        let workspace=NSWorkspace.shared
        if let address=request.url {
            guard let url=URL(string:address), ["https","http"].contains(url.scheme?.lowercased() ?? ""),
                  url.host?.isEmpty == false,url.user == nil,url.password == nil,
                  request.key == nil, request.text == nil else {throw Failure("Invalid web address.")}
            let application:URL?
            if let id=request.app {
                guard NSRunningApplication.runningApplications(withBundleIdentifier:id).count<=1 else {
                    throw Failure("Several browser sessions are open. Choose a specific tab.")
                }
                application=workspace.urlForApplication(withBundleIdentifier:id)
            } else {application=workspace.urlForApplication(toOpen:url)}
            guard let destination=application else {throw Failure("Couldn't find that browser.")}
            let opened=try await workspace.open([url],withApplicationAt:destination,configuration:NSWorkspace.OpenConfiguration())
            guard let identifier=opened.bundleIdentifier,request.app==nil || identifier==request.app else {
                throw Failure("The browser did not confirm the requested destination.")
            }
            return ["ok":true,"app":identifier,"front":opened.isActive,"navigation":"URL handed to browser. Page load unverified."]
        }

        guard let id=request.app,let app=workspace.frontmostApplication,app.bundleIdentifier==id, !app.isTerminated else {
            throw Failure("The active application changed. No input sent.")
        }
        let pid=app.processIdentifier
        guard CGPreflightPostEventAccess() else {throw Failure("macOS has not enabled keyboard input for PointDesk. Check Accessibility.")}
        func post(_ code:CGKeyCode, _ flags:CGEventFlags, _ units:[UniChar]=[]) throws {
            try checkAccess()
            guard !IsSecureEventInputEnabled(), workspace.frontmostApplication?.processIdentifier==pid, !app.isTerminated,
                  let down=CGEvent(keyboardEventSource:nil,virtualKey:code,keyDown:true),
                  let up=CGEvent(keyboardEventSource:nil,virtualKey:code,keyDown:false) else {
                throw Failure("Focus changed or secure input is on. Check the field before continuing.")
            }
            for event in [down,up] {
                event.flags=flags
                if !units.isEmpty { event.keyboardSetUnicodeString(stringLength:units.count,unicodeString:units) }
                event.postToPid(pid)
            }
        }
        if let key=request.key,request.text==nil {
            let (code,flags)=try chord(key)
            try post(code,flags)
        } else if let text=request.text,!text.isEmpty,request.key==nil {
            var batch=[UniChar]()
            for scalar in text.unicodeScalars {
                if batch.count+scalar.utf16.count>20 {try post(0,[],batch);batch=[]}
                batch.append(contentsOf:scalar.utf16)
            }
            if !batch.isEmpty {try post(0,[],batch)}
        } else {throw Failure("Supply a key or text.")}
        return ["ok":true,"input_sent":true,"app":id,"result":"Keyboard events sent. Check the app for their effect."]
    }

    @MainActor static func run() async {
        let response:[String:Any]
        do {
            let request=try JSONDecoder().decode(Request.self,from:FileHandle.standardInput.readDataToEndOfFile())
            response=try await perform(request)
        }catch{
            response=["ok":false,"error":(error as? Failure)?.message ?? "Couldn’t confirm this Mac action. Check its result."]
        }
        if let data=try? JSONSerialization.data(withJSONObject:response){FileHandle.standardOutput.write(data)}
    }
}
