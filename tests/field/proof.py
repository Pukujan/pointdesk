"""Record real offscreen views. Replace only hardware and the profile location.
Usage on the test Mac: run stage.py with proof and pass a unique run and preset here.
All desktop traffic goes through an allowlisted forwarding proxy to one fixture.
"""
from pathlib import Path
import os,sys,platform,shutil,plistlib,subprocess as sp,wave,json,tempfile
src=Path(__file__).resolve().parent
repo=src.parents[1]
p=repo/'.build/matrix'
target=Path((p/'proof-target').read_text())
assert (target/'ready').exists() and not (target/'done').exists()
name,model=sys.argv[1:3]
window=name.startswith('window')
assert name.isalnum() and model in {'nano','flash'}
out=p/name
out.mkdir(mode=0o700,exist_ok=False)
app=out/'Voice Test.app/Contents'
mac=app/'MacOS';mac.mkdir(parents=True)
resources=app/'Resources'
candidate=Path(sys.argv[3] if len(sys.argv)>3 else p/'dev/PointDesk.app')/'Contents'
version=plistlib.loads((candidate/'Info.plist').read_bytes())['CFBundleShortVersionString']
shutil.copytree(candidate/'Resources',resources)
assert (resources/'pointdesk-native').read_bytes()==(target/'bin/restricted-control').read_bytes()
for item in ['restricted-control','pointdesk-native']:shutil.copy2(target/'bin'/item,resources/item)
(app/'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleExecutable='Check',CFBundleName='Voice Test',CFBundleShortVersionString=version,CFBundlePackageType='APPL',CFBundleIdentifier='local.pointdesk.test.voice',LSBackgroundOnly=True)))
def run(*args):sp.run(args,check=True,timeout=150)
for key,text in [('motion','What changed in the video? Name the first and last colors in order.'),('task','In Dispatch Studio, set boxes to twenty six. Set units to thirteen. Press calculate.'),
                 ('recall','From our conversation alone, what were the colors in order and which two numbers did you enter? Reply in digits for the numbers. Do not use any tools.')]:
 run('/usr/bin/say','-v','Samantha','-r','182','-o',out/(key+'.aiff'),text)
 run('/usr/bin/afconvert','-f','WAVE','-d','LEI16@16000','-c','1',out/(key+'.aiff'),out/(key+'.wav'))
 with wave.open(str(out/(key+'.wav')),'rb') as wav:(out/(key+'.pcm')).write_bytes(wav.readframes(wav.getnframes()))
live=resources/'live'
(live/'worker.cjs').rename(live/'implementation.cjs')
with tempfile.TemporaryDirectory(prefix='pd-test-',dir='/tmp') as temp:
 # Redirect only the demo runtime child to the private replay socket. No
 # change to the parent's Octo lease tooling or the Mac's real PointDesk.
 root=Path(temp)/'.pointdesk';root.mkdir(mode=0o700)
 (live/'worker.cjs').write_text("""
 const cp=require('node:child_process'),spawn=cp.spawn;
 cp.spawn=(bin,args,opts)=>{
   if(bin!=='/usr/bin/python3'||!args.includes('live-task'))throw Error('Only the scoped live worker is permitted');
   return spawn(bin,args,{...opts,env:{...process.env,HOME:%s}})
 };
 // Verify the actual outgoing images from this generated scene. Only this
 // disposable worker, never PointDesk itself, writes these samples.
 const fetchModel=global.fetch,fs=require('node:fs'),base=require('node:path');
 const fixture=%s;
 global.fetch=(url,options)=>{
   if(typeof options?.body==='string' && options.body.startsWith('{')){
     const payload=JSON.parse(options.body);
     const messages=payload.messages || payload.input || [];
     const parts=messages.flatMap(m=>Array.isArray(m.content)?m.content:[]);
     const pictures=parts.map(part=>part.image_url?.url || part.image_url).filter(x=>typeof x==='string' && x.startsWith('data:image/jpeg;base64,'));
     if(pictures.length && fs.existsSync(base.join(__dirname,'recall-started'))){
       fs.writeFileSync(base.join(__dirname,'unexpected-tool'),'image');
       throw Error('Unexpected image on follow-up.');
     }
     if(pictures.length && !fs.existsSync(base.join(fixture,'sent-0.jpg')))
       pictures.forEach((src,i)=>fs.writeFileSync(base.join(fixture,'sent-'+i+'.jpg'),
          Buffer.from(src.split(',')[1],'base64'),{mode:0o600,flag:'wx'}));
   }
   return fetchModel(url,options);
 };
 const impl=require('./implementation.cjs'),rpc=impl.Desktop.prototype.request;
 const {Problem}=require('./store.cjs');
 impl.Desktop.prototype.request=function(r,...rest){
   if(require('node:fs').existsSync(require('node:path').join(__dirname,'recall-started'))){
     require('node:fs').writeFileSync(require('node:path').join(__dirname,'unexpected-tool'),r.op);
     throw new Problem('Recall must be based on the conversation alone.');
   }
   const receiptView=r.op==='target_view' && !r.args.target &&
      ['dispatch studio',%s].includes(r.args.app?.toLowerCase());
   if(!receiptView&&!['motion','controls','inspect'].includes(r.op))throw new Problem('Outside the isolated test: '+r.op);
   return rpc.call(this,r,...rest);
 };
 impl.main(%s);
 """%(json.dumps(temp),json.dumps(str(out)),json.dumps('org.pointdesk.installer-sample.'+target.name),json.dumps(str(out/'assistant'))))
 capture=(repo/'native/menu/ReplayCapture.swift').read_text()
 capture=capture.replace('private let access = Access.shared','private let access = Access(root:URL(fileURLWithPath:'+json.dumps(str(root))+'))')
 # Keep the personal foreground app identity out of model requests in the fixture.
 # Supply generated pixels in this isolated test executable only. Keep the
 # production encoder, buffer, socket, review and stop code.
 original=capture
 capture=capture[:capture.index('    private func selectedDisplay(')]+capture[capture.index('    private func connect(_ token: UUID)'):]
 capture=capture[:capture.index('        let filter = try await selectedDisplay(token)')] + '''
        precondition(!microphone)
        let config=SCStreamConfiguration()
        config.width=480
        config.height=270
        let screen=NSView(frame:NSRect(x:0,y:0,width:480,height:270))
 '''+'\n'+capture[capture.index('        if store == nil'):]
 capture=capture[:capture.index('        let stream = SCStream(')] + '''
        output.begin()
 '''+'\n'+capture[capture.index('        phase = .recording'):]
 if window:
  # Drive the real Record path, including pointer display selection and resume.
  # Enumerate only this process. A display filter can be inspected but is never
  # connected to a stream. The only stream source is the owned test window.
  original=original.replace('SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)',
    'SCShareableContent.currentProcess').replace('            let content: SCShareableContent',
    '            guard #available(macOS 14.4, *) else { throw ReplayFailure("Requires 14.4") }\n            let content: SCShareableContent')
  original=original[:original.index('        if let sharedDisplay { return sharedDisplay }')]+'''
        fatalError("Record tried to open the manual display picker.")
    }
 '''+'\n'+original[original.index('    private func connect(_ token: UUID)'):]
  capture=original[:original.index('        let filter = try await selectedDisplay(token)')]+'''
        guard #available(macOS 14.4, *), !microphone, let tile=Self.testWindow, !tile.isKeyWindow else {throw ReplayFailure("Fixture unavailable")}
        let selection = try await selectedDisplay(token)
        precondition(selection.style == .display && !manualDisplay && choice == nil)
        if #available(macOS 15.2, *) {
            precondition(selection.includedDisplays.count == 1 && selection.includedDisplays.first?.displayID == displayID)
        }
        print("Record selected one full display without a picker. Capturing only the test tile.")
        let sources=try await SCShareableContent.currentProcess
        let matches=sources.windows.filter { $0.windowID==CGWindowID(tile.windowNumber) && $0.owningApplication?.processID==ProcessInfo.processInfo.processIdentifier }
        guard matches.count==1 else { throw ReplayFailure("No unique test tile") }
        let filter=SCContentFilter(desktopIndependentWindow:matches[0])
        let screen=tile
        let config=SCStreamConfiguration()
        config.width=480
        config.height=270
        config.pixelFormat=kCVPixelFormatType_32BGRA
        config.queueDepth=4
        config.showsCursor=false
        config.capturesAudio=false
        config.minimumFrameInterval=CMTime(value:1,timescale:15)
        try check(token)
 '''+'\n'+original[original.index('        if store == nil'):]
  capture=capture.replace('final class ReplaySession {','final class ReplaySession {\n    static var testWindow:NSPanel?')
 capture=capture.replace('    func penUp(','''    func feed(_ image:CVPixelBuffer) {capture?.test(image)}
    func exportDemo() throws {
      guard let store else { fatalError() }
      let query=Data(#"{"mode":"clip","seconds":30}"#.utf8)
      let data=try store.response(query)
      let result=try JSONSerialization.jsonObject(with:data) as! [String:Any]
      try FileManager.default.copyItem(at:store.folder.appendingPathComponent(result["clip"] as! String),
        to:Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent("replay.mp4"))
    }
    func penUp(''').replace('    private func encode(','''    func test(_ image:CVPixelBuffer){
      queue.sync{guard active else{return};latest=image;encode(image,at:ReplayMedia.now-origin)}
    }
    private func encode(''')
 if window:
  capture=capture.replace('func feed(_ image:CVPixelBuffer) {capture?.test(image)}','')
  assert 'SCShareableContent.excludingDesktopWindows' not in capture and 'chooser.choose()' not in capture
  assert 'SCShareableContent.currentProcess' in capture and capture.count('SCStream(filter: filter,')==1
  assert capture.count('let filter=SCContentFilter(desktopIndependentWindow:matches[0])')==1
 else: assert 'SCStream(filter:' not in capture
 assert 'CGRequestScreenCaptureAccess' not in capture
 (out/'LabCapture.swift').write_text(capture)
 shell=(repo/'tests/mac_voice_start.swift').read_text().split('        check(!profile()')[0]
 shell=shell.replace('import WebKit','import WebKit\nimport CoreImage')
 swift=shell+(src/'combined.swiftpart').read_text()
 if window:
  full=name.startswith('windowFlow')
  if not full:swift=swift.replace('        let initial=receipt()["count"] as? Int ?? 0','')
  swift=swift.replace('        var sheet:', '''        let tile=NSPanel(contentRect:NSRect(x:0,y:70,width:480,height:270),styleMask:[.borderless,.nonactivatingPanel],backing:.buffered,defer:false)
        tile.isReleasedWhenClosed=false;tile.ignoresMouseEvents=true;tile.hidesOnDeactivate=false
        tile.title="PointDesk test tile";tile.isRestorable=false
        let picture=NSImageView(frame:NSRect(x:0,y:0,width:480,height:270))
        tile.contentView=picture;tile.level=NSWindow.Level(rawValue:Int(CGWindowLevelForKey(.desktopWindow))-1);tile.orderBack(nil)
        ReplaySession.testWindow=tile
        defer{tile.orderOut(nil)}
        var sheet:''').replace('replay.feed(pixels!)','check(ReplaySession.testWindow?.isKeyWindow==false && ReplaySession.testWindow?.isMainWindow==false,"isolated tile")')
  swift=swift.replace('            replay.tick()', '            picture.image=sample;picture.displayIfNeeded();replay.tick()')
  swift=swift.replace('The video source below is synthetic. PointDesk records it locally.', 'ScreenCaptureKit records only the test window. The image below is its source.')
  # Window-only checks stop before the receiver. windowFlow continues on the isolated receiver.
  if not full:swift=swift[:swift.index('        sample=nil;caption=')] + '''
        try await pause(900)
        buttons[2].performClick(nil)
        check(replay.phase == .review && !live.active,"end preserves clip")
        buttons[0].performClick(nil)
        check(replay.phase == .off,"discard")
        timer.invalidate();log("PASS")
    }
}
'''
 (out/'Demo.swift').write_text(swift)
 (out/'LabLive.swift').write_text((repo/'native/menu/Live.swift').read_text().replace(
    'var frontApp: String {NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? ""}', 'var frontApp: String {"org.pointdesk.fixture"}'))
 files='LiveCard Pill Access Speech Transcription Setup ReplayBridge ReplayMedia ReplayTimeline ReplayTrace Marker DisplayChoice'.split()
 run('xcrun','swiftc','-parse-as-library','-swift-version','5','-target',platform.machine()+'-apple-macosx14.0',*(repo/'native/menu'/(x+'.swift') for x in files),out/'Demo.swift',out/'LabCapture.swift',out/'LabLive.swift','-o',mac/'Check')
 run(mac/'Check',model,target)
 saved=json.loads((out/'assistant/preferences.json').read_text())
 assert saved['control'] and saved['visual']
