#!/usr/bin/env zsh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DIST_DIR="$ROOT_DIR/dist"
APP_NAME="Autobots"
APP_BUNDLE="$DIST_DIR/${APP_NAME}.app"
DMG_PATH="$DIST_DIR/${APP_NAME}.dmg"

mkdir -p "$DIST_DIR"
BUILD_TMP="$(mktemp -d /tmp/autobots_build.XXXXXX)"
trap 'rm -rf "$BUILD_TMP"' EXIT

echo "1. Ensuring frontend static bundle is built..."
if [ ! -d "$ROOT_DIR/frontend/dist" ]; then
  (cd "$ROOT_DIR/frontend" && npm install && npm run build)
fi

echo "2. Generating Autobots AppIcon.icns..."
ICONSET_DIR="$BUILD_TMP/AppIcon.iconset"
mkdir -p "$ICONSET_DIR"

cat > "$BUILD_TMP/make_icon.swift" <<'SWIFT'
import AppKit
import Foundation

let outPath = CommandLine.arguments[1]
let size = 1024
let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil,
    pixelsWide: size,
    pixelsHigh: size,
    bitsPerSample: 8,
    samplesPerPixel: 4,
    hasAlpha: true,
    isPlanar: false,
    colorSpaceName: .deviceRGB,
    bytesPerRow: 0,
    bitsPerPixel: 0
)!
NSGraphicsContext.saveGraphicsState()
let ctx = NSGraphicsContext(bitmapImageRep: rep)!
NSGraphicsContext.current = ctx
let cg = ctx.cgContext

let rect = CGRect(x: 40, y: 40, width: size - 80, height: size - 80)
let bgPath = CGPath(roundedRect: rect, cornerWidth: 220, cornerHeight: 220, transform: nil)
cg.saveGState()
cg.addPath(bgPath)
cg.clip()

let colors = [
    CGColor(red: 0.09, green: 0.11, blue: 0.28, alpha: 1.0),
    CGColor(red: 0.25, green: 0.28, blue: 0.78, alpha: 1.0),
    CGColor(red: 0.04, green: 0.65, blue: 0.85, alpha: 1.0),
] as CFArray
let grad = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: colors, locations: [0.0, 0.55, 1.0])!
cg.drawLinearGradient(grad, start: CGPoint(x: 0, y: 0), end: CGPoint(x: size, y: size), options: [])
cg.restoreGState()

// Geometric Autobot-inspired shield + neural nodes
NSColor.white.withAlphaComponent(0.95).setStroke()
let shield = NSBezierPath()
shield.lineWidth = 34
shield.lineJoinStyle = .round
shield.move(to: NSPoint(x: 512, y: 800))
shield.line(to: NSPoint(x: 760, y: 690))
shield.line(to: NSPoint(x: 700, y: 340))
shield.line(to: NSPoint(x: 512, y: 215))
shield.line(to: NSPoint(x: 324, y: 340))
shield.line(to: NSPoint(x: 264, y: 690))
shield.close()
shield.stroke()

// Inner A / core node triangle
NSColor(red: 0.45, green: 0.92, blue: 1.0, alpha: 1.0).setStroke()
let core = NSBezierPath()
core.lineWidth = 28
core.lineJoinStyle = .round
core.move(to: NSPoint(x: 512, y: 680))
core.line(to: NSPoint(x: 640, y: 390))
core.line(to: NSPoint(x: 384, y: 390))
core.close()
core.stroke()

NSColor.white.setFill()
for pt in [NSPoint(x: 512, y: 680), NSPoint(x: 640, y: 390), NSPoint(x: 384, y: 390), NSPoint(x: 512, y: 495)] {
    NSBezierPath(ovalIn: CGRect(x: pt.x - 32, y: pt.y - 32, width: 64, height: 64)).fill()
}

NSGraphicsContext.restoreGraphicsState()
let data = rep.representation(using: .png, properties: [:])!
try data.write(to: URL(fileURLWithPath: outPath))
SWIFT

swift "$BUILD_TMP/make_icon.swift" "$BUILD_TMP/icon_1024.png"
for sz in 16 32 128 256 512; do
  sips -z "$sz" "$sz" "$BUILD_TMP/icon_1024.png" --out "$ICONSET_DIR/icon_${sz}x${sz}.png" >/dev/null
  dbl=$((sz * 2))
  sips -z "$dbl" "$dbl" "$BUILD_TMP/icon_1024.png" --out "$ICONSET_DIR/icon_${sz}x${sz}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET_DIR" -o "$BUILD_TMP/AppIcon.icns"

echo "3. Compiling AutobotsApp.swift..."
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"

swiftc -O \
  -parse-as-library \
  -framework SwiftUI \
  -framework AppKit \
  -framework WebKit \
  -framework ApplicationServices \
  -framework CoreGraphics \
  "$SCRIPT_DIR/AutobotsApp.swift" \
  -o "$APP_BUNDLE/Contents/MacOS/$APP_NAME"

echo "4. Bundling Autobots backend, static UI, docs, and Info.plist..."
cp "$BUILD_TMP/AppIcon.icns" "$APP_BUNDLE/Contents/Resources/AppIcon.icns"
cp "$ROOT_DIR/pyproject.toml" "$APP_BUNDLE/Contents/Resources/pyproject.toml"
cp "$ROOT_DIR/README.md" "$APP_BUNDLE/Contents/Resources/README.md"
cp -R "$ROOT_DIR/backend" "$APP_BUNDLE/Contents/Resources/backend"
cp -R "$ROOT_DIR/docs" "$APP_BUNDLE/Contents/Resources/docs"
mkdir -p "$APP_BUNDLE/Contents/Resources/frontend"
cp -R "$ROOT_DIR/frontend/dist" "$APP_BUNDLE/Contents/Resources/frontend/dist"
find "$APP_BUNDLE/Contents/Resources" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

cat > "$APP_BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleExecutable</key>
  <string>Autobots</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>com.drtim83.autobots</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Autobots</string>
  <key>CFBundleDisplayName</key>
  <string>Autobots</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0.0</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>NSHumanReadableCopyright</key>
  <string>© 2026 Dr. Timothy Tok (@drtim83). All rights reserved.</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
  <key>NSAppleEventsUsageDescription</key>
  <string>Autobots sends Apple Events to control apps and paste prompts on your Mac.</string>
</dict>
</plist>
PLIST

SIGN_IDENTITY="${AUTOBOTS_SIGN_IDENTITY:-Autobots Local Code Signing}"
KC_PATH="${AUTOBOTS_CODESIGN_KEYCHAIN:-$HOME/.autobots/codesign.keychain-db}"
KC_PASS_FILE="${AUTOBOTS_CODESIGN_PASS_FILE:-$HOME/.autobots/codesign.pass}"
SIGN_HASH=""
if [ -f "$KC_PATH" ] && [ -f "$KC_PASS_FILE" ]; then
  security unlock-keychain -p "$(cat "$KC_PASS_FILE")" "$KC_PATH"
  SIGN_HASH="$(security find-identity -p codesigning "$KC_PATH" 2>/dev/null | grep -F "\"$SIGN_IDENTITY\"" | head -n 1 | awk '{print $2}' || true)"
fi
if [ -n "$SIGN_HASH" ]; then
  echo "5. Code-signing Autobots.app with local identity '$SIGN_IDENTITY' ($SIGN_HASH)..."
  codesign --force --deep --keychain "$KC_PATH" --sign "$SIGN_HASH" "$APP_BUNDLE"
else
  echo "5. Ad-hoc code-signing Autobots.app (local signing keychain not found)..."
  codesign --force --deep --sign - "$APP_BUNDLE"
fi
codesign --verify --deep --strict --verbose=2 "$APP_BUNDLE"
codesign -d -r - "$APP_BUNDLE" 2>&1 || true

echo "6. Packaging Autobots.dmg..."
STAGE_DIR="$BUILD_TMP/dmg_stage"
mkdir -p "$STAGE_DIR"
cp -R "$APP_BUNDLE" "$STAGE_DIR/"
cp "$ROOT_DIR/docs/USER_GUIDE.md" "$STAGE_DIR/Autobots User Guide.md"
ln -s /Applications "$STAGE_DIR/Applications"

rm -f "$DMG_PATH"
hdiutil create \
  -volname "Autobots" \
  -srcfolder "$STAGE_DIR" \
  -ov \
  -format UDZO \
  "$DMG_PATH" >/dev/null

echo "✅ Built successfully:"
echo "   App : $APP_BUNDLE"
echo "   DMG : $DMG_PATH"
ls -lh "$DMG_PATH"
hdiutil verify "$DMG_PATH"
