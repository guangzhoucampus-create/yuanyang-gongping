#!/bin/zsh
cd "$(dirname "$0")" || exit 1
mkdir -p '双栖.app/Contents/MacOS' '双栖.app/Contents/Resources'
swiftc -module-cache-path "${TMPDIR:-/tmp}/switchdesk-swift" native/MacLauncher.swift -o '双栖.app/Contents/MacOS/SwitchDesk' -framework Cocoa -framework WebKit || exit 1
cat > '双栖.app/Contents/Info.plist' <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>SwitchDesk</string>
<key>CFBundleIconFile</key><string>Brand</string>
<key>CFBundleIdentifier</key><string>local.switchdesk.preview</string>
<key>CFBundleName</key><string>鸳鸯共屏</string>
<key>CFBundleDisplayName</key><string>鸳鸯共屏</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.5.4</string>
<key>LSMinimumSystemVersion</key><string>13.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSLocalNetworkUsageDescription</key><string>连接你配对的另一台电脑，传输文件并共享键鼠。</string>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST
mkdir -p '双栖.app/Contents/Resources/backend'
rsync -a --delete --exclude '__pycache__' switchdesk '双栖.app/Contents/Resources/backend/'
rsync -a bin '双栖.app/Contents/Resources/backend/'
cp native/Brand.icns '双栖.app/Contents/Resources/Brand.icns'
mkdir -p '双栖.app/Contents/Resources/licenses'
rsync -a --delete legal/licenses/ '双栖.app/Contents/Resources/licenses/'
cp LICENSE legal/THIRD-PARTY-NOTICES.txt legal/LEGACY-MIT-0.5.3.txt '双栖.app/Contents/Resources/licenses/'
codesign --force --sign - '双栖.app'
