// FridayKey: system-wide F5 toggle for FRIDAY (runs as LaunchAgent com.friday.key).
//
// - On Apple-silicon MacBooks the top-row F5 is the Dictation (mic) key. At start-up this helper
//   remaps it to a real F5 with hidutil (user-level, no sudo; re-applied on every login).
// - F5 is registered with Carbon RegisterEventHotKey (no Accessibility/Input Monitoring needed).
// - On F5: FRIDAY running -> UDP "toggle" to 127.0.0.1:47475 (wake / close).
//          FRIDAY off     -> launch Friday.app.
// Build: hud/build_key.sh
import Carbon.HIToolbox
import Cocoa

let project = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : NSHomeDirectory() + "/mini-jarvis"
var lastPress = Date.distantPast
var lastLaunch = Date.distantPast

func log(_ s: String) {
    FileHandle.standardError.write("\(Date()) FridayKey: \(s)\n".data(using: .utf8)!)
}

func run(_ path: String, _ args: [String]) -> (Int32, String) {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: path)
    p.arguments = args
    let pipe = Pipe()
    p.standardOutput = pipe
    p.standardError = pipe
    do { try p.run() } catch { return (-1, "\(error)") }
    p.waitUntilExit()
    let out = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
    return (p.terminationStatus, out)
}

func remapDictationKey() {
    // 0xC000000CF = Consumer page 0x0C, usage 0xCF (Dictation / Voice Command)  ->  0x70000003E = F5
    let map = "{\"UserKeyMapping\":[{\"HIDKeyboardModifierMappingSrc\":0xC000000CF,\"HIDKeyboardModifierMappingDst\":0x70000003E}]}"
    let (code, out) = run("/usr/bin/hidutil", ["property", "--set", map])
    log("hidutil remap dictation->F5 rc=\(code) \(out.prefix(120))")
}

func fridayRunning() -> Bool {
    guard let s = try? String(contentsOfFile: project + "/jarvis.pid", encoding: .utf8),
          let pid = Int32(s.trimmingCharacters(in: .whitespacesAndNewlines)) else { return false }
    return kill(pid, 0) == 0
}

func sendToggle() {
    let fd = socket(AF_INET, SOCK_DGRAM, 0)
    guard fd >= 0 else { return }
    defer { close(fd) }
    var addr = sockaddr_in()
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = in_port_t(47475).bigEndian
    addr.sin_addr.s_addr = inet_addr("127.0.0.1")
    let msg = Array("toggle".utf8)
    _ = withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            sendto(fd, msg, msg.count, 0, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
        }
    }
}

func onF5() {
    let now = Date()
    if now.timeIntervalSince(lastPress) < 0.35 { return }  // key repeat / double tap
    lastPress = now
    if fridayRunning() {
        sendToggle()
    } else if now.timeIntervalSince(lastLaunch) > 20 {  // FRIDAY needs ~10 s to boot; don't stack launches
        lastLaunch = now
        log("FRIDAY is off -> launching Friday.app")
        _ = run("/usr/bin/open", [project + "/Friday.app"])
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    var hotKeyRef: EventHotKeyRef?

    func applicationDidFinishLaunching(_ note: Notification) {
        remapDictationKey()
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, _ in
            DispatchQueue.main.async { onF5() }
            return noErr
        }, 1, &spec, nil, nil)
        let id = EventHotKeyID(signature: OSType(0x46524459), id: 1)  // 'FRDY'
        let status = RegisterEventHotKey(UInt32(kVK_F5), 0, id, GetApplicationEventTarget(), 0, &hotKeyRef)
        log("F5 hotkey registered status=\(status)")
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.prohibited)
app.run()
