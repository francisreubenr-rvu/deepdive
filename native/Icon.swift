import AppKit
let n=1024
let im=NSImage(size:NSSize(width:n,height:n));im.lockFocus()
let box=NSBezierPath(roundedRect:NSRect(x:74,y:74,width:876,height:876),xRadius:190,yRadius:190)
NSColor(srgbRed:0.07,green:0.18,blue:0.16,alpha:1).setFill();box.fill()
for i in 0..<3 {
 let y=CGFloat(375+i*122);let width=CGFloat(430-i*83)
 let line=NSBezierPath(roundedRect:NSRect(x:512-width/2,y:y,width:width,height:76),xRadius:38,yRadius:38)
 NSColor(srgbRed:0.81,green:0.96,blue:0.52,alpha:1-CGFloat(i)*0.12).setFill();line.fill()
}
let dot=NSBezierPath(ovalIn:NSRect(x:474,y:252,width:76,height:76));NSColor(srgbRed:0.81,green:0.96,blue:0.52,alpha:1).setFill();dot.fill()
im.unlockFocus();let rep=NSBitmapImageRep(data:im.tiffRepresentation!)!;try rep.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:CommandLine.arguments[1]))
