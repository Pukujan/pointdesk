import Foundation
@main enum Decode {
 static func main() async throws {
    let dir=URL(fileURLWithPath:CommandLine.arguments[1])
    guard await LocalSpeech.installed() else {exit(3)}
    for path in (try FileManager.default.contentsOfDirectory(at:dir,includingPropertiesForKeys:nil)).filter({$0.pathExtension=="pcm"}) {
      let wav=try Data(contentsOf:path)
      var gate=SpeechGate(),heard=[String]()
      for item in gate.feed(wav.withUnsafeBytes{Array($0.bindMemory(to:Int16.self))}+[Int16](repeating:0,count:15000)) {
        if case .turn(let data)=item {heard.append(try await LocalSpeech.transcribe(data))}
      }
      try heard.joined(separator:" ").write(to:path.deletingPathExtension().appendingPathExtension("txt"),atomically:true,encoding:.utf8)
    }
 }
}
