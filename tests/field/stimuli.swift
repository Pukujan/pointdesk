// Anonymous test displays with a colored tile and a hand-drawn outline.
import AppKit
@main enum Stimuli {
 @MainActor static func main()throws{
   _=NSApplication.shared;NSApp.setActivationPolicy(.prohibited)
   let dir=URL(fileURLWithPath:CommandLine.arguments[1])
   for (name,color) in [("red",NSColor.red),("green",NSColor.green)] {
    for kind in ["screen","mark","motion"] {
     let pixels=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:384,pixelsHigh:256,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
     NSGraphicsContext.saveGraphicsState();NSGraphicsContext.current=NSGraphicsContext(bitmapImageRep:pixels)!
     color.setFill();NSRect(x:0,y:0,width:384,height:256).fill()
     if kind != "screen" {
       NSColor.white.setFill();NSRect(x:0,y:0,width:384,height:256).fill()
       let cx:CGFloat=kind=="mark" ? 192 : name=="red" ? 128:256
       color.setFill();NSBezierPath(roundedRect:NSRect(x:cx-80,y:48,width:160,height:160),xRadius:6,yRadius:6).fill()
       if kind=="mark" {
         let circle=NSBezierPath(ovalIn:NSRect(x:75,y:11,width:234,height:234));circle.lineWidth=6;NSColor.cyan.setStroke();circle.stroke()
       }
     }
     NSGraphicsContext.restoreGraphicsState()
     try pixels.representation(using:.jpeg,properties:[.compressionFactor:0.95])!.write(to:dir.appendingPathComponent(kind+"-"+name+".jpg"))
    }
   }
 }
}
