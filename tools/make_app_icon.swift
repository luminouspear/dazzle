// tools/make_app_icon.swift
// dazzle icon builder: dazzle_icon.png -> padded, squircle-masked,
// full-canvas PNG suitable for `iconutil -c icns`.
//
// WHY: dazzle_icon.png is edge-to-edge artwork. Dock tiles are drawn
// full-bleed, but Finder grid views (Applications etc.) composite a
// full-bleed icon on a generic grey tile — the "grey box" seen next
// to apps like Decked Builder. The fix is the standard Big Sur+
// convention: artwork inset to ~824/1024 of the canvas and clipped to
// Apple's superellipse mask on TRANSPARENT margins. The Dock renders
// the same icns (already visually square artwork); Finder shows it
// edge-to-edge with no system tile.
//
// Output size is always a power-of-two-friendly 1024x1024 RGBA PNG.
// Runs under tools/ with `swift tools/make_app_icon.swift`. Needs
// only Foundation + CoreGraphics + ImageIO (no AppKit), so it compiles
// clean in a headless CI or haskell-less context.

import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers

let RGBA8_BYTES_PER_PIXEL = 4
let CANVAS: Int = 1024

func die(_ msg: String) -> Never {
    FileHandle.standardError.write(("make_app_icon: " + msg + "\n").data(using: .utf8)!)
    exit(2)
}

// ---- args: <in.png> <out.png> ---------------------------------------
let args = CommandLine.arguments
guard args.count == 3 else {
    die("usage: make_app_icon <input.png> <output.png>")
}
let inPath = args[1]
let outPath = args[2]

// ---- read source ----------------------------------------------------
guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: inPath) as CFURL, nil) else {
    die("cannot open \(inPath)")
}
guard let img = CGImageSourceCreateImageAtIndex(src, 0, [
    kCGImageSourceShouldCache: false
] as CFDictionary) else {
    die("cannot decode \(inPath)")
}

// ---- squircle path (Apple's approximate superellipse) --------------
func squirclePath(rect: CGRect) -> CGPath {
    // Apple's icon-grid corner radius is ~22.37% of the icon size,
    // continuous-curvature squircle approximated with a cubic curve
    // per corner (the classic Figma-style approximation).
    let r = rect.width * 0.2237
    let p = CGMutablePath()
    p.move(to: CGPoint(x: rect.minX + r, y: rect.minY))
    // bottom edge
    p.addLine(to: CGPoint(x: rect.maxX - r, y: rect.minY))
    p.addQuadCurve(to: CGPoint(x: rect.maxX, y: rect.minY + r),
                   control: CGPoint(x: rect.maxX, y: rect.minY))
    // right edge
    p.addLine(to: CGPoint(x: rect.maxX, y: rect.maxY - r))
    p.addQuadCurve(to: CGPoint(x: rect.maxX - r, y: rect.maxY),
                   control: CGPoint(x: rect.maxX, y: rect.maxY))
    // top edge
    p.addLine(to: CGPoint(x: rect.minX + r, y: rect.maxY))
    p.addQuadCurve(to: CGPoint(x: rect.minX, y: rect.maxY - r),
                   control: CGPoint(x: rect.minX, y: rect.maxY))
    // left edge
    p.addLine(to: CGPoint(x: rect.minX, y: rect.minY + r))
    p.addQuadCurve(to: CGPoint(x: rect.minX + r, y: rect.minY),
                   control: CGPoint(x: rect.minX, y: rect.minY))
    p.closeSubpath()
    return p
}

// ---- render: scale artwork into the 824-box, clip to squircle ------
func renderMaskedIcon(src: CGImage, canvas: Int, artworkBox: CGFloat) -> CGImage? {
    let cs = CGColorSpace(name: CGColorSpace.sRGB)!
    let ctx = CGContext(data: nil,
                        width: canvas, height: canvas,
                        bitsPerComponent: 8,
                        bytesPerRow: canvas * RGBA8_BYTES_PER_PIXEL,
                        space: cs,
                        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    // transparent margins: no fill at all
    ctx.clear(CGRect(x: 0, y: 0, width: canvas, height: canvas))

    let inset = (CGFloat(canvas) - artworkBox) / 2.0
    let box = CGRect(x: inset, y: inset,
                     width: artworkBox, height: artworkBox)
    ctx.saveGState()
    ctx.addPath(squirclePath(rect: box))
    ctx.clip()
    // CG origin is bottom-left; image content orientation doesn't
    // matter for a square icon, plain draw fills the clip rect.
    ctx.draw(src, in: box)
    ctx.restoreGState()
    return ctx.makeImage()
}

// ---- write PNG ------------------------------------------------------
func writePNG(_ img: CGImage, to path: String) -> Bool {
    let url = URL(fileURLWithPath: path) as CFURL
    guard let dest = CGImageDestinationCreateWithURL(
        url, UTType.png.identifier as CFString, 1, nil) else {
        return false
    }
    CGImageDestinationAddImage(dest, img, nil)
    return CGImageDestinationFinalize(dest)
}

let artworkBox = CGFloat(CANVAS) * 0.824      // Apple icon-grid inset
guard let out = renderMaskedIcon(src: img,
                                 canvas: CANVAS,
                                 artworkBox: artworkBox) else {
    die("render failed")
}
guard writePNG(out, to: outPath) else {
    die("cannot write \(outPath)")
}
print("make_app_icon: \(outPath) written (\(CANVAS)x\(CANVAS), "
    + "artwork \(Int(artworkBox))px, squircle-masked, transparent margins)")
