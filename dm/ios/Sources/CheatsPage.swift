// The in-game menu's cheats page (GameMenu.swift presents it from the gear menu's 金手指 row): the Atmosphère .txt cheat file of the running build (dm/host/hle_cheats.c), with the
// Mac window's Cheats menu and panel's rows, rules and calls (front_mac.m): a header with the build and its counts, the master switch, 全选 / 全不选 (the plain cheats only), one row
// per cheat and 重新读取 (dm_cheats_reload: a file put into the folder while the game runs, by a mod manager or by the player, needs no relaunch). Every change goes through the
// engine's own calls, so <build ID>.enabled and the master flag are written as the Mac menu writes them and the next frame applies the cheat; the page reads the engine's state when
// it is built and once a second while it is open (a cheat the VM turns off at run time shows its reason then). In the in-game menu only, never on the start screen's settings.
// The texts are Chinese, as this branch's launcher is
import SwiftUI
import Combine

// DM_CHEAT_* of dm.h, the flags dm_cheat_flags_at returns: an unnamed enum in dm.h, which the bridging header does not bring into Swift, so the values are repeated here
private let kPairOn: Int32 = 8, kPairOff: Int32 = 16, kOnce: Int32 = 32, kSectionStart: Int32 = 2, kSectionEnd: Int32 = 4

// An engine string (a pointer into the engine's state, copied at once); "" for none
func engineText(_ s: UnsafePointer<CChar>?) -> String { s.map { String(cString: $0) } ?? "" }

// The first number in a text ("malformed line 12", "no effect: 3 accesses…"), "" when there is none
private func firstNumber(_ s: String) -> String { String(s.drop { !$0.isNumber }.prefix { $0.isNumber }) }

// The reason the engine gives an entry it does not run, or its note on a running one (dm_cheat_why_at: " (unsupported opcode FFF)", " (truncated)", " (off: code writes …)",
// " (no effect: 3 accesses out of mapped memory)"), in Chinese. The engine's own words stay where they carry something this page does not translate (an address, a line of the file)
private func reasonText(_ why: String) -> String {
    let w = why.trimmingCharacters(in: .whitespaces)
    guard w.hasPrefix("("), w.hasSuffix(")") else { return why }
    let inner = String(w.dropFirst().dropLast())
    let n = firstNumber(inner)
    if inner.hasPrefix("unsupported opcode ") { return "不支持的指令 \(inner.dropFirst("unsupported opcode ".count))，无法运行" }
    if inner == "truncated" { return "代码被截断（指令不完整），无法运行" }
    if inner == "width" { return "数据宽度不支持，无法运行" }
    if inner == "condition" { return "比较条件不支持，无法运行" }
    if inner == "operand" { return "操作数类型不支持，无法运行" }
    if inner == "arithmetic" { return "运算类型不支持，无法运行" }
    if inner.hasPrefix("malformed line ") { return "文件第 \(n) 行格式错误，无法运行" }
    if inner.hasPrefix("no code words: line ") { return "没有代码（第 \(n) 行不是代码），无法运行" }
    if inner.hasPrefix("off: code writes are not possible on the iPhone") { return "改指令类：iPhone 和 iPad 上不生效（代码页受签名保护）" }
    if inner.hasPrefix("off: over "), inner.hasSuffix("runaway loop") { return "运行中已关闭：循环停不下来" }
    if inner.hasPrefix("off: write at main+") { return "运行中已关闭：写入位置超出了游戏镜像" }
    if inner.hasPrefix("off: writes main+") { return "运行中已关闭：写入的位置是移植时改动过的指令" }
    if inner.hasPrefix("off: ") { return "运行中已关闭：" + String(inner.dropFirst("off: ".count)) }
    if inner.hasPrefix("no effect: ") {
        let times = n.isEmpty ? "有" : n + " 次"
        return "还没生效：\(times)访问的地址尚未载入，引擎每一帧都会重试"
    }
    return why
}

// One row of the page, copied from the engine while the page is built
private struct CheatRow: Identifiable {
    let index: Int32      // the entry's place in the engine's list: what every engine call takes
    let name: String      // its name; the on half of an on / off pair without its "on"
    let section: String   // the section it lies in ("" none)
    let titled: Bool      // the first row of its section: the section's name is written above it
    let on: Bool          // the switch: a plain cheat's own state, a master's always on
    let kind: Int32       // dm_cheat_kind_at: 0 plain, 1 master, 2 disabled (it cannot be turned on), 3 a label
    let detail: String    // the line under the name: why a disabled row cannot run, the engine's note on a running one, "" none
    let once: Bool        // a "set" cheat: opened, it runs one pass and is off again
    var id: Int32 { index }
}

// What the page shows, read from the engine in one pass on the main thread (as the Mac panel reads it)
private struct CheatsModel {
    var dir = "", build = "", version = "", found = false, master = false
    var others: [String] = [], rows: [CheatRow] = []

    init() { load() }

    mutating func load() {
        dir = engineText(dm_cheats_dir_path()); build = engineText(dm_cheats_build()); version = engineText(dm_cheats_version())
        found = dm_cheats_found() != 0
        master = dm_cheats_master() != 0
        others = (0..<dm_cheats_nothers()).map { engineText(dm_cheats_other($0)) }
        rows = []
        var lastSection = ""
        for i in 0..<dm_cheats_ncheats() {
            let flags = dm_cheat_flags_at(i)
            // The off half of a pair has no row (its on half is the switch), nor has a section marker (its section names the rows under it), as on the Mac (front_mac.m cheat_has_row)
            if flags & (kPairOff | kSectionStart | kSectionEnd) != 0 { continue }
            let kind = dm_cheat_kind_at(i)
            var name = engineText(dm_cheat_name_at(i))
            if flags & kPairOn != 0, let r = name.range(of: Self.onSuffix, options: [.regularExpression, .caseInsensitive]) {
                let base = String(name[..<r.lowerBound])
                if !base.isEmpty { name = base }
            }
            let section = engineText(dm_cheat_section_at(i))
            let why = reasonText(engineText(dm_cheat_why_at(i)))
            rows.append(CheatRow(index: i, name: name, section: section, titled: !section.isEmpty && section != lastSection, on: dm_cheat_on_at(i) != 0,
                                 kind: kind, detail: kind == 2 ? (why.isEmpty ? "无法运行" : why) : why, once: flags & kOnce != 0))
            lastSection = section
        }
    }

    // The on half of a pair loses its "on", as the Mac's row does (front_mac.m cheat_display_name)
    private static let onSuffix = "(\\s*[-:_]\\s*|\\s+|\\s*[(\\[]\\s*)on\\s*[)\\]]?\\s*$"

    // The header's counts, as the Mac panel counts them: the cheats that are not master codes, those of them that are on, the master codes apart
    var count: Int { rows.filter { $0.kind == 0 || $0.kind == 2 }.count }
    var onCount: Int { rows.filter { $0.kind == 0 && $0.on }.count }
    var masterCount: Int { rows.filter { $0.kind == 1 }.count }
    // The cheats 全选 / 全不选 flip: the plain ones, never a "set" cheat (opening it would run it), as front_mac.m setPlainCheatsOn
    var switchable: [CheatRow] { rows.filter { $0.kind == 0 && !$0.once } }
    var canSelectAll: Bool { master && switchable.contains { !$0.on } }
    var canDeselectAll: Bool { master && switchable.contains { $0.on } }

    // The folder as the player sees it: relative to the app's Documents (the engine reads it relative to the working directory, which main.m makes Documents)
    var folder: String { dir.hasPrefix("/") ? dir : "Documents/" + dir }
    var stateFile: String { folder + "/" + build + ".enabled" }
    // The first block's lines: the build and its counts, then what is wrong when nothing can be switched
    var title: String { version.isEmpty ? "当前版本：\(build)" : "当前版本：\(version)（\(build)）" }
    var counts: String {
        var s = "共 \(count) 条，已开启 \(onCount) 条"
        if masterCount > 0 { s += "，另有主码 \(masterCount) 条（始终运行）" }
        return s
    }
    var hint: String {
        if build.isEmpty { return "还没有读到游戏版本，进入游戏后再打开这一页。" }
        if !found {
            var s = "没有这个版本的金手指文件。把金手指文件命名为 \(build).txt，放进 App 的 \(folder) 文件夹（没有就新建一个），再点「重新读取」。"
            if !others.isEmpty { s += "\n\n文件夹里有其他版本的文件（与当前版本不匹配，不会加载）：\(others.joined(separator: "、"))" }
            return s
        }
        if !master { return "总开关是关的：现在没有任何金手指在运行。" }
        return ""
    }
}

struct CheatsPageView: View {
    @State private var model = CheatsModel()
    @Environment(\.dismiss) private var dismiss
    // The page follows the engine while it is open: a "set" cheat that ran, a cheat the VM turned off, a change to <build ID>.enabled or to the master flag made from outside
    private let tick = Timer.publish(every: 1, on: .main, in: .common).autoconnect()

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.title)
                    Text(model.counts).font(.footnote).foregroundStyle(.secondary)
                }
                if !model.hint.isEmpty {
                    Text(model.hint).font(.footnote).foregroundStyle(.secondary)
                }
                Toggle("金手指总开关", isOn: Binding(get: { model.master }, set: { _ in
                    dm_cheats_master_set(dm_cheats_master() != 0 ? 0 : 1)
                    model.load()
                }))
                .disabled(!model.found)
                HStack {
                    Button("全选") { setPlain(true) }.disabled(!model.canSelectAll)
                    Spacer()
                    Button("全不选") { setPlain(false) }.disabled(!model.canDeselectAll)
                    Spacer()
                    Button("重新读取") { dm_cheats_reload(); model.load() }
                }
            }
            Section {
                ForEach(model.rows) { row in
                    if row.titled { Text(row.section).font(.footnote).foregroundStyle(.secondary) }
                    cheatRow(row)
                }
            }
            Section {
                Text("iPhone 和 iPad 上只支持修改数值的金手指，修改游戏指令的金手指不生效。").font(.footnote).foregroundStyle(.secondary)
                Text("开关状态保存在 \(model.stateFile)，下次启动沿用。用模组管理器（如 ModHub）导入金手指后，点「重新读取」即可，不用重启游戏。").font(.footnote).foregroundStyle(.secondary)
            }
        }
        .navigationTitle("金手指").navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("完成") { dismiss() } } }
        .onReceive(tick) { _ in model.load() }
    }

    // 全选 / 全不选: flip every plain cheat that is not a "set" cheat and not already in the wanted state, one dm_cheat_toggle each (as the Mac panel does it: each rewrites
    // <build ID>.enabled once), then one refresh
    private func setPlain(_ on: Bool) {
        for row in model.switchable where row.on != on { dm_cheat_toggle(row.index) }
        model.load()
    }

    // One entry: a plain cheat is a switch (opening a "set" cheat runs it once), a master code is always on and has none, a disabled row shows why and has none, a label is text
    @ViewBuilder private func cheatRow(_ row: CheatRow) -> some View {
        if row.kind == 0 {
            Toggle(isOn: Binding(get: { row.on }, set: { _ in
                dm_cheat_toggle(row.index)
                model.load()
            })) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(row.name)
                    if !row.detail.isEmpty { Text(row.detail).font(.footnote).foregroundStyle(.secondary) }
                    if row.once { Text("一次性：打开后执行一遍，然后自动关闭").font(.footnote).foregroundStyle(.secondary) }
                }
            }
        } else if row.kind == 1 {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(row.name)
                    if !row.detail.isEmpty { Text(row.detail).font(.footnote).foregroundStyle(.secondary) }
                }
                Spacer()
                Text("常开").foregroundStyle(.secondary)
            }
        } else if row.kind == 2 {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(row.name)
                    Text(row.detail).font(.footnote).foregroundStyle(.secondary)
                }
                Spacer()
                Toggle("不可用", isOn: .constant(false)).disabled(true)
            }
        } else {
            Text(row.name).font(.footnote).foregroundStyle(.secondary)
        }
    }
}
