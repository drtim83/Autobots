import AppKit
import ApplicationServices
import CoreGraphics
import Darwin
import Foundation
import SwiftUI
import WebKit

final class NativeMacBridge {
    let port: UInt16 = 8788
    let token: String
    private var serverFD: Int32 = -1
    private var isRunning = false
    private let stateLock = NSLock()
    private let queue = DispatchQueue(label: "com.drtim83.autobots.nativebridge", qos: .userInitiated)

    init() {
        let fm = FileManager.default
        let home = fm.homeDirectoryForCurrentUser.path
        let dir = "\(home)/.autobots"
        let tokPath = "\(dir)/mac_bridge.token"
        if let existing = try? String(contentsOfFile: tokPath, encoding: .utf8) {
            let trimmed = existing.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                self.token = trimmed
                return
            }
        }
        let fresh = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        try? fm.createDirectory(atPath: dir, withIntermediateDirectories: true)
        if fm.createFile(
            atPath: tokPath,
            contents: Data(fresh.utf8),
            attributes: [.posixPermissions: 0o600]
        ) {
            self.token = fresh
        } else {
            self.token = fresh
        }
    }

    func start() {
        stop()
        signal(SIGPIPE, SIG_IGN)
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return }

        var reuse: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = port.bigEndian
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))

        let bindResult = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindResult == 0, Darwin.listen(fd, 16) == 0 else {
            Darwin.close(fd)
            return
        }

        stateLock.lock()
        serverFD = fd
        isRunning = true
        stateLock.unlock()

        queue.async { [weak self] in
            self?.acceptLoop(fd: fd)
        }
    }

    func stop() {
        stateLock.lock()
        isRunning = false
        let fd = serverFD
        serverFD = -1
        stateLock.unlock()
        if fd >= 0 {
            Darwin.shutdown(fd, SHUT_RDWR)
            Darwin.close(fd)
        }
    }

    private func acceptLoop(fd: Int32) {
        while true {
            stateLock.lock()
            let active = isRunning && serverFD == fd
            stateLock.unlock()
            if !active { break }

            let clientFD = Darwin.accept(fd, nil, nil)
            if clientFD < 0 {
                if errno == EINTR { continue }
                break
            }
            var noSigPipe: Int32 = 1
            setsockopt(clientFD, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size))
            var tv = timeval(tv_sec: 10, tv_usec: 0)
            setsockopt(clientFD, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
            setsockopt(clientFD, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                self?.handleClient(clientFD)
            }
        }
    }

    private func handleClient(_ clientFD: Int32) {
        defer { Darwin.close(clientFD) }
        guard let req = readHTTPRequest(clientFD) else {
            sendJSON(clientFD, status: 400, reason: "Bad Request", payload: ["ok": false, "error": "invalid_request"])
            return
        }
        if req.headers["x-autobots-token"] != token {
            sendJSON(clientFD, status: 401, reason: "Unauthorized", payload: ["ok": false, "error": "unauthorized"])
            return
        }

        switch (req.method, req.path) {
        case ("GET", "/status"):
            let trusted = AXIsProcessTrusted()
            sendJSON(
                clientFD,
                status: 200,
                reason: "OK",
                payload: ["ok": true, "accessibility_trusted": trusted, "pid": Int(getpid())]
            )

        case ("POST", "/accessibility/prompt"):
            var trusted = false
            DispatchQueue.main.sync {
                let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
                let opts = [key: true] as CFDictionary
                trusted = AXIsProcessTrustedWithOptions(opts)
            }
            sendJSON(
                clientFD,
                status: 200,
                reason: "OK",
                payload: ["ok": true, "accessibility_trusted": trusted]
            )

        case ("POST", "/type"):
            guard AXIsProcessTrusted() else {
                sendJSON(
                    clientFD,
                    status: 403,
                    reason: "Forbidden",
                    payload: ["ok": false, "error": "accessibility_denied", "accessibility_trusted": false]
                )
                return
            }
            guard let obj = (try? JSONSerialization.jsonObject(with: req.body)) as? [String: Any] else {
                sendJSON(clientFD, status: 400, reason: "Bad Request", payload: ["ok": false, "error": "invalid_json"])
                return
            }
            let rawName = (obj["app_name"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let rawPath = (obj["app_path"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let text = obj["text"] as? String ?? ""
            let shortcut = (obj["shortcut"] as? String ?? "none").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            let pressEnter = (obj["press_enter"] as? Bool) ?? true
            let rawDelay = (obj["delay_seconds"] as? Double) ?? 1.5
            let delaySeconds = max(0.3, min(rawDelay, 5.0))

            guard !rawName.isEmpty || !rawPath.isEmpty else {
                sendJSON(clientFD, status: 400, reason: "Bad Request", payload: ["ok": false, "error": "missing_app_name"])
                return
            }
            guard !text.isEmpty else {
                sendJSON(clientFD, status: 400, reason: "Bad Request", payload: ["ok": false, "error": "missing_text"])
                return
            }

            let resolved = rawPath.isEmpty ? resolveMacApp(rawName) : (name: rawName, path: rawPath)
            let appName = resolved.name.isEmpty ? rawName : resolved.name
            let appPath = resolved.path

            if isBlockedSelfContainmentApp(rawName, rawPath) || isBlockedSelfContainmentApp(appName, appPath) {
                sendJSON(
                    clientFD,
                    status: 403,
                    reason: "Forbidden",
                    payload: [
                        "ok": false,
                        "error": "blocked_antigravity",
                        "detail": "Autobots is self-contained and cannot open or interact with Antigravity.",
                    ]
                )
                return
            }

            let target = appPath.isEmpty ? appName : appPath
            let openProc = Process()
            openProc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
            openProc.arguments = ["-a", target]
            let errPipe = Pipe()
            openProc.standardError = errPipe
            do {
                try openProc.run()
                openProc.waitUntilExit()
            } catch {
                sendJSON(
                    clientFD,
                    status: 500,
                    reason: "Internal Server Error",
                    payload: ["ok": false, "error": "open_failed: \(error.localizedDescription)"]
                )
                return
            }
            if openProc.terminationStatus != 0 {
                let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                let errStr = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                sendJSON(
                    clientFD,
                    status: 500,
                    reason: "Internal Server Error",
                    payload: ["ok": false, "error": "Failed to open '\(appName)' (exit \(openProc.terminationStatus)): \(errStr)"]
                )
                return
            }

            DispatchQueue.main.sync {
                let lowerName = appName.lowercased()
                let lowerPath = appPath.lowercased()
                for running in NSWorkspace.shared.runningApplications {
                    let matchURL = !lowerPath.isEmpty && (running.bundleURL?.path.lowercased() == lowerPath)
                    let matchName = !lowerName.isEmpty && ((running.localizedName ?? "").lowercased() == lowerName)
                    if matchURL || matchName {
                        if #available(macOS 14.0, *) {
                            running.activate()
                        } else {
                            running.activate(options: [.activateIgnoringOtherApps])
                        }
                        break
                    }
                }
            }

            Thread.sleep(forTimeInterval: delaySeconds)

            DispatchQueue.main.sync {
                let pb = NSPasteboard.general
                pb.clearContents()
                pb.setString(text, forType: .string)
            }

            if shortcut == "cmd+l" {
                postKey(37, flags: .maskCommand)
                Thread.sleep(forTimeInterval: 0.25)
            } else if shortcut == "cmd+n" {
                postKey(45, flags: .maskCommand)
                Thread.sleep(forTimeInterval: 0.25)
            } else if shortcut == "cmd+shift+l" {
                postKey(37, flags: [.maskCommand, .maskShift])
                Thread.sleep(forTimeInterval: 0.25)
            }

            postKey(9, flags: .maskCommand)
            Thread.sleep(forTimeInterval: 0.2)
            if pressEnter {
                postKey(36, flags: [])
            }

            sendJSON(
                clientFD,
                status: 200,
                reason: "OK",
                payload: ["ok": true, "accessibility_trusted": true, "pasted": true, "resolved_name": appName]
            )

        case ("GET", "/apps"):
            let installed = installedMacApps().map { ["name": $0.name, "path": $0.path] }
            var runningNames: [String] = []
            DispatchQueue.main.sync {
                runningNames = NSWorkspace.shared.runningApplications
                    .filter { $0.activationPolicy == .regular }
                    .compactMap { $0.localizedName }
            }
            sendJSON(
                clientFD,
                status: 200,
                reason: "OK",
                payload: ["ok": true, "installed": installed, "running": runningNames]
            )

        case ("POST", "/open-app"):
            guard let obj = (try? JSONSerialization.jsonObject(with: req.body)) as? [String: Any] else {
                sendJSON(clientFD, status: 400, reason: "Bad Request", payload: ["ok": false, "error": "invalid_json"])
                return
            }
            let rawName = (obj["app_name"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let rawPath = (obj["app_path"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let targetArg = (obj["target"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !rawName.isEmpty || !rawPath.isEmpty else {
                sendJSON(clientFD, status: 400, reason: "Bad Request", payload: ["ok": false, "error": "missing_app_name"])
                return
            }
            let resolved = rawPath.isEmpty ? resolveMacApp(rawName) : (name: rawName, path: rawPath)
            let appName = resolved.name.isEmpty ? rawName : resolved.name
            let appPath = resolved.path

            if isBlockedSelfContainmentApp(rawName, rawPath) || isBlockedSelfContainmentApp(appName, appPath) {
                sendJSON(
                    clientFD,
                    status: 403,
                    reason: "Forbidden",
                    payload: [
                        "ok": false,
                        "error": "blocked_antigravity",
                        "detail": "Autobots is self-contained and cannot open or interact with Antigravity.",
                    ]
                )
                return
            }

            let openProc = Process()
            openProc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
            var args = ["-a", appPath.isEmpty ? appName : appPath]
            if !targetArg.isEmpty {
                args.append(targetArg)
            }
            openProc.arguments = args
            let errPipe = Pipe()
            openProc.standardError = errPipe
            do {
                try openProc.run()
                openProc.waitUntilExit()
            } catch {
                sendJSON(
                    clientFD,
                    status: 500,
                    reason: "Internal Server Error",
                    payload: ["ok": false, "error": "open_failed: \(error.localizedDescription)"]
                )
                return
            }
            if openProc.terminationStatus != 0 {
                let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                let errStr = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                sendJSON(
                    clientFD,
                    status: 500,
                    reason: "Internal Server Error",
                    payload: ["ok": false, "error": "Failed to open '\(appName)' (exit \(openProc.terminationStatus)): \(errStr)"]
                )
                return
            }
            DispatchQueue.main.sync {
                let lowerName = appName.lowercased()
                let lowerPath = appPath.lowercased()
                for running in NSWorkspace.shared.runningApplications {
                    let matchURL = !lowerPath.isEmpty && (running.bundleURL?.path.lowercased() == lowerPath)
                    let matchName = !lowerName.isEmpty && ((running.localizedName ?? "").lowercased() == lowerName)
                    if matchURL || matchName {
                        if #available(macOS 14.0, *) {
                            running.activate()
                        } else {
                            running.activate(options: [.activateIgnoringOtherApps])
                        }
                        break
                    }
                }
            }
            sendJSON(
                clientFD,
                status: 200,
                reason: "OK",
                payload: ["ok": true, "resolved_name": appName, "resolved_path": appPath]
            )

        case ("POST", "/screenshot"):
            let formatter = DateFormatter()
            formatter.dateFormat = "yyyyMMdd_HHmmss"
            let filename = "screenshot_\(formatter.string(from: Date())).png"
            let tmpPath = (NSTemporaryDirectory() as NSString).appendingPathComponent("autobots_\(UUID().uuidString).png")
            defer { try? FileManager.default.removeItem(atPath: tmpPath) }

            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
            proc.arguments = ["-x", tmpPath]
            let errPipe = Pipe()
            proc.standardError = errPipe
            do {
                try proc.run()
                proc.waitUntilExit()
            } catch {
                sendJSON(
                    clientFD,
                    status: 500,
                    reason: "Internal Server Error",
                    payload: ["ok": false, "error": "screencapture_failed: \(error.localizedDescription)"]
                )
                return
            }
            guard proc.terminationStatus == 0,
                  let data = FileManager.default.contents(atPath: tmpPath),
                  !data.isEmpty else {
                let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                let errStr = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                sendJSON(
                    clientFD,
                    status: 403,
                    reason: "Forbidden",
                    payload: [
                        "ok": false,
                        "error": "screen_recording_denied",
                        "detail": errStr.isEmpty ? "Screen Recording permission needed" : errStr,
                    ]
                )
                return
            }
            sendJSON(
                clientFD,
                status: 200,
                reason: "OK",
                payload: [
                    "ok": true,
                    "filename": filename,
                    "size": data.count,
                    "png_base64": data.base64EncodedString(),
                ]
            )

        case ("POST", "/cleaner/scan"):
            let obj = ((try? JSONSerialization.jsonObject(with: req.body)) as? [String: Any]) ?? [:]
            let query = (obj["query"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let includeBrew = (obj["include_homebrew"] as? Bool) ?? true
            let minSizeMb = (obj["min_size_mb"] as? Double) ?? 1.0
            let limit = max(5, min((obj["limit"] as? Int) ?? 30, 80))
            let result = cleanerScanPayload(
                query: query,
                includeHomebrew: includeBrew,
                minSizeMB: minSizeMb,
                limit: limit
            )
            sendJSON(clientFD, status: 200, reason: "OK", payload: result)

        case ("POST", "/cleaner/clean"):
            guard let obj = (try? JSONSerialization.jsonObject(with: req.body)) as? [String: Any] else {
                sendJSON(clientFD, status: 400, reason: "Bad Request", payload: ["ok": false, "error": "invalid_json"])
                return
            }
            let rawPaths = (obj["paths"] as? [String]) ?? []
            let brewCleanup = (obj["brew_cleanup"] as? Bool) ?? false
            let brewAutoremove = (obj["brew_autoremove"] as? Bool) ?? false
            let result = cleanerCleanPayload(
                paths: rawPaths,
                brewCleanup: brewCleanup,
                brewAutoremove: brewAutoremove
            )
            sendJSON(clientFD, status: 200, reason: "OK", payload: result)

        default:
            sendJSON(clientFD, status: 404, reason: "Not Found", payload: ["ok": false, "error": "not_found"])
        }
    }

    private func cleanerAllowedRoots() -> [(category: String, path: String)] {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return [
            ("Application Support", "\(home)/Library/Application Support"),
            ("Caches", "\(home)/Library/Caches"),
            ("Preferences", "\(home)/Library/Preferences"),
            ("Saved State", "\(home)/Library/Saved Application State"),
            ("Logs", "\(home)/Library/Logs"),
            ("HTTPStorages", "\(home)/Library/HTTPStorages"),
            ("WebKit", "\(home)/Library/WebKit"),
            ("LaunchAgents", "\(home)/Library/LaunchAgents"),
            ("Containers", "\(home)/Library/Containers"),
        ]
    }

    private func normalizeToken(_ raw: String) -> String {
        let scalars = raw.lowercased().unicodeScalars.filter { CharacterSet.alphanumerics.contains($0) }
        return String(String.UnicodeScalarView(scalars))
    }

    private func installedAppSignals() -> (names: [String], bundleIds: Set<String>, tokens: Set<String>) {
        var names: [String] = []
        var bundleIds = Set<String>()
        var tokens = Set<String>()
        for app in installedMacApps() {
            names.append(app.name.lowercased())
            let norm = normalizeToken(app.name)
            if norm.count >= 3 { tokens.insert(norm) }
            for word in app.name.lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber }) {
                if word.count >= 4 { tokens.insert(String(word)) }
            }
            let plistPath = (app.path as NSString).appendingPathComponent("Contents/Info.plist")
            if let dict = NSDictionary(contentsOfFile: plistPath),
               let bid = (dict["CFBundleIdentifier"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
               !bid.isEmpty {
                let low = bid.lowercased()
                bundleIds.insert(low)
                if let last = low.split(separator: ".").last, last.count >= 4 {
                    tokens.insert(String(last))
                }
            }
        }
        return (names, bundleIds, tokens)
    }

    private func isProtectedCleanerEntry(_ entryName: String) -> Bool {
        let low = entryName.lowercased()
        let protectedPrefixes = [
            "com.apple.",
            "apple",
            "icloud",
            "cloudkit",
            "mobileasset",
            "callhistory",
            "com.drtim83.",
            "autobots",
            ".ds_store",
            ".localized",
        ]
        if protectedPrefixes.contains(where: { low.hasPrefix($0) }) {
            return true
        }
        let protectedKeywords = [
            "addressbook",
            "calendars",
            "contacts",
            "knowledge",
            "dock",
            "finder",
            "safari",
            "mail",
            "messages",
            "photos",
            "antigravity",
            "google",
            "chrome",
            "chromium",
            "microsoft",
            "homebrew",
            "openssh",
            "keychains",
            "uv",
            "python",
            "node",
            "npm",
            "zsh",
            "bash",
            "git",
            "cursor",
            "vscode",
            "visual studio code",
            "docker",
            "crashreporter",
            "diagnosticreports",
            "familycircled",
            "geoservices",
            "passkit",
            "siri",
            "spotlight",
            "translocation",
        ]
        for kw in protectedKeywords {
            if low == kw || low.contains(".\(kw)") || low.contains("\(kw).") || low.hasPrefix("\(kw)-") || low.hasPrefix("\(kw)_") || low.contains(" \(kw)") || low.hasPrefix("\(kw) ") {
                return true
            }
        }
        return false
    }

    private func matchesInstalledApp(_ entryName: String, signals: (names: [String], bundleIds: Set<String>, tokens: Set<String>)) -> Bool {
        let low = entryName.lowercased()
        for bid in signals.bundleIds {
            if low == bid || low.hasPrefix("\(bid).") || low.hasPrefix("\(bid)-") || low.hasSuffix(".\(bid).plist") {
                return true
            }
        }
        let normEntry = normalizeToken(entryName)
        if normEntry.count >= 4 {
            for tok in signals.tokens where tok.count >= 4 {
                if normEntry == tok || normEntry.contains(tok) {
                    return true
                }
            }
        }
        return false
    }

    private func entrySizeBytes(atPath path: String) -> Int64 {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: path, isDirectory: &isDir) else { return 0 }
        if !isDir.boolValue {
            let attrs = try? fm.attributesOfItem(atPath: path)
            return (attrs?[.size] as? NSNumber)?.int64Value ?? 0
        }
        let url = URL(fileURLWithPath: path)
        guard let en = fm.enumerator(
            at: url,
            includingPropertiesForKeys: [.isRegularFileKey, .isSymbolicLinkKey, .totalFileAllocatedSizeKey, .fileSizeKey],
            options: []
        ) else { return 0 }
        var total: Int64 = 0
        var scanned = 0
        for case let itemURL as URL in en {
            scanned += 1
            if scanned > 35000 { break }
            guard let vals = try? itemURL.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .totalFileAllocatedSizeKey, .fileSizeKey]) else {
                continue
            }
            if vals.isSymbolicLink == true {
                en.skipDescendants()
                continue
            }
            if vals.isRegularFile == true {
                let sz = vals.totalFileAllocatedSize ?? vals.fileSize ?? 0
                total += Int64(sz)
            }
        }
        return total
    }

    private func findBrewBinary() -> String? {
        for cand in ["/opt/homebrew/bin/brew", "/usr/local/bin/brew"] {
            if FileManager.default.isExecutableFile(atPath: cand) {
                return cand
            }
        }
        return nil
    }

    private func runShellCmd(_ execPath: String, args: [String]) -> (code: Int32, out: String) {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: execPath)
        proc.arguments = args
        var env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:\(home)/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["HOMEBREW_NO_AUTO_UPDATE"] = "1"
        env["HOMEBREW_NO_ANALYTICS"] = "1"
        proc.environment = env
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe
        do {
            try proc.run()
            proc.waitUntilExit()
        } catch {
            return (-1, error.localizedDescription)
        }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        let txt = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return (proc.terminationStatus, txt)
    }

    private func cleanerScanPayload(query: String, includeHomebrew: Bool, minSizeMB: Double, limit: Int) -> [String: Any] {
        let fm = FileManager.default
        let home = fm.homeDirectoryForCurrentUser.path
        let signals = installedAppSignals()
        let qLower = query.lowercased()
        let effectiveMinBytes: Int64 = qLower.isEmpty ? Int64(max(0.0, minSizeMB) * 1024 * 1024) : 0

        var candidates: [[String: Any]] = []
        var candidateBytesTotal: Int64 = 0

        for root in cleanerAllowedRoots() {
            guard let items = try? fm.contentsOfDirectory(atPath: root.path) else { continue }
            for item in items {
                if item == ".DS_Store" { continue }
                let low = item.lowercased()
                if isProtectedCleanerEntry(low) { continue }
                if matchesInstalledApp(low, signals: signals) { continue }

                let fullPath = (root.path as NSString).appendingPathComponent(item)
                if !qLower.isEmpty && !low.contains(qLower) && !fullPath.lowercased().contains(qLower) {
                    continue
                }
                let bytes = entrySizeBytes(atPath: fullPath)
                if bytes < effectiveMinBytes { continue }
                candidateBytesTotal += bytes
                let mb = Double(bytes) / (1024.0 * 1024.0)
                candidates.append([
                    "category": root.category,
                    "name": item,
                    "path": fullPath,
                    "size_bytes": bytes,
                    "size_mb": (mb * 10.0).rounded() / 10.0,
                    "reason": "No matching installed app found",
                ])
            }
        }

        candidates.sort {
            (($0["size_bytes"] as? Int64) ?? 0) > (($1["size_bytes"] as? Int64) ?? 0)
        }
        let limited = Array(candidates.prefix(limit))

        let trashBytes = entrySizeBytes(atPath: "\(home)/.Trash")
        let trashMB = ((Double(trashBytes) / (1024.0 * 1024.0)) * 10.0).rounded() / 10.0
        var diskFreeGB = 0.0
        if let attrs = try? fm.attributesOfFileSystem(forPath: "/"),
           let freeNum = attrs[.systemFreeSize] as? NSNumber {
            diskFreeGB = ((freeNum.doubleValue / (1024.0 * 1024.0 * 1024.0)) * 10.0).rounded() / 10.0
        }

        var brewInfo: [String: Any] = ["installed": false]
        if includeHomebrew, let brew = findBrewBinary() {
            let cacheRes = runShellCmd(brew, args: ["--cache"])
            let cachePath = cacheRes.out.components(separatedBy: .newlines).first ?? ""
            let cacheBytes = cachePath.isEmpty ? 0 : entrySizeBytes(atPath: cachePath)
            let cacheMB = ((Double(cacheBytes) / (1024.0 * 1024.0)) * 10.0).rounded() / 10.0
            let cleanDry = runShellCmd(brew, args: ["cleanup", "--dry-run"])
            let autoDry = runShellCmd(brew, args: ["autoremove", "--dry-run"])
            let docRes = runShellCmd(brew, args: ["doctor"])
            brewInfo = [
                "installed": true,
                "binary": brew,
                "cache_path": cachePath,
                "cache_mb": cacheMB,
                "cleanup_dry_run": String(cleanDry.out.prefix(1500)),
                "autoremove_dry_run": String(autoDry.out.prefix(1000)),
                "doctor": String(docRes.out.prefix(1200)),
                "doctor_ok": docRes.code == 0,
            ]
        }

        let totalMB = ((Double(candidateBytesTotal) / (1024.0 * 1024.0)) * 10.0).rounded() / 10.0
        return [
            "ok": true,
            "disk_free_gb": diskFreeGB,
            "trash_mb": trashMB,
            "leftover_count": candidates.count,
            "total_leftover_mb": totalMB,
            "leftovers": limited,
            "homebrew": brewInfo,
        ]
    }

    private func isSafeCleanerTarget(_ rawPath: String) -> (ok: Bool, resolved: String, reason: String) {
        let fm = FileManager.default
        let trimmed = rawPath.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty || trimmed.contains("..") {
            return (false, trimmed, "Empty or invalid path traversal")
        }
        let expanded = (trimmed as NSString).expandingTildeInPath
        let resolvedURL = URL(fileURLWithPath: expanded).resolvingSymlinksInPath().standardizedFileURL
        let resolved = resolvedURL.path
        let baseName = resolvedURL.lastPathComponent
        if isProtectedCleanerEntry(baseName) || resolved.contains("/.ssh/") || resolved.contains("/.oci/") || resolved.contains("/.autobots/") || resolved.contains("/.gemini/") {
            return (false, resolved, "Protected system/app path")
        }
        for root in cleanerAllowedRoots() {
            let rootResolved = URL(fileURLWithPath: root.path).resolvingSymlinksInPath().standardizedFileURL.path
            if resolved.hasPrefix(rootResolved + "/") && resolved.count > rootResolved.count + 1 {
                if !fm.fileExists(atPath: resolved) {
                    return (false, resolved, "Path does not exist")
                }
                return (true, resolved, "ok")
            }
        }
        return (false, resolved, "Outside allowed ~/Library cleaner directories")
    }

    private func cleanerCleanPayload(paths: [String], brewCleanup: Bool, brewAutoremove: Bool) -> [String: Any] {
        let fm = FileManager.default
        var trashed: [[String: Any]] = []
        var skipped: [[String: Any]] = []
        var freedBytes: Int64 = 0

        for raw in paths {
            let check = isSafeCleanerTarget(raw)
            if !check.ok {
                skipped.append(["path": raw, "reason": check.reason])
                continue
            }
            let sz = entrySizeBytes(atPath: check.resolved)
            do {
                try fm.trashItem(at: URL(fileURLWithPath: check.resolved), resultingItemURL: nil)
                freedBytes += sz
                let mb = ((Double(sz) / (1024.0 * 1024.0)) * 10.0).rounded() / 10.0
                trashed.append(["path": check.resolved, "size_mb": mb])
            } catch {
                skipped.append(["path": check.resolved, "reason": error.localizedDescription])
            }
        }

        var brewParts: [String] = []
        if let brew = findBrewBinary() {
            if brewAutoremove {
                let res = runShellCmd(brew, args: ["autoremove"])
                brewParts.append("brew autoremove (exit \(res.code)):\n\(String(res.out.prefix(1200)))")
            }
            if brewCleanup {
                let res = runShellCmd(brew, args: ["cleanup", "-s"])
                brewParts.append("brew cleanup -s (exit \(res.code)):\n\(String(res.out.prefix(1200)))")
            }
        } else if brewCleanup || brewAutoremove {
            brewParts.append("Homebrew binary not found.")
        }

        let freedMB = ((Double(freedBytes) / (1024.0 * 1024.0)) * 10.0).rounded() / 10.0
        return [
            "ok": true,
            "trashed": trashed,
            "skipped": skipped,
            "freed_mb_estimate": freedMB,
            "brew_output": brewParts.joined(separator: "\n\n"),
        ]
    }

    private func installedMacApps() -> [(name: String, path: String)] {
        let fm = FileManager.default
        let homeApps = (fm.homeDirectoryForCurrentUser.path as NSString).appendingPathComponent("Applications")
        let dirs = [
            "/Applications",
            "/System/Applications",
            "/System/Applications/Utilities",
            homeApps,
        ]
        var seen = Set<String>()
        var result: [(name: String, path: String)] = []
        for dir in dirs {
            guard let items = try? fm.contentsOfDirectory(atPath: dir) else { continue }
            for item in items.sorted() where item.lowercased().hasSuffix(".app") {
                let full = (dir as NSString).appendingPathComponent(item)
                let key = full.lowercased()
                if seen.contains(key) { continue }
                seen.insert(key)
                let stem = String(item.dropLast(4))
                result.append((name: stem, path: full))
            }
        }
        return result
    }

    private func isBlockedSelfContainmentApp(_ name: String, _ path: String) -> Bool {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let p = path.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return n.contains("antigravity") || p.contains("antigravity") || n == "agy" || n == "agy.app"
    }

    private func resolveMacApp(_ rawName: String) -> (name: String, path: String) {
        let trimmed = rawName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return ("", "") }
        let stem = trimmed.lowercased().hasSuffix(".app") ? String(trimmed.dropLast(4)).trimmingCharacters(in: .whitespaces) : trimmed
        let q = stem.lowercased()
        let apps = installedMacApps()
        if let exact = apps.first(where: { $0.name.lowercased() == q }) {
            return exact
        }
        if let prefix = apps.first(where: { $0.name.lowercased().hasPrefix(q) }) {
            return prefix
        }
        if let partial = apps.first(where: { $0.name.lowercased().contains(q) }) {
            return partial
        }
        return (stem, "")
    }

    private func postKey(_ keyCode: CGKeyCode, flags: CGEventFlags) {
        guard let source = CGEventSource(stateID: .hidSystemState),
              let down = CGEvent(keyboardEventSource: source, virtualKey: keyCode, keyDown: true),
              let up = CGEvent(keyboardEventSource: source, virtualKey: keyCode, keyDown: false) else {
            return
        }
        down.flags = flags
        up.flags = flags
        down.post(tap: .cghidEventTap)
        Thread.sleep(forTimeInterval: 0.03)
        up.post(tap: .cghidEventTap)
    }

    private struct HTTPReq {
        let method: String
        let path: String
        let headers: [String: String]
        let body: Data
    }

    private func readHTTPRequest(_ clientFD: Int32) -> HTTPReq? {
        var buffer = Data()
        let delimiter = Data([13, 10, 13, 10])
        var headerEnd: Range<Data.Index>?
        var chunk = [UInt8](repeating: 0, count: 4096)

        while buffer.count < 65536 {
            let n = Darwin.recv(clientFD, &chunk, chunk.count, 0)
            if n <= 0 { break }
            buffer.append(contentsOf: chunk[0..<n])
            if let range = buffer.range(of: delimiter) {
                headerEnd = range
                break
            }
        }
        guard let hRange = headerEnd else { return nil }
        guard let headerStr = String(data: buffer.subdata(in: 0..<hRange.lowerBound), encoding: .utf8) else {
            return nil
        }
        let lines = headerStr.components(separatedBy: "\r\n")
        guard let reqLine = lines.first else { return nil }
        let parts = reqLine.split(separator: " ")
        guard parts.count >= 2 else { return nil }
        let method = String(parts[0]).uppercased()
        let rawPath = String(parts[1])
        let path = rawPath.split(separator: "?", maxSplits: 1).first.map(String.init) ?? rawPath

        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            if let idx = line.firstIndex(of: ":") {
                let k = line[..<idx].trimmingCharacters(in: .whitespaces).lowercased()
                let v = line[line.index(after: idx)...].trimmingCharacters(in: .whitespaces)
                headers[k] = v
            }
        }

        let contentLength = min(max(Int(headers["content-length"] ?? "0") ?? 0, 0), 1024 * 1024)
        var bodyData = buffer.subdata(in: hRange.upperBound..<buffer.count)
        while bodyData.count < contentLength {
            let n = Darwin.recv(clientFD, &chunk, chunk.count, 0)
            if n <= 0 { break }
            bodyData.append(contentsOf: chunk[0..<n])
        }
        if bodyData.count > contentLength {
            bodyData = bodyData.subdata(in: 0..<contentLength)
        }
        return HTTPReq(method: method, path: path, headers: headers, body: bodyData)
    }

    private func sendJSON(_ clientFD: Int32, status: Int, reason: String, payload: [String: Any]) {
        let body = (try? JSONSerialization.data(withJSONObject: payload)) ?? Data("{}".utf8)
        let header = "HTTP/1.1 \(status) \(reason)\r\nContent-Type: application/json\r\nContent-Length: \(body.count)\r\nConnection: close\r\n\r\n"
        var packet = Data(header.utf8)
        packet.append(body)
        packet.withUnsafeBytes { raw in
            guard let base = raw.baseAddress else { return }
            var sent = 0
            while sent < packet.count {
                let n = Darwin.send(clientFD, base.advanced(by: sent), packet.count - sent, 0)
                if n <= 0 { break }
                sent += n
            }
        }
    }
}

final class BackendManager: ObservableObject {
    @Published var isReady = false
    @Published var statusMessage = "Starting Autobots backend..."
    private var process: Process?
    private var relayProcess: Process?
    private var relayLlamaProcess: Process?
    private var relayActive = false
    private let nativeBridge = NativeMacBridge()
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
               !FileManager.default.fileExists(atPath: path) {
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
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["AUTOBOTS_NATIVE_BRIDGE_URL"] = "http://127.0.0.1:\(nativeBridge.port)"
        env["AUTOBOTS_NATIVE_BRIDGE_TOKEN"] = nativeBridge.token
        let backendPath = "\(rootPath)/backend"
        if let existingPy = env["PYTHONPATH"], !existingPy.isEmpty {
            env["PYTHONPATH"] = "\(backendPath):\(existingPy)"
        } else {
            env["PYTHONPATH"] = backendPath
        }
        return env
    }

    private func resolveRootPath() -> String {
        let fm = FileManager.default
        let home = fm.homeDirectoryForCurrentUser.path
        let runtimeRoot = "\(home)/.autobots/runtime"
        let runtimeServer = "\(runtimeRoot)/backend/autobots/server.py"
        let runtimePyproject = "\(runtimeRoot)/pyproject.toml"
        if fm.fileExists(atPath: runtimeServer), fm.fileExists(atPath: runtimePyproject) {
            return runtimeRoot
        }

        if let resPath = Bundle.main.resourcePath {
            let bundledPyproject = (resPath as NSString).appendingPathComponent("pyproject.toml")
            let bundledBackend = (resPath as NSString).appendingPathComponent("backend/autobots")
            if fm.fileExists(atPath: bundledPyproject), fm.fileExists(atPath: bundledBackend) {
                try? fm.createDirectory(atPath: runtimeRoot, withIntermediateDirectories: true)
                for item in ["pyproject.toml", "README.md", "backend", "docs", "frontend"] {
                    let src = (resPath as NSString).appendingPathComponent(item)
                    let dst = (runtimeRoot as NSString).appendingPathComponent(item)
                    guard fm.fileExists(atPath: src) else { continue }
                    if fm.fileExists(atPath: dst) {
                        try? fm.removeItem(atPath: dst)
                    }
                    try? fm.copyItem(atPath: src, toPath: dst)
                }
                if fm.fileExists(atPath: runtimeServer) {
                    return runtimeRoot
                }
                return resPath
            }
            if fm.fileExists(atPath: bundledPyproject) {
                return resPath
            }
        }
        return FileManager.default.currentDirectoryPath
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

    private func checkRelayHealthOnce() -> Bool {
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
               str.contains("\"ok\":true"),
               str.contains("\"mac_relay_connected\":true") {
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
        check.arguments = ["-B", "-c", "import fastapi, uvicorn, telegram, google.genai, pypdf, autobots"]
        check.environment = env
        do {
            try check.run()
            check.waitUntilExit()
            return check.terminationStatus == 0
        } catch {
            return false
        }
    }

    private func loadRelayConfig(autobotsHome: String) -> [String: Any]? {
        let path = "\(autobotsHome)/relay.json"
        guard let data = FileManager.default.contents(atPath: path),
              let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              (obj["enabled"] as? Bool) == true else {
            return nil
        }
        return obj
    }

    private func checkLocalLlamaHealth(port: Int) -> Bool {
        guard let url = URL(string: "http://127.0.0.1:\(port)/health") else { return false }
        var req = URLRequest(url: url)
        req.timeoutInterval = 1.5
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            if let http = resp as? HTTPURLResponse,
               http.statusCode == 200,
               let data = data,
               let str = String(data: data, encoding: .utf8),
               str.contains("ok") {
                ok = true
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 2.0)
        return ok
    }

    private func startRelayLlamaIfConfigured(autobotsHome: String) -> Int {
        let fm = FileManager.default
        let cfgPath = "\(autobotsHome)/config.json"
        var cfg: [String: Any] = [:]
        if let data = fm.contents(atPath: cfgPath),
           let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] {
            cfg = obj
        }
        let llamaPort = (cfg["llama_port"] as? Int) ?? 8080
        let ctxSize = (cfg["llama_ctx_size"] as? Int) ?? 8192
        let gpuLayers = (cfg["llama_gpu_layers"] as? Int) ?? 99
        let modelPath = ((cfg["default_local_model"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)

        let customBin = ((cfg["llama_binary"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let binCandidates = [customBin, "/opt/homebrew/bin/llama-server", "/usr/local/bin/llama-server"].filter { !$0.isEmpty }
        guard let binary = binCandidates.first(where: { fm.isExecutableFile(atPath: $0) }),
              !modelPath.isEmpty,
              fm.fileExists(atPath: modelPath) else {
            return llamaPort
        }
        if checkLocalLlamaHealth(port: llamaPort) {
            return llamaPort
        }

        let logsDir = "\(autobotsHome)/logs"
        try? fm.createDirectory(atPath: logsDir, withIntermediateDirectories: true)
        let logPath = "\(logsDir)/llama-server.log"
        fm.createFile(atPath: logPath, contents: nil)

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: binary)
        proc.arguments = [
            "-m", modelPath,
            "--host", "127.0.0.1",
            "--port", "\(llamaPort)",
            "-c", "\(ctxSize)",
            "-ngl", "\(gpuLayers)",
            "--jinja",
        ]
        if let fh = try? FileHandle(forWritingTo: URL(fileURLWithPath: logPath)) {
            proc.standardOutput = fh
            proc.standardError = fh
        }
        if (try? proc.run()) != nil {
            self.relayLlamaProcess = proc
        }
        return llamaPort
    }

    func start() {
        stop()
        nativeBridge.start()
        let rootPath = resolveRootPath()
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let autobotsHome = "\(home)/.autobots"
        try? FileManager.default.createDirectory(atPath: autobotsHome, withIntermediateDirectories: true)

        if let relayCfg = loadRelayConfig(autobotsHome: autobotsHome),
           let vmHost = (relayCfg["vm_host"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
           !vmHost.isEmpty {
            let vmUser = (relayCfg["vm_user"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "azureuser"
            let sshKey = (relayCfg["ssh_key"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "\(home)/.ssh/oci_autobots.key"
            let remotePort = (relayCfg["remote_port"] as? Int) ?? Int(nativeBridge.port)
            relayActive = true
            DispatchQueue.main.async {
                self.statusMessage = "Connecting Mac Relay & Local LLM to Azure (\(vmHost))..."
            }
            DispatchQueue.global(qos: .userInitiated).async {
                let llamaPort = self.startRelayLlamaIfConfigured(autobotsHome: autobotsHome)
                self.runRelayLoop(vmUser: vmUser, vmHost: vmHost, sshKey: sshKey, remotePort: remotePort, llamaPort: llamaPort)
            }
            return
        }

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
                "-B",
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

    private func runRelayLoop(vmUser: String, vmHost: String, sshKey: String, remotePort: Int, llamaPort: Int) {
        let logPath = "\(FileManager.default.homeDirectoryForCurrentUser.path)/.autobots/relay_ssh.log"
        while relayActive {
            let startedAt = Date()
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            proc.arguments = [
                "-N",
                "-i", sshKey,
                "-o", "ConnectTimeout=10",
                "-o", "ExitOnForwardFailure=yes",
                "-o", "ServerAliveInterval=30",
                "-o", "ServerAliveCountMax=3",
                "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new",
                "-R", "127.0.0.1:\(remotePort):127.0.0.1:\(nativeBridge.port)",
                "-R", "127.0.0.1:\(llamaPort):127.0.0.1:\(llamaPort)",
                "-L", "127.0.0.1:\(self.port):127.0.0.1:\(self.port)",
                "\(vmUser)@\(vmHost)",
            ]
            FileManager.default.createFile(atPath: logPath, contents: nil)
            if let fh = try? FileHandle(forWritingTo: URL(fileURLWithPath: logPath)) {
                proc.standardOutput = fh
                proc.standardError = fh
            }
            do {
                try proc.run()
                self.relayProcess = proc
            } catch {
                DispatchQueue.main.async {
                    self.isReady = false
                    self.statusMessage = "Relay SSH launch failed: \(error.localizedDescription)"
                }
                Thread.sleep(forTimeInterval: 6.0)
                continue
            }

            Thread.sleep(forTimeInterval: 1.0)
            var signaledReady = false
            for _ in 0..<25 {
                if !relayActive || !proc.isRunning { break }
                if checkRelayHealthOnce() {
                    signaledReady = true
                    DispatchQueue.main.async {
                        self.isReady = true
                        self.statusMessage = "Azure Cloud + Mac Relay Online"
                    }
                    break
                }
                Thread.sleep(forTimeInterval: 0.4)
            }
            if !signaledReady && proc.isRunning && relayActive {
                DispatchQueue.main.async {
                    self.statusMessage = "Waiting for Azure VM health over SSH tunnel..."
                }
                while relayActive && proc.isRunning && !signaledReady {
                    Thread.sleep(forTimeInterval: 2.0)
                    if !relayActive || !proc.isRunning { break }
                    if checkRelayHealthOnce() {
                        signaledReady = true
                        DispatchQueue.main.async {
                            self.isReady = true
                            self.statusMessage = "Azure Cloud + Mac Relay Online"
                        }
                        break
                    }
                }
            }
            proc.waitUntilExit()
            self.relayProcess = nil
            if relayActive {
                let errTail = (try? String(contentsOfFile: logPath, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                let elapsed = Date().timeIntervalSince(startedAt)
                let quickFail = elapsed < 5.0 || errTail.contains("Address already in use")
                let waitSecs = quickFail ? 6.0 : 3.0
                DispatchQueue.main.async {
                    self.isReady = false
                    if quickFail && !errTail.isEmpty {
                        self.statusMessage = "Relay SSH error (retrying in \(Int(waitSecs))s):\n\(errTail.suffix(220))"
                    } else {
                        self.statusMessage = "Reconnecting Mac Relay to Azure (\(vmHost))..."
                    }
                }
                Thread.sleep(forTimeInterval: waitSecs)
            }
        }
    }

    func stop() {
        relayActive = false
        if let rproc = relayProcess, rproc.isRunning {
            rproc.terminate()
            rproc.waitUntilExit()
        }
        relayProcess = nil
        if let lproc = relayLlamaProcess, lproc.isRunning {
            lproc.terminate()
            lproc.waitUntilExit()
        }
        relayLlamaProcess = nil
        nativeBridge.stop()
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
