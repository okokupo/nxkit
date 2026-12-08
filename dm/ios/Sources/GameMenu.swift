// The in-game menu, opened by the gamepad's menu button (DmGamepad.m): the controller layout, then the settings-screen settings the running game takes at once
// (front_ios.m dm_setting_live), grouped as on the settings screen but without its headings, in the gear menu's own block order (控制, Pro 手柄 2, then the rest: gameMenuItems), one row each, so the menu stays short over the game (its text size is fixed: front_ios.m
// startGame). A pick is saved as Play saves it (LauncherModel.choose), so the settings screen shows it at the next start; a setting an env file fixes is shown, not changed. Settings
// that need the next start (language, pipelines, the frame rate and so on), and ranges without live support, stay on the settings screen, which the menu's title points to.
import SwiftUI
import UIKit

var gameMenuModel: LauncherModel?   // the settings screen's model (Launcher.swift); nil in an app without one: the menu has the layout only

// Front ends supply DM_GAME_MENU_TEXT in this order. Keep each position stable for older front ends.
enum GameMenuText: Int, CaseIterable {
    case moreSettings, controllerLayout, tap, fixedSetting, screenshot

    var english: String {
        switch self {
        case .moreSettings: return "More settings on the start screen"
        case .controllerLayout: return "Controller layout"
        case .tap: return "Tap"
        case .fixedSetting: return "Set in env.txt"
        case .screenshot: return "Take Screenshot"
        }
    }

    // This branch's own labels: its launcher and its settings rows are in Chinese (38184a2f had the first three as literals here; "Set in env.txt" was English there too)
    var own: String {
        switch self {
        case .moreSettings: return "更多设置在启动页"
        case .controllerLayout: return "按键布局"
        case .tap: return "点按"
        case .fixedSetting: return "Set in env.txt"
        case .screenshot: return "截图"
        }
    }

    // fallback: the text for a line the payload lacks or leaves blank; nil is the English one (the upstream tests rely on it)
    static func line(_ label: GameMenuText, in payload: String?, fallback: String? = nil) -> String {
        let lines = (payload ?? "").replacingOccurrences(of: "\\n", with: "\n").components(separatedBy: "\n")
        let fallbackText = fallback ?? label.english
        guard label.rawValue < lines.count else { return fallbackText }
        let text = lines[label.rawValue].trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? fallbackText : text
    }

    var text: String { Self.line(self, in: getenv("DM_GAME_MENU_TEXT").flatMap { String(validatingCString: $0) }, fallback: own) }
}

@_cdecl("dm_game_menu")
public func dmGameMenu() -> UnsafeMutableRawPointer {
    let title = gameMenuModel != nil ? GameMenuText.moreSettings.text : ""
    let menu = UIMenu(title: title, children: [UIDeferredMenuElement.uncached { done in done(gameMenuItems()) }])   // built each time it opens, so it shows the current choices
    return Unmanaged.passRetained(menu).toOpaque()
}

private func gameMenuItems() -> [UIMenuElement] {
    let names = ["2D", "3D", GameMenuText.tap.text]
    let layouts = (0..<3).filter { dm_pad_layout_offered(Int32($0)) }.map { l in
        UIAction(title: names[l], state: dm_pad_layout() == l ? .on : .off) { _ in dm_pad_layout_set(Int32(l)) }
    }
    let layout = UIMenu(title: GameMenuText.controllerLayout.text, options: .singleSelection, children: layouts)   // a choice's value shows in its submenu: a subtitle would make each row two lines
    var items: [UIMenuElement] = []
    var placed = false
    if let m = gameMenuModel {
        // Pro 2 group: the settings screen groups the Switch 2 / Pro 2 rows in their own block (Pro Controller 2); in the menu the two combo rows (a back button's key sequence) stand in that block,
        // each right after its paddle's single-key row, and 按键布局 stays the first row of the general Controls block, as in run20. A list without that block (an older app's) keeps run20's order:
        // layout, combos, pad rows
        let pro2First: String? = m.sections.first { isPro2(m, $0) }
        // Block order (2026-12-07, Chen: the gear menu's order looked messy): top down 控制 (the general Controls block, 按键布局 its first row), Pro 手柄 2 (the back paddles), then the
        // other blocks as the settings list has them (游戏, 性能): what a player reaches for mid-game is on top. The sections are by title (LauncherModel.sections), so a title the list
        // uses twice is one block: 局域网联机 (控制 in the list, after the Pro 2 rows) is the one Controls block's last row. A Pro 2 block is a Controls block by its rows too
        // (isControls), so the first line leaves it out
        var order: [String] = m.sections.filter { isControls(m, $0) && $0 != pro2First }
        if let p = pro2First { order.append(p) }
        for section in m.sections where section != pro2First && !isControls(m, section) { order.append(section) }
        for section in order {
            let controls = isControls(m, section), pro2 = (section == pro2First)
            // run20: the Controls block takes 按键布局 back as its first row (the block is found by isControls, by what it holds), and, in a list without the Pro 2 block, the two combo rows stand right after it: r19 put its
            // combos row in before the paddle rows, at the end of a block that is long on iOS 26 — whether the system cuts a long inline block short is unverified, the top is the sure place
            var rows: [UIMenuElement] = []
            if controls && !placed { rows = [layout]; if pro2First == nil { rows += comboEntryRows(m) }; placed = true }
            // The Pro 2 block's combo rows, left first, each placed right after its paddle's single-key row (DM_SW2_GL_1 / DM_SW2_GR_1) as that comes below; one whose slot row is not in
            // the block (not live, hidden by needs, or not in this game's settings) goes to the block's end, so no combo row is lost
            var combos: [Bool] = pro2 ? [false, true] : []
            // run20: a free numeric field (kind "value") is a row of its own (gameMenuRow opens the keypad dialog); a range is the upstream's submenu (gameMenuRange)
            for s in m.rowsInGame(in: section) where dm_setting_live(s.env, nil) {
                if s.kind == "choice" || s.kind == "toggle" || s.kind == "value" { rows.append(gameMenuRow(m, s)) }   // the paddle rows stay in the flat list: as a 背键 submenu they were three levels deep (a choice row is itself a submenu), one past what the system menu keeps (Bug 4); run13's flat rows are the shape that showed
                else if let range = gameMenuRange(m, s) { rows.append(range) }
                let side: Bool? = s.env == comboSlot(false) ? false : (s.env == comboSlot(true) ? true : nil)
                if let side = side, let i = combos.firstIndex(of: side) { rows.append(comboEntryRow(m, side)); combos.remove(at: i) }
            }
            for right in combos { rows.append(comboEntryRow(m, right)) }
            if !rows.isEmpty { items.append(UIMenu(options: .displayInline, children: rows)) }   // the block is built here: the menu takes a copy of the array, so a row appended after this line is in no menu (run19 gate caught the old order doing exactly that)
        }
    }
    if !placed { items.insert(UIMenu(options: .displayInline, children: [layout]), at: 0) }
    // The cheats page (CheatsPage.swift): the Atmosphère .txt cheats of this build, their switches and 重新读取, as a block of its own after the settings, in the in-game menu only
    // (never on the start screen). The row comes with the engine's cheats folder (hle_cheats.c dm_cheats_dir_path): empty until the host has read its switches, and with DM_CHEATS=off
    if !engineText(dm_cheats_dir_path()).isEmpty {
        let cheats = UIAction(title: "金手指") { _ in presentCheatsPage() }
        cheats.subtitle = "导入的金手指文件（.txt）"
        items.append(UIMenu(options: .displayInline, children: [cheats]))
    }
    NSLog("[gameMenu] blocks %d", items.count)
    if PrewarmUpload.available {
        let upload = UIAction(title: PrewarmUpload.label, state: PrewarmUpload.enabled ? .on : .off) { _ in
            PrewarmUpload.setEnabled(!PrewarmUpload.enabled)
        }
        upload.subtitle = PrewarmUpload.detail
        items.append(UIMenu(options: .displayInline, children: [upload]))
    }
    // First, above the layout and the settings: it is the one mid-game action a player reaches for often
    let shot = UIAction(title: GameMenuText.screenshot.text, image: UIImage(systemName: "camera")) { _ in front_screenshot_take() }
    items.insert(UIMenu(options: .displayInline, children: [shot]), at: 0)
    return items
}

// run20: which block is the settings screen's Controls block — by what it holds, not only by its title. The old test was the title literal "Controls" alone, and the kit's merge translates
// the section names on the way into the app (launcher.json carries 「控制」: nxkit.py translate_launcher_json), so it matched nothing in a translated kit: 按键布局 fell back to a block of its
// own and no combo row was ever appended (blocks 3 in the r18 and r19 on-device logs). Controls: either spelling of the title, or a row of a pad setting (the blocks hold DM_PAD_* / DM_SW2_*)
private func isControls(_ m: LauncherModel, _ section: String) -> Bool {
    if section == "Controls" || section == "控制" { return true }
    return m.rowsInGame(in: section).contains { $0.env.hasPrefix("DM_PAD_") || $0.env.hasPrefix("DM_SW2_") }
}
// Pro 2 group: the Pro Controller 2 block — by its title (either spelling: the kit's merge translates the section names) or by a Switch 2 row in it
private func isPro2(_ m: LauncherModel, _ section: String) -> Bool {
    if section == "Pro Controller 2" || section == "Pro 手柄 2" { return true }
    return m.rowsInGame(in: section).contains { $0.env.hasPrefix("DM_SW2_") || $0.env == "DM_PRO_AS_JOY" }
}

private func gameMenuRow(_ m: LauncherModel, _ s: Setting) -> UIMenuElement {
    let now = m.values[s.env] ?? s.def, fixed = m.fixed.contains(s.env)
    let attributes: UIMenuElement.Attributes = fixed ? .disabled : []
    func pick(_ v: String) { m.choose(s, v) }   // choose applies the live ones itself (run19); calling dm_setting_live here too double-applied
    if s.kind == "value" {
        // v20: a free numeric field (DM_CHEAT_RES_VALUE): shows the current value, opens a keypad dialog
        let a = UIAction(title: "\(s.label): \(now)", attributes: attributes) { _ in askValue(m, s) }
        if fixed { a.subtitle = GameMenuText.fixedSetting.text }
        return a
    }
    if s.kind == "toggle" {
        let a = UIAction(title: s.label, attributes: attributes, state: now == s.onValue ? .on : .off) { _ in pick(now == s.onValue ? s.offValue : s.onValue) }
        if fixed { a.subtitle = GameMenuText.fixedSetting.text }
        return a
    }
    // The Switch 2 paddle slots follow the pads actually connected (work order batch 2, 2026-12-02): only keys a connected pad could press, the d-pad group only for pads that have one. No pads: the options offered, as before
    let offered = offeredOptions(s, current: now)
    let options = s.env.hasPrefix("DM_SW2_GL_") || s.env.hasPrefix("DM_SW2_GR_") ? paddleChoices(offered) : offered
    let current = options.first { $0[0] == now }?[1] ?? now
    let actions = options.map { o in UIAction(title: o[1], attributes: attributes, state: o[0] == now ? .on : .off) { _ in pick(o[0]) } }
    return UIMenu(title: s.label, subtitle: fixed ? "\(current) · \(GameMenuText.fixedSetting.text)" : nil, options: .singleSelection, children: actions)
}

private func gameMenuRange(_ m: LauncherModel, _ s: Setting) -> UIMenuElement? {
    guard let spec = s.rangeSpec else { return nil }
    let now = m.values[s.env] ?? s.def
    if m.fixed.contains(s.env) {
        let label = s.validRangeValue(now).map { m.rangeLabel(s, $0) } ?? now
        let action = UIAction(title: s.label, attributes: .disabled) { _ in }
        action.subtitle = "\(label) · \(GameMenuText.fixedSetting.text)"
        return action
    }
    let span = (spec.bounds.upperBound - spec.bounds.lowerBound) / spec.step
    guard span.isFinite, let steps = Int(exactly: span.rounded()), (1...100).contains(steps) else { return nil }
    let actions = (0...steps).map { i in
        let raw = min(spec.bounds.upperBound, spec.bounds.lowerBound + Double(i) * spec.step)
        let n = abs(raw) < 1e-9 ? 0.0 : raw
        let value = String(format: "%.2f", locale: Locale(identifier: "en_US_POSIX"), n)
        let selected = abs((Double(now) ?? .nan) - n) < 1e-6
        return UIAction(title: m.rangeLabel(s, n), state: selected ? .on : .off) { _ in
            m.choose(s, value)   // choose applies the live ones itself (run19); dm_setting_live here too would double-apply
        }
    }
    return UIMenu(title: s.label, options: .singleSelection, children: actions)
}

// Paddle-slot choices from what the connected Switch pads can press (dm_switch2_pads_caps): the same value strings the settings ship (s2_paddle_key in switch2_proto.h), so a saved choice keeps working when the pad changes
private func paddleChoices(_ fallback: [[String]]) -> [[String]] {
    let caps = dm_switch2_pads_caps()
    guard caps != 0 else { return fallback }
    // 选项文案与 settings.tsv 一致（run18）：此前这里硬编码英文（Off / Left stick…），手柄一连背键行就变英文——Chen 的「汉化时有时无」就是它
    var all: [(String, String)] = [("-", "关"), ("A", "A"), ("B", "B"), ("X", "X"), ("Y", "Y"), ("L", "L"), ("R", "R"),
                                   ("ZL", "ZL"), ("ZR", "ZR"), ("PLUS", "+键"), ("MINUS", "-键"), ("LS", "左摇杆(按)"), ("RS", "右摇杆(按)")]
    if caps & 0x4 != 0 { all += [("LEFT", "十字键左"), ("UP", "十字键上"), ("RIGHT", "十字键右"), ("DOWN", "十字键下")] }   // S2_CAP_DPAD
    return all.map { [$0, $1] }
}

// ---- 组合键 (run20): one back paddle's sequence of keys ----
// A paddle's keys fire as one sequence (s2_paddle_keys, switch2_proto.h): the fixed slot DM_SW2_GL_1 (DM_SW2_GR_1), then the combos DM_SW2_GLC_1..8 (DM_SW2_GRC_1..8), each "A,B,X"
// in order. The gear menu offers it as two flat rows, 左背键组合键设置 / 右背键组合键设置, each right after its paddle's single-key row in the Pro 2 block (at the top of the
// Controls block in a list without that block), and each opens the multi-select panel (ComboPickerView): a
// tap on a key not in the sequence adds it at the end, a tap on a chosen key takes it out and the places after it move up. r19's titled row "组合键 ›" and its text-field editor are
// gone: the row never reached a menu (isControls), and a submenu under a choice row is one level deeper than the system menu keeps on device (Bug 4). comboWrite writes what comboRead reads
private func comboEntryRow(_ m: LauncherModel, _ right: Bool) -> UIAction {   // one paddle's combo row; right: the right paddle
    return UIAction(title: right ? "右背键组合键设置" : "左背键组合键设置") { _ in presentComboPicker(m, right) }
}
private func comboEntryRows(_ m: LauncherModel) -> [UIMenuElement] {   // both, left first
    return [comboEntryRow(m, false), comboEntryRow(m, true)]
}

private func comboSlot(_ right: Bool) -> String {   // the settings screen's own back-paddle single-key row: the sequence's first key
    return right ? "DM_SW2_GR_1" : "DM_SW2_GL_1"
}
private func comboPrefix(_ right: Bool) -> String {   // the side's combos, _1..8; the two sides differ in the letter (switch2_proto.h s2_paddle_keys)
    return right ? "DM_SW2_GRC" : "DM_SW2_GLC"
}

// Keys a combo can hold: the names s2_paddle_key (switch2_proto.h) reads, 16 of them. The wording is the settings' own (settings.tsv, as paddleChoices): English labels here made the menu turn
// English whenever a pad connected (run18)
private struct ComboKey: Identifiable { let name: String, label: String; var id: String { name } }
private let comboAllKeys: [ComboKey] = [ComboKey(name: "A", label: "A"), ComboKey(name: "B", label: "B"), ComboKey(name: "X", label: "X"), ComboKey(name: "Y", label: "Y"), ComboKey(name: "L", label: "L"), ComboKey(name: "R", label: "R"),
                                        ComboKey(name: "ZL", label: "ZL"), ComboKey(name: "ZR", label: "ZR"), ComboKey(name: "PLUS", label: "+键"), ComboKey(name: "MINUS", label: "-键"), ComboKey(name: "LS", label: "左摇杆(按)"), ComboKey(name: "RS", label: "右摇杆(按)"),
                                        ComboKey(name: "LEFT", label: "十字键左"), ComboKey(name: "UP", label: "十字键上"), ComboKey(name: "RIGHT", label: "十字键右"), ComboKey(name: "DOWN", label: "十字键下")]

// What the connected pads can press (dm_switch2_pads_caps); no pad connected: the full set. The d-pad group is for pads that have one, as the paddle rows do
private func comboKeyChoices() -> [ComboKey] {
    let caps = dm_switch2_pads_caps()
    if caps == 0 || caps & 0x4 != 0 { return comboAllKeys }   // S2_CAP_DPAD
    return Array(comboAllKeys.prefix(12))
}

// The side's sequence as the engine plays it: the slot's key (while the settings screen can change that slot: it has a row, and no env file fixes it), then each combo's keys in order,
// read as s2_paddle_keys does (split on commas, a name it does not know is skipped). A key is in it once — twice over is the same press to the engine — and 16 is the engine's cap
// (s2_paddle_seq.key[16])
private func comboRead(_ m: LauncherModel, _ right: Bool) -> [String] {
    var order: [String] = []
    let names = comboAllKeys.map { $0.name }
    func take(_ v: String?) {
        let parts: [String] = (v ?? "").split(separator: ",").map { String($0) }
        for t in parts where names.contains(t) && !order.contains(t) && order.count < 16 { order.append(t) }
    }
    let slot = comboSlot(right)
    if m.settings.contains(where: { $0.env == slot }) && !m.fixed.contains(slot) { take(m.values[slot]) }
    let prefix = comboPrefix(right)
    for i in 1...8 { take(comboValue("\(prefix)_\(i)")) }
    return order
}

// Written back whole on every tap: the first key is the slot's (the settings screen's back-paddle single-key row — LauncherModel.choose saves it as Play does and applies it live), the keys after it are
// the one combo DM_SW2_GLC_1 (GRC_1) in firing order, and the other seven combos are cleared so nothing joins in after them. A slot that cannot be written here (no row for it in this
// game's settings, or an env file fixes it) is left alone: the whole sequence goes in the combo
private func comboWrite(_ m: LauncherModel, _ right: Bool, _ keys: [String]) {
    let slot = comboSlot(right), prefix = comboPrefix(right)
    var rest = keys
    if let s = m.settings.first(where: { $0.env == slot }), !m.fixed.contains(slot), s.accepts(keys.first ?? "-") {
        m.choose(s, keys.first ?? "-")
        rest = Array(keys.dropFirst())
    }
    comboSet(prefix + "_1", rest)
    for i in 2...8 { comboSet("\(prefix)_\(i)", []) }
}

private func comboValue(_ env: String) -> String? {   // written on every combo edit, mirrored into the process env by dm_switch2_paddle_live, and re-read by the engine (s2_paddle_keys) at every report
    let v = UserDefaults.standard.string(forKey: "launcher." + env)
    return v != nil && v != "-" ? v : nil   // "-" is the deleted combo
}

private func comboSet(_ env: String, _ keys: [String]) {
    let v = keys.joined(separator: ",")
    UserDefaults.standard.set(v.isEmpty ? "-" : v, forKey: "launcher." + env)
    dm_switch2_paddle_live(env, v.isEmpty ? "-" : v)
}

// The panel goes up the way the alerts do (presentVC), over the game; its content is SwiftUI, hosted as the launcher is (DmHostingController keeps the game's orientation policy).
// overFullScreen: the game's view stays in place under the panel — a page sheet would scale it back, a full-screen presentation would take it out of the hierarchy
private func presentComboPicker(_ m: LauncherModel, _ right: Bool) {
    let vc = DmHostingController(rootView: NavigationStack { ComboPickerView(m, right: right) })
    vc.modalPresentationStyle = .overFullScreen
    presentVC(vc)
}

// The cheats page (CheatsPage.swift) goes up the same way: over the game, in the game's orientation policy
func presentCheatsPage() {
    let vc = DmHostingController(rootView: NavigationStack { CheatsPageView() })
    vc.modalPresentationStyle = .overFullScreen
    presentVC(vc)
}

// The multi-select panel: one row per key the pads can press; the badge on its right is the key's place in the sequence, with the key as the engine names it ("2 B"). A tap on a key
// not in the sequence adds it at the end, a tap on a chosen key takes it out and the places after it move up; every tap is written at once (comboWrite), so the panel needs only 完成.
// 16 keys is the cap: a key is in the sequence once, so the cap is the whole list; a tap past it is refused all the same, and the footer says so. The engine plays the list as the
// sequencer does (s2_paddle_seq_step): held, each next key goes down a beat later and stays down; released, they come up in reverse
private struct ComboPickerView: View {
    let m: LauncherModel
    let right: Bool
    @State private var order: [String]
    @State private var full = false   // the last tap was refused: the sequence holds 16 keys
    @Environment(\.dismiss) private var dismiss

    init(_ m: LauncherModel, right: Bool) {
        self.m = m; self.right = right
        _order = State(initialValue: comboRead(m, right))
    }

    var body: some View {
        List {
            Section(footer: Text(full ? "已满 16 键：先点一个已选的键把它移出，再添加" : "按下背键后按 1→2→3 依次压下并保持，松开时反序抬起")) {
                ForEach(comboKeyChoices()) { k in
                    Button { tap(k.name) } label: {
                        HStack {
                            Text(k.label).fontWeight(order.contains(k.name) ? .bold : .regular)
                            Spacer()
                            if let i = order.firstIndex(of: k.name) { Text("\(i + 1) \(k.name)").foregroundStyle(.secondary) }
                        }
                    }
                }
            }
        }
        .navigationTitle(right ? "右背键组合键设置" : "左背键组合键设置").navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("完成") { dismiss() } } }
    }

    private func tap(_ key: String) {
        if let i = order.firstIndex(of: key) { order.remove(at: i); full = false }
        else if order.count < 16 { order.append(key); full = false }
        else { full = true; return }
        comboWrite(m, right, order)
    }
}

// Shared presentation (the gear menu can sit over an already-presented sheet): the alerts, and the combo panel
private func presentVC(_ vc: UIViewController) {
    var top: UIViewController?
    for scene in UIApplication.shared.connectedScenes where scene is UIWindowScene {
        for window in (scene as! UIWindowScene).windows where window.isKeyWindow { top = window.rootViewController }
    }
    while let p = top?.presentedViewController { top = p }   // walk to the topmost presented controller
    guard let top = top else { return }
    top.present(vc, animated: true)
}

// v20: a numeric setting's keypad dialog (DM_CHEAT_RES_VALUE). Non-blocking, straight on the main thread - unlike front_text_input,
// which parks the calling (guest) thread on a semaphore and so cannot be used from a UIKit action closure without deadlocking
private func askValue(_ m: LauncherModel, _ s: Setting) {
    let now = m.values[s.env] ?? s.def
    let ac = UIAlertController(title: s.label, message: "1 – \(Int(s.max ?? 4294967295))", preferredStyle: .alert)
    ac.addTextField { f in f.text = now; f.keyboardType = .numberPad }
    ac.addAction(UIAlertAction(title: "OK", style: .default) { _ in
        guard let t = ac.textFields?.first?.text, s.accepts(t) else { return }
        m.choose(s, t)   // choose applies the live ones itself (run19); dm_setting_live here too would double-apply
    })
    ac.addAction(UIAlertAction(title: "取消", style: .cancel))
    presentVC(ac)
}
