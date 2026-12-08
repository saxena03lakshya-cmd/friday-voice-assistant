// FRIDAY HUD: transparent, click-through, always-on-top overlay hosting hud/index.html.
// Receives JSON state messages on UDP 127.0.0.1:47474 from the Python assistant.
// Build: see hud/build.sh.  Flags: --position bottom-right|center, --export-icon <png>, --screenshot <state> <png>
import Cocoa
import Network
import WebKit

final class HUDPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    var panel: HUDPanel!
    var web: WKWebView!
    var listener: NWListener?
    var args = CommandLine.arguments
    let size = NSSize(width: 360, height: 420)

    func arg(_ name: String, _ offset: Int = 1) -> String? {
        guard let i = args.firstIndex(of: name), i + offset < args.count else { return nil }
        return args[i + offset]
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        let exporting = arg("--export-icon") != nil || arg("--screenshot") != nil
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        var origin = NSPoint(x: screen.maxX - size.width - 24, y: screen.minY + 24)
        if arg("--position") == "center" || exporting {
            origin = NSPoint(x: screen.midX - size.width / 2, y: screen.midY - size.height / 2)
        }
        var frameSize = size
        if arg("--export-icon") != nil { frameSize = NSSize(width: 360, height: 360) }

        panel = HUDPanel(contentRect: NSRect(origin: origin, size: frameSize),
                         styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.level = .statusBar
        panel.ignoresMouseEvents = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]

        let cfg = WKWebViewConfiguration()
        web = WKWebView(frame: NSRect(origin: .zero, size: frameSize), configuration: cfg)
        web.setValue(false, forKey: "drawsBackground")
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        panel.contentView = web

        let html = Bundle.main.url(forResource: "index", withExtension: "html")
            ?? URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent()
                .appendingPathComponent("../Resources/index.html").standardizedFileURL
        web.loadFileURL(html, allowingReadAccessTo: html.deletingLastPathComponent())
        panel.orderFrontRegardless()
        if !exporting { startUDP() }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if let out = arg("--export-icon") {
            run("hud({state:'icon'})")
            snapshot(after: 0.6, to: out, width: 1024)
        } else if let state = arg("--screenshot"), let out = arg("--screenshot", 2) {
            let text = state == "speaking" ? "Opening Chrome." : (state == "thinking" ? "Friday, open Chrome" : "Listening…")
            run("hud({state:'\(state)', text:'\(text)', level:0.65})")
            snapshot(after: 0.9, to: out, width: 720)
        }
    }

    func run(_ js: String) { web.evaluateJavaScript(js, completionHandler: nil) }

    func snapshot(after delay: Double, to path: String, width: CGFloat) {
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
            let conf = WKSnapshotConfiguration()
            conf.snapshotWidth = NSNumber(value: Double(width) / Double(NSScreen.main?.backingScaleFactor ?? 2))
            self.web.takeSnapshot(with: conf) { image, _ in
                if let img = image, let tiff = img.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
                   let png = rep.representation(using: .png, properties: [:]) {
                    try? png.write(to: URL(fileURLWithPath: path))
                }
                NSApp.terminate(nil)
            }
        }
    }

    func startUDP() {
        let params = NWParameters.udp
        params.requiredLocalEndpoint = NWEndpoint.hostPort(host: "127.0.0.1", port: 47474)
        params.allowLocalEndpointReuse = true
        guard let l = try? NWListener(using: params) else { return }
        listener = l
        l.newConnectionHandler = { [weak self] conn in
            conn.start(queue: .main)
            self?.receive(conn)
        }
        l.start(queue: .main)
    }

    func receive(_ conn: NWConnection) {
        conn.receiveMessage { [weak self] data, _, _, error in
            guard let self else { return }
            if let d = data, let s = String(data: d, encoding: .utf8),
               (try? JSONSerialization.jsonObject(with: d)) is [String: Any] {
                self.run("window.hud && hud(\(s))")
                if s.contains("\"shutdown\"") {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.95) { NSApp.terminate(nil) }
                }
            }
            if error == nil { self.receive(conn) }
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
