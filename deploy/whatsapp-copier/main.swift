// Watson WhatsApp Copier: the only program with Full Disk Access for Watson.
//
// It does one thing: when WhatsApp Desktop's message database has changed, it
// makes a consistent read-only snapshot of it (SQLite backup API) into Watson's
// data folder, data/whatsapp/ChatStorage.sqlite, where Watson reads it. It takes
// no input, opens WhatsApp's file read-only, writes only inside data/whatsapp/,
// and has no network code. launchd runs it hourly
// (com.watson.whatsapp-copier, deploy/install-whatsapp-copier.sh).
import Foundation
import SQLite3

let home = FileManager.default.homeDirectoryForCurrentUser.path
let source = home + "/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/ChatStorage.sqlite"
// <watson>/Watson WhatsApp Copier.app/Contents/MacOS/<exe> -> <watson>/data/whatsapp
let exe = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
let root = exe.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent()
let outDir = root.appendingPathComponent("data/whatsapp")
let dest = outDir.appendingPathComponent("ChatStorage.sqlite").path
let stampFile = outDir.appendingPathComponent("source-stamp").path
let statusFile = outDir.appendingPathComponent("status.json").path

func status(_ ok: Bool, _ message: String) {
    let iso = ISO8601DateFormatter().string(from: Date())
    let body: [String: Any] = ok ? ["ok": true, "copied_at": iso] : ["ok": false, "error": message, "at": iso]
    if let data = try? JSONSerialization.data(withJSONObject: body) {
        FileManager.default.createFile(atPath: statusFile, contents: data)
    }
}

func stamp() -> String {
    [source, source + "-wal"].map { path -> String in
        guard let a = try? FileManager.default.attributesOfItem(atPath: path) else { return "-" }
        let m = (a[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
        return "\(m):\((a[.size] as? NSNumber)?.intValue ?? 0)"
    }.joined(separator: "|")
}

try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
guard FileManager.default.fileExists(atPath: source) else {
    status(false, "WhatsApp Desktop's data isn't on this Mac")
    exit(1)
}
let now = stamp()
if FileManager.default.fileExists(atPath: dest),
   let last = try? String(contentsOfFile: stampFile, encoding: .utf8), last == now {
    exit(0)  // nothing changed since the last copy
}

var src: OpaquePointer?
var dst: OpaquePointer?
let tmp = dest + ".tmp"
try? FileManager.default.removeItem(atPath: tmp)
guard sqlite3_open_v2("file:" + source + "?mode=ro", &src, SQLITE_OPEN_READONLY | SQLITE_OPEN_URI, nil) == SQLITE_OK else {
    status(false, "can't open WhatsApp's database (Full Disk Access for Watson WhatsApp Copier?): "
                  + String(cString: sqlite3_errmsg(src)))
    exit(1)
}
sqlite3_busy_timeout(src, 10000)
guard sqlite3_open(tmp, &dst) == SQLITE_OK, let backup = sqlite3_backup_init(dst, "main", src, "main") else {
    status(false, "can't start the copy: " + String(cString: sqlite3_errmsg(dst ?? src)))
    exit(1)
}
let rc = sqlite3_backup_step(backup, -1)
sqlite3_backup_finish(backup)
sqlite3_close(src)
guard rc == SQLITE_DONE else {
    status(false, "copy failed: " + String(cString: sqlite3_errstr(rc)))
    sqlite3_close(dst)
    exit(1)
}
// A plain single file, so Watson can open it read-only without WAL side files.
sqlite3_exec(dst, "PRAGMA journal_mode=DELETE", nil, nil, nil)
sqlite3_close(dst)
guard rename(tmp, dest) == 0 else {
    status(false, "can't replace the snapshot")
    exit(1)
}
try? now.write(toFile: stampFile, atomically: true, encoding: .utf8)
status(true, "")
