import Cocoa
import WebKit

final class Launcher: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, NSWindowDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var process: Process?
    var buffer = ""
    var ready = false
    var allowedPort: Int?
    var closing = false
    var startupErrors = ""

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        let menu = NSMenu()
        let item = NSMenuItem(); menu.addItem(item)
        let submenu = NSMenu(); submenu.addItem(withTitle: "退出鸳鸯共屏", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        item.submenu = submenu; NSApp.mainMenu = menu
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1240, height: 850), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "鸳鸯共屏 · SwitchDesk"; window.minSize = NSSize(width: 780, height: 620)
        window.center(); window.delegate = self
        web = WKWebView(frame: window.contentView!.bounds)
        web.autoresizingMask = [.width, .height]; web.uiDelegate = self; web.navigationDelegate = self
        window.contentView!.addSubview(web); window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        let siblingRoot = Bundle.main.bundleURL.deletingLastPathComponent()
        let embeddedRoot = Bundle.main.resourceURL!.appendingPathComponent("backend")
        let root = FileManager.default.fileExists(atPath: embeddedRoot.appendingPathComponent("switchdesk/__main__.py").path) ? embeddedRoot : siblingRoot
        let candidates = [siblingRoot.appendingPathComponent(".venv/bin/python").path,
            FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3").path,
            "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        let python = candidates.first { path in
            guard FileManager.default.isExecutableFile(atPath: path) else { return false }
            let test = Process(); test.executableURL = URL(fileURLWithPath: path)
            test.arguments = ["-c", "import cryptography; import sys; assert sys.version_info >= (3,11)"]
            test.standardOutput = FileHandle.nullDevice; test.standardError = FileHandle.nullDevice
            do { try test.run(); test.waitUntilExit(); return test.terminationStatus == 0 } catch { return false }
        }
        guard let python = python else { showError("需要 Python 3.11+ 与 cryptography。请按 README 的首次安装说明配置依赖，然后重新启动。"); return }
        let task = Process(); task.executableURL = URL(fileURLWithPath: python); task.currentDirectoryURL = root
        task.arguments = ["-B", "-m", "switchdesk", "--ui-port", "0", "--no-browser"]
        if let home = ProcessInfo.processInfo.environment["SWITCHDESK_HOME"] { task.arguments! += ["--home", home] }
        let pipe = Pipe(); task.standardOutput = pipe
        let errorPipe = Pipe(); task.standardError = errorPipe
        // Drain stderr continuously to avoid subprocess deadlocks.
        errorPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if !data.isEmpty {
                FileHandle.standardError.write(data)
                if let text = String(data: data, encoding: .utf8) {
                    DispatchQueue.main.async { self?.startupErrors += text }
                }
            }
        }
        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let chunk = String(data: data, encoding: .utf8) else { return }
            DispatchQueue.main.async { self?.consume(chunk) }
        }
        task.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self, !self.closing else { return }
                let detail = self.startupErrors.trimmingCharacters(in: .whitespacesAndNewlines)
                self.showError(detail.isEmpty ? "后台服务已停止。请重新启动；如果仍失败，请反馈此提示。" : String(detail.suffix(3000)))
            }
        }
        process = task
        do { try task.run() } catch { showError(error.localizedDescription) }
    }
    func consume(_ chunk: String) {
        guard !ready else { return }
        buffer += chunk
        if let range = buffer.range(of: #"http://127\.0\.0\.1:\d+/#[-_A-Za-z0-9]+"#, options: .regularExpression), let url = URL(string: String(buffer[range])) {
            ready = true; allowedPort = url.port; web.load(URLRequest(url: url))
        }
    }
    func showError(_ message: String) {
        let alert = NSAlert(); alert.messageText = "鸳鸯共屏暂时无法启动"; alert.informativeText = message
        alert.addButton(withTitle: "知道了"); alert.beginSheetModal(for: window)
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = navigationAction.request.url, url.absoluteString == "mailto:gzcampus@outlook.com" {
            NSWorkspace.shared.open(url); decisionHandler(.cancel); return
        }
        guard let url = navigationAction.request.url, url.scheme == "http", url.host == "127.0.0.1", url.port == allowedPort else { decisionHandler(.cancel); return }
        decisionHandler(.allow)
    }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel(); panel.allowsMultipleSelection = parameters.allowsMultipleSelection; panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { response in completionHandler(response == .OK ? panel.urls : nil) }
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert(); alert.messageText = message; alert.addButton(withTitle: "确认"); alert.addButton(withTitle: "取消")
        alert.beginSheetModal(for: window) { response in completionHandler(response == .alertFirstButtonReturn) }
    }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        closing = true
        if let task = process, task.isRunning { task.terminate() }
        return .terminateNow
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
let app = NSApplication.shared
let delegate = Launcher(); app.delegate = delegate; app.run()
