import AppKit
import Foundation
import SwiftUI
import WebKit

final class BackendManager: ObservableObject {
    @Published var isReady = false
    @Published var statusMessage = "Starting Autobots backend..."
    private var process: Process?
    let port = 8787

    var serverURL: URL {
        URL(string: "http://127.0.0.1:\(port)")!
    }

    private func augmentedEnvironment(rootPath: String) -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        let caKeys = [
            "SSL_CERT_FILE",
            "REQUESTS_CA_BUNDLE",
            "CURL_CA_BUNDLE",
            "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH",
            "AWS_CA_BUNDLE",
            "PIP_CERT",
        ]
        for key in caKeys {
            if let path = env[key],
               path.hasPrefix("/tmp/") || path.hasPrefix("/var/folders/") || !FileManager.default.fileExists(atPath: path) {
                env.removeValue(forKey: key)
            }
        }
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let extraPaths = [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "\(home)/.local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
        ]
        let existing = env["PATH"] ?? ""
        env["PATH"] = (extraPaths + [existing]).joined(separator: ":")
        env["AUTOBOTS_ROOT"] = rootPath
        let backendPath = "\(rootPath)/backend"
        if let existingPy = env["PYTHONPATH"], !existingPy.isEmpty {
            env["PYTHONPATH"] = "\(backendPath):\(existingPy)"
        } else {
            env["PYTHONPATH"] = backendPath
        }
        return env
    }

    private func resolveRootPath() -> String {
        if let resPath = Bundle.main.resourcePath {
            let bundledPyproject = (resPath as NSString).appendingPathComponent("pyproject.toml")
            if FileManager.default.fileExists(atPath: bundledPyproject) {
                return resPath
            }
        }
        return "/Users/drtimothytok/.gemini/antigravity/scratch/Autobots"
    }

    private func findUvPath() -> String? {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let candidates = [
            "/opt/homebrew/bin/uv",
            "/usr/local/bin/uv",
            "\(home)/.local/bin/uv",
        ]
        return candidates.first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    private func checkHealthOnce() -> Bool {
        let healthURL = URL(string: "http://127.0.0.1:\(port)/api/health")!
        var req = URLRequest(url: healthURL)
        req.timeoutInterval = 1.5
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            if let http = resp as? HTTPURLResponse,
               http.statusCode == 200,
               let data = data,
               let str = String(data: data, encoding: .utf8),
               str.contains("\"ok\"") {
                ok = true
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 2.0)
        return ok
    }

    private func pythonHasDeps(_ pythonPath: String, env: [String: String]) -> Bool {
        guard FileManager.default.isExecutableFile(atPath: pythonPath) else { return false }
        let check = Process()
        check.executableURL = URL(fileURLWithPath: pythonPath)
        check.arguments = ["-c", "import fastapi, uvicorn, telegram, google.genai, autobots"]
        check.environment = env
        do {
            try check.run()
            check.waitUntilExit()
            return check.terminationStatus == 0
        } catch {
            return false
        }
    }

    func start() {
        stop()
        let rootPath = resolveRootPath()
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let autobotsHome = "\(home)/.autobots"
        try? FileManager.default.createDirectory(atPath: autobotsHome, withIntermediateDirectories: true)

        let devVenvPython = "\(rootPath)/.venv/bin/python"
        let managedVenvDir = "\(autobotsHome)/.venv"
        let managedPython = "\(managedVenvDir)/bin/python"

        DispatchQueue.global(qos: .userInitiated).async {
            if self.checkHealthOnce() {
                DispatchQueue.main.async {
                    self.isReady = true
                    self.statusMessage = "Autobots Online"
                }
                return
            }

            let env = self.augmentedEnvironment(rootPath: rootPath)
            var pythonExec: String? = nil

            if self.pythonHasDeps(devVenvPython, env: env) {
                pythonExec = devVenvPython
            } else if self.pythonHasDeps(managedPython, env: env) {
                pythonExec = managedPython
            } else if let uvPath = self.findUvPath() {
                DispatchQueue.main.async {
                    self.statusMessage = "Installing Autobots Python runtime (first launch, ~30s)..."
                }
                let setupLog = "\(autobotsHome)/autobots_setup.log"
                let setup = Process()
                setup.executableURL = URL(fileURLWithPath: "/bin/zsh")
                setup.arguments = [
                    "-lc",
                    "\"\(uvPath)\" venv --python 3.11 \"\(managedVenvDir)\" && \"\(uvPath)\" pip install --python \"\(managedPython)\" -r \"\(rootPath)/pyproject.toml\"",
                ]
                setup.environment = env
                FileManager.default.createFile(atPath: setupLog, contents: nil)
                if let fh = try? FileHandle(forWritingTo: URL(fileURLWithPath: setupLog)) {
                    setup.standardOutput = fh
                    setup.standardError = fh
                }
                try? setup.run()
                setup.waitUntilExit()
                if self.pythonHasDeps(managedPython, env: env) {
                    pythonExec = managedPython
                } else {
                    let errTail = (try? String(contentsOfFile: setupLog, encoding: .utf8))?.suffix(400) ?? ""
                    DispatchQueue.main.async {
                        self.statusMessage = "Python runtime setup failed. Check ~/.autobots/autobots_setup.log\n\(errTail)"
                    }
                    return
                }
            }

            guard let py = pythonExec else {
                DispatchQueue.main.async {
                    self.statusMessage = "Missing uv or Python 3.11 environment. Run 'brew install uv' then click Retry."
                }
                return
            }

            DispatchQueue.main.async {
                self.statusMessage = "Launching Autobots server..."
            }

            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: py)
            proc.arguments = [
                "-m", "uvicorn",
                "autobots.server:create_app",
                "--factory",
                "--host", "127.0.0.1",
                "--port", "\(self.port)",
            ]
            proc.currentDirectoryURL = URL(fileURLWithPath: autobotsHome)
            proc.environment = env

            let logPath = "\(autobotsHome)/autobots_desktop.log"
            FileManager.default.createFile(atPath: logPath, contents: nil)
            if let fh = try? FileHandle(forWritingTo: URL(fileURLWithPath: logPath)) {
                proc.standardOutput = fh
                proc.standardError = fh
            }

            do {
                try proc.run()
                self.process = proc
                self.pollHealth(logPath: logPath)
            } catch {
                DispatchQueue.main.async {
                    self.statusMessage = "Failed to launch backend: \(error.localizedDescription)"
                }
            }
        }
    }

    private func pollHealth(logPath: String) {
        for _ in 0..<60 {
            if let proc = process, !proc.isRunning {
                let tail = (try? String(contentsOfFile: logPath, encoding: .utf8))?.suffix(500) ?? ""
                DispatchQueue.main.async {
                    self.statusMessage = "Backend exited early. Check ~/.autobots/autobots_desktop.log\n\(tail)"
                }
                return
            }
            if checkHealthOnce() {
                DispatchQueue.main.async {
                    self.isReady = true
                    self.statusMessage = "Autobots Online"
                }
                return
            }
            Thread.sleep(forTimeInterval: 0.35)
        }
        DispatchQueue.main.async {
            self.statusMessage = "Backend timed out starting. Check ~/.autobots/autobots_desktop.log"
        }
    }

    func stop() {
        if let proc = process, proc.isRunning {
            proc.terminate()
            proc.waitUntilExit()
        }
        process = nil
        DispatchQueue.main.async {
            self.isReady = false
        }
    }
}

final class WebUIDelegate: NSObject, WKUIDelegate {
    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.begin { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "Autobots"
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.runModal()
        completionHandler()
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "Confirm"
        alert.informativeText = message
        alert.addButton(withTitle: "Confirm")
        alert.addButton(withTitle: "Cancel")
        completionHandler(alert.runModal() == .alertFirstButtonReturn)
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptTextInputPanelWithPrompt prompt: String,
        defaultText: String?,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (String?) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = prompt
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        input.stringValue = defaultText ?? ""
        alert.accessoryView = input
        alert.window.initialFirstResponder = input
        if alert.runModal() == .alertFirstButtonReturn {
            completionHandler(input.stringValue)
        } else {
            completionHandler(nil)
        }
    }
}

final class AutobotsWebView: WKWebView {
    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        if event.type == .keyDown {
            let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
            let chars = event.charactersIgnoringModifiers?.lowercased() ?? ""
            if flags == .command {
                switch chars {
                case "v":
                    if NSApp.sendAction(#selector(NSText.paste(_:)), to: nil, from: self) { return true }
                case "c":
                    if NSApp.sendAction(#selector(NSText.copy(_:)), to: nil, from: self) { return true }
                case "x":
                    if NSApp.sendAction(#selector(NSText.cut(_:)), to: nil, from: self) { return true }
                case "a":
                    if NSApp.sendAction(#selector(NSText.selectAll(_:)), to: nil, from: self) { return true }
                case "z":
                    if NSApp.sendAction(Selector(("undo:")), to: nil, from: self) { return true }
                default:
                    break
                }
            } else if flags == [.command, .shift], chars == "z" {
                if NSApp.sendAction(Selector(("redo:")), to: nil, from: self) { return true }
            }
        }
        return super.performKeyEquivalent(with: event)
    }
}

struct WebStudioView: NSViewRepresentable {
    let url: URL

    func makeCoordinator() -> WebUIDelegate {
        WebUIDelegate()
    }

    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")
        let wv = AutobotsWebView(frame: .zero, configuration: config)
        wv.uiDelegate = context.coordinator
        wv.load(URLRequest(url: url))
        return wv
    }

    func updateNSView(_ nsView: WKWebView, context: Context) {
        if nsView.url == nil {
            nsView.load(URLRequest(url: url))
        }
    }
}

struct StudioContentView: View {
    @ObservedObject var manager: BackendManager

    var body: some View {
        Group {
            if manager.isReady {
                WebStudioView(url: manager.serverURL)
            } else {
                VStack(spacing: 16) {
                    ProgressView()
                        .scaleEffect(1.2)
                    Text("Autobots")
                        .font(.title2.bold())
                    Text(manager.statusMessage)
                        .font(.callout)
                        .foregroundColor(.secondary)
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 32)
                    Text("Created by Dr. Timothy Tok (@drtim83)")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Button("Retry Connection") {
                        manager.start()
                    }
                    .buttonStyle(.borderedProminent)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color(NSColor.windowBackgroundColor))
            }
        }
        .frame(minWidth: 1080, minHeight: 720)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private var mainWindow: NSWindow?
    let backend = BackendManager()

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        setupMainMenu()
        setupMenuBar()
        backend.start()
        openStudioWindow()
    }

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // App menu
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(NSMenuItem(title: "About Autobots", action: #selector(showAbout), keyEquivalent: ""))
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(NSMenuItem(title: "Hide Autobots", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h"))
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(NSMenuItem(title: "Quit Autobots", action: #selector(quitApp), keyEquivalent: "q"))
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        // Edit menu (enables Cmd+V Paste, Cmd+C Copy, Cmd+X Cut, Cmd+A Select All, Cmd+Z Undo inside WKWebView)
        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(NSMenuItem(title: "Undo", action: Selector(("undo:")), keyEquivalent: "z"))
        let redoItem = NSMenuItem(title: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        redoItem.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(redoItem)
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(NSMenuItem(title: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
        editMenu.addItem(NSMenuItem(title: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
        editMenu.addItem(NSMenuItem(title: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
        editMenu.addItem(NSMenuItem(title: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        // Window menu
        let winMenuItem = NSMenuItem()
        let winMenu = NSMenu(title: "Window")
        winMenu.addItem(NSMenuItem(title: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"))
        winMenu.addItem(NSMenuItem(title: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m"))
        winMenu.addItem(NSMenuItem(title: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: ""))
        winMenuItem.submenu = winMenu
        mainMenu.addItem(winMenuItem)

        NSApp.mainMenu = mainMenu
    }

    func applicationWillTerminate(_ notification: Notification) {
        backend.stop()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            openStudioWindow()
        }
        return true
    }

    private func setupMenuBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = statusItem.button {
            button.image = NSImage(systemSymbolName: "cpu.fill", accessibilityDescription: "Autobots")
        }
        let menu = NSMenu()
        menu.addItem(NSMenuItem(title: "Open Bot Studio", action: #selector(openStudioWindow), keyEquivalent: "o"))
        menu.addItem(NSMenuItem(title: "Open in Default Browser", action: #selector(openInBrowser), keyEquivalent: "b"))
        menu.addItem(NSMenuItem.separator())
        menu.addItem(NSMenuItem(title: "Restart Backend", action: #selector(restartBackend), keyEquivalent: "r"))
        menu.addItem(NSMenuItem(title: "About Autobots", action: #selector(showAbout), keyEquivalent: ""))
        menu.addItem(NSMenuItem.separator())
        menu.addItem(NSMenuItem(title: "Quit Autobots", action: #selector(quitApp), keyEquivalent: "q"))
        statusItem.menu = menu
    }

    @objc func openStudioWindow() {
        if mainWindow == nil {
            let hosting = NSHostingController(rootView: StudioContentView(manager: backend))
            let win = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1280, height: 840),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered,
                defer: false
            )
            win.title = "Autobots — Bot Studio & Swarm Command Center"
            win.contentViewController = hosting
            win.center()
            win.isReleasedWhenClosed = false
            mainWindow = win
        }
        mainWindow?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc func openInBrowser() {
        NSWorkspace.shared.open(backend.serverURL)
    }

    @objc func restartBackend() {
        backend.start()
    }

    @objc func showAbout() {
        let alert = NSAlert()
        alert.messageText = "Autobots v1.0.0"
        alert.informativeText = "Hybrid local llama.cpp + Google Gemini multi-agent & Telegram bot platform.\n\nDesigned, Architected, and Created by Dr. Timothy Tok (@drtim83)."
        alert.runModal()
    }

    @objc func quitApp() {
        backend.stop()
        NSApp.terminate(nil)
    }
}

@main
struct AutobotsLauncher {
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.run()
    }
}
