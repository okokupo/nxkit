// Shared local account picker and model for both Mac (dm/mac/Launcher.swift) and iOS (dm/ios/Sources/Launcher.swift).
// Backed directly by the host's durable registry (<DM_SAVE>.users via dm/host/hle_account_users.c):
// users added or renamed here are the same Horizon local users seen by ShowUserSelector / ListAllUsers in-game,
// and the chosen slot is stored in UserDefaults ("account.user", "1".."8", removed for User 1) and passed as DM_USER.
import SwiftUI
#if os(macOS)
import AppKit
#elseif canImport(UIKit)
import UIKit
#endif

@_silgen_name("dm_account_users_reload")
private func dm_account_users_reload() -> UInt32
@_silgen_name("dm_account_add_user")
private func dm_account_add_user(_ nick: UnsafePointer<CChar>?) -> Int32
@_silgen_name("dm_account_set_nickname")
private func dm_account_set_nickname(_ user: Int32, _ nick: UnsafePointer<CChar>?) -> Int32
@_silgen_name("dm_account_nick_valid")
private func dm_account_nick_valid(_ nick: UnsafePointer<CChar>?) -> Int32
@_silgen_name("dm_account_nickname")
private func dm_account_nickname(_ user: Int32, _ out: UnsafeMutablePointer<CChar>?, _ cap: Int)
@_silgen_name("dm_account_custom_nickname")
private func dm_account_custom_nickname(_ user: Int32, _ out: UnsafeMutablePointer<CChar>?, _ cap: Int) -> Int32
@_silgen_name("dm_account_parse_user_env")
private func dm_account_parse_user_env(_ value: UnsafePointer<CChar>?) -> Int32
@_silgen_name("dm_account_save_dir")
private func dm_account_save_dir(_ out: UnsafeMutablePointer<CChar>?, _ cap: Int, _ save: UnsafePointer<CChar>?, _ user: Int32) -> Int32

enum AccountUsers {
    static let prefKey = "account.user"
    static let maxUsers = 8

    struct Entry: Identifiable, Hashable {
        let slot: Int          // 0..7
        let name: String       // effective nickname (DM_NICK on slot 0, else custom, else Player / Player N)
        let customName: String // stored custom nickname, or "" when using default
        var number: Int { slot + 1 }
        var id: Int { slot }
    }

    /// Non-nil when DM_USER is fixed (non-empty) by the launch environment or an env.txt file (takes precedence over account.user).
    static func fixedEnvValue() -> String? {
        guard let raw = getenv("DM_USER"), raw[0] != 0 else { return nil }
        return String(cString: raw)
    }

    static func list() -> (users: [Entry], corrupt: Bool) {
        let mask = dm_account_users_reload()
        if mask == 0 { return ([Entry(slot: 0, name: nickname(slot: 0), customName: "")], true) }
        var out: [Entry] = []
        for slot in 0..<maxUsers where (mask & (1 << slot)) != 0 {
            out.append(Entry(slot: slot, name: nickname(slot: slot), customName: customNickname(slot: slot)))
        }
        return (out, false)
    }

    static func nickname(slot: Int) -> String {
        var buf = [CChar](repeating: 0, count: 64)
        dm_account_nickname(Int32(slot), &buf, buf.count)
        return String(cString: buf)
    }

    static func customNickname(slot: Int) -> String {
        var buf = [CChar](repeating: 0, count: 64)
        _ = dm_account_custom_nickname(Int32(slot), &buf, buf.count)
        return String(cString: buf)
    }

    static func isValidNickname(_ name: String) -> Bool {
        name.withCString { dm_account_nick_valid($0) != 0 }
    }

    /// Effective 0-based preselected user slot (0..7): DM_USER from env/env.txt wins, else account.user preference;
    /// invalid or unregistered slots fall back to User 1 (0).
    static func effectiveSlot(defaults: UserDefaults = .standard) -> Int {
        let mask = dm_account_users_reload()
        guard mask != 0 else { return 0 }
        if let env = getenv("DM_USER") {
            let slot = Int(dm_account_parse_user_env(env))
            return (slot >= 0 && (mask & (1 << slot)) != 0) ? slot : 0
        }
        if let saved = defaults.string(forKey: prefKey) {
            let slot = Int(saved.withCString { dm_account_parse_user_env($0) })
            return (slot >= 0 && (mask & (1 << slot)) != 0) ? slot : 0
        }
        return 0
    }

    static func select(_ slot: Int, defaults: UserDefaults = .standard) {
        if slot <= 0 { defaults.removeObject(forKey: prefKey) }
        else { defaults.set("\(slot + 1)", forKey: prefKey) }
    }

    /// Applies the resolved user slot to DM_USER in the current process if not already set in the environment.
    @discardableResult
    static func applyToEnv(defaults: UserDefaults = .standard) -> Int {
        let slot = effectiveSlot(defaults: defaults)
        if getenv("DM_USER") == nil {
            if slot > 0 {
                setenv("DM_USER", "\(slot + 1)", 0)
                fputs("launcher: user \(slot + 1) (\(nickname(slot: slot)))\n", stderr)
            }
        }
        return slot
    }

    /// Committed save directory for `slot` derived from DM_SAVE (<DM_SAVE> for slot 0, <DM_SAVE>_userN for slots 1..7).
    static func saveDir(slot: Int) -> String? {
        guard let save = getenv("DM_SAVE") else { return nil }
        var buf = [CChar](repeating: 0, count: 1024)
        guard dm_account_save_dir(&buf, buf.count, save, Int32(slot)) == 0 else { return nil }
        return String(cString: buf)
    }

    static func addUser(name: String?) -> Int? {
        let trimmed = name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let slot: Int32 = trimmed.isEmpty
            ? dm_account_add_user(nil)
            : trimmed.withCString { dm_account_add_user($0) }
        return slot >= 0 ? Int(slot) : nil
    }

    static func rename(slot: Int, name: String?) -> Bool {
        let trimmed = name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let rc: Int32 = trimmed.isEmpty
            ? dm_account_set_nickname(Int32(slot), nil)
            : trimmed.withCString { dm_account_set_nickname(Int32(slot), $0) }
        return rc == 0
    }

    static func displayLabel(_ entry: Entry, among all: [Entry]) -> String {
        let duplicate = all.contains { $0.slot != entry.slot && $0.name == entry.name }
        return duplicate ? "\(entry.name)（用户 \(entry.number)）" : entry.name
    }
}

/// Switch-style User row shared by the Mac settings window and the iOS launcher.
struct AccountUserRow: View {
    var checking = false
    @State private var users: [AccountUsers.Entry] = []
    @State private var corrupt = false
    @State private var selectedSlot = 0
    private let fixedEnv = AccountUsers.fixedEnvValue()

    #if !os(macOS)
    @State private var showingAdd = false
    @State private var showingRename = false
    @State private var nameInput = ""
    @State private var errorNote = ""
    #endif

    private var activeEntry: AccountUsers.Entry {
        users.first { $0.slot == selectedSlot } ?? AccountUsers.Entry(slot: 0, name: AccountUsers.nickname(slot: 0), customName: "")
    }

    private var activeLabel: String {
        AccountUsers.displayLabel(activeEntry, among: users)
    }

    var body: some View {
        HStack(spacing: 12) {
            RowLabel(icon: "person.crop.circle", changed: fixedEnv == nil && selectedSlot > 0, changedHelp: "已选择非默认用户") {
                HStack(spacing: 6) {
                    Text("用户").opacity(fixedEnv == nil ? 1 : 0.5)
                    InfoButton(
                        title: "用户",
                        text: "选择游戏启动时由谁来玩。每个用户有各自的账户存档和云同步；带游戏内用户选择器的游戏会看到全部用户。"
                    )
                }
                if fixedEnv != nil {
                    #if os(macOS)
                    Text("在启动时或由 env 文件设定（用户 \(selectedSlot + 1)）").font(.footnote).foregroundStyle(.secondary)
                    #else
                    Text("已在 env.txt 中设定（用户 \(selectedSlot + 1)）").font(.footnote).foregroundStyle(.secondary)
                    #endif
                } else if corrupt {
                    Text("无法读取用户列表；使用用户 1。").font(.footnote).foregroundStyle(.secondary)
                } else if selectedSlot > 0 || users.count > 1 {
                    Text("第 \(selectedSlot + 1) 个用户（共 \(users.count) 个）").font(.footnote).foregroundStyle(.secondary)
                }
                #if !os(macOS)
                if !errorNote.isEmpty {
                    Text(errorNote).font(.footnote).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                #endif
            }
            Spacer(minLength: 8)
            Menu {
                ForEach(users) { u in
                    Button {
                        AccountUsers.select(u.slot)
                        selectedSlot = u.slot
                    } label: {
                        if u.slot == selectedSlot {
                            Label(AccountUsers.displayLabel(u, among: users), systemImage: "checkmark")
                        } else {
                            Text(AccountUsers.displayLabel(u, among: users))
                        }
                    }
                }
                if !corrupt {
                    Divider()
                    if users.count < AccountUsers.maxUsers {
                        Button("添加用户…", action: beginAdd)
                    }
                    Button("重命名…", action: beginRename)
                }
                #if os(macOS)
                if let dir = AccountUsers.saveDir(slot: selectedSlot) {
                    Divider()
                    Button("在访达中显示存档") { showSaveInFinder(dir) }
                }
                #endif
            } label: {
                Text(activeLabel)
            }
            .fixedSize()
            .disabled(fixedEnv != nil || checking)
        }
        .onAppear(perform: reload)
        #if os(macOS)
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in reload() }
        #else
        .alert("添加用户", isPresented: $showingAdd) {
            TextField("昵称（可不填）", text: $nameInput)
            Button("添加", action: commitAddIOS)
            Button("取消", role: .cancel) {}
        } message: {
            Text("最多 32 个 UTF-8 字节。留空则为 Player \(nextFreeNumber())。")
        }
        .alert("重命名用户 \(selectedSlot + 1)", isPresented: $showingRename) {
            TextField("昵称（留空用默认）", text: $nameInput)
            Button("保存", action: commitRenameIOS)
            Button("取消", role: .cancel) {}
        } message: {
            Text(renamePromptText())
        }
        #endif
    }

    private func reload() {
        let state = AccountUsers.list()
        users = state.users
        corrupt = state.corrupt
        selectedSlot = AccountUsers.effectiveSlot()
    }

    private func nextFreeNumber() -> Int {
        let taken = Set(users.map(\.slot))
        for i in 1..<AccountUsers.maxUsers where !taken.contains(i) { return i + 1 }
        return AccountUsers.maxUsers
    }

    private func renamePromptText() -> String {
        let base = "最多 32 个 UTF-8 字节。留空则为 \(selectedSlot == 0 ? "Player" : "Player \(selectedSlot + 1)")。"
        if selectedSlot == 0, let nick = getenv("DM_NICK"), nick[0] != 0 {
            return base + " 环境里的 DM_NICK 当前覆盖了用户 1 的昵称。"
        }
        return base
    }

    #if os(macOS)
    private func beginAdd() {
        let alert = NSAlert()
        alert.messageText = "添加用户"
        alert.informativeText = "可选昵称（最多 32 个 UTF-8 字节）。留空则为 Player \(nextFreeNumber())。"
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 240, height: 24))
        field.placeholderString = "Player \(nextFreeNumber())"
        alert.accessoryView = field
        alert.addButton(withTitle: "添加")
        alert.addButton(withTitle: "取消")
        alert.window.initialFirstResponder = field
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let trimmed = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty && !AccountUsers.isValidNickname(trimmed) {
            showMacError(title: "昵称无效", text: "昵称必须是 1 到 32 个 UTF-8 字节，且不含控制字符。")
            return
        }
        guard let slot = AccountUsers.addUser(name: trimmed.isEmpty ? nil : trimmed) else {
            showMacError(title: "无法添加用户", text: "无法保存用户列表。")
            return
        }
        AccountUsers.select(slot)
        reload()
    }

    private func beginRename() {
        let entry = activeEntry
        let alert = NSAlert()
        alert.messageText = "重命名用户 \(entry.number)"
        alert.informativeText = renamePromptText()
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 240, height: 24))
        field.stringValue = entry.customName
        field.placeholderString = entry.slot == 0 ? "Player" : "Player \(entry.number)"
        alert.accessoryView = field
        alert.addButton(withTitle: "保存")
        alert.addButton(withTitle: "取消")
        alert.window.initialFirstResponder = field
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let trimmed = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty && !AccountUsers.isValidNickname(trimmed) {
            showMacError(title: "昵称无效", text: "昵称必须是 1 到 32 个 UTF-8 字节，且不含控制字符。")
            return
        }
        guard AccountUsers.rename(slot: entry.slot, name: trimmed.isEmpty ? nil : trimmed) else {
            showMacError(title: "无法重命名用户", text: "无法保存用户列表。")
            return
        }
        reload()
    }

    private func showMacError(title: String, text: String) {
        let a = NSAlert()
        a.messageText = title
        a.informativeText = text
        a.runModal()
    }

    private func showSaveInFinder(_ dir: String) {
        let url = URL(fileURLWithPath: dir)
        if FileManager.default.fileExists(atPath: dir) {
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else {
            NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: url.deletingLastPathComponent().path)
        }
    }
    #else
    private func beginAdd() {
        errorNote = ""
        nameInput = ""
        showingAdd = true
    }

    private func beginRename() {
        errorNote = ""
        nameInput = activeEntry.customName
        showingRename = true
    }

    private func commitAddIOS() {
        let trimmed = nameInput.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty && !AccountUsers.isValidNickname(trimmed) {
            errorNote = "昵称必须是 1 到 32 个 UTF-8 字节，且不含控制字符。"
            return
        }
        guard let slot = AccountUsers.addUser(name: trimmed.isEmpty ? nil : trimmed) else {
            errorNote = "无法保存用户。"
            return
        }
        AccountUsers.select(slot)
        reload()
    }

    private func commitRenameIOS() {
        let trimmed = nameInput.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty && !AccountUsers.isValidNickname(trimmed) {
            errorNote = "昵称必须是 1 到 32 个 UTF-8 字节，且不含控制字符。"
            return
        }
        guard AccountUsers.rename(slot: selectedSlot, name: trimmed.isEmpty ? nil : trimmed) else {
            errorNote = "无法保存昵称。"
            return
        }
        reload()
    }
    #endif
}
