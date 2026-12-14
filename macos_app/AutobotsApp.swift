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
            let env = self.augmentedEnvironment(rootPath: rootPath)
            var pythonExec: String? = nil

            if FileManager.default.isExecutableFile(atPath: devVenvPython) {
                pythonExec = devVenvPython
            } else if FileManager.default.isExecutableFile(atPath: managedPython) {
                pythonExec = managedPython
            } else if let uvPath = self.findUvPath() {
                DispatchQueue.main.async {
                    self.statusMessage = "Installing Autobots Python runtime (first launch)..."
                }
                let setup = Process()
                setup.executableURL = URL(fileURLWithPath: "/bin/zsh")
                setup.arguments = [
                    "-lc",
                    "\"\(uvPath)\" venv --python 3.11 \"\(managedVenvDir)\" && \"\(uvPath)\" pip install --python \"\(managedPython)\" -e \"\(rootPath)\"",
                ]
                setup.environment = env
                try? setup.run()
                setup.waitUntilExit()
                if FileManager.default.isExecutableFile(atPath: managedPython) {
                    pythonExec = managedPython
                }
            }

            guard let py = pythonExec else {
                DispatchQueue.main.async {
                    self.statusMessage = "Missing uv or Python 3.11 environment. Run 'brew install uv' then Restart Backend."
                }
                return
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
            proc.currentDirectoryURL = URL(fileURLWithPath: rootPath)
            proc.environment = env

            let logURL = URL(fileURLWithPath: "\(autobotsHome)/autobots_desktop.log")
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
            if let fh = try? FileHandle(forWritingTo: logURL) {
                proc.standardOutput = fh
                proc.standardError = fh
            }

            do {
                try proc.run()
                self.process = proc
                self.pollHealth()
            } catch {
                DispatchQueue.main.async {
                    self.statusMessage = "Failed to launch backend: \(error.localizedDescription)"
                }
            }
        }
    }

    private func pollHealth() {
        let healthURL = URL(string: "http://127.0.0.1:\(port)/api/health")!
        for _ in 0..<40 {
            if let data = try? Data(contentsOf: healthURL),
               let str = String(data: data, encoding: .utf8),
               str.contains("\"ok\"") {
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

struct WebStudioView: NSViewRepresentable {
    let url: URL

    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")
        let wv = WKWebView(frame: .zero, configuration: config)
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
        setupMenuBar()
        backend.start()
        openStudioWindow()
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
