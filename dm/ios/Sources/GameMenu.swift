// The in-game menu, opened by the gamepad's menu button at the top centre (DmGamepad.m): the controller layout, then the settings-screen settings the running game takes at once
// (front_ios.m dm_setting_live), grouped as on the settings screen but without its headings, one row each, so the menu stays short over the game (its text size is fixed: front_ios.m
// startGame). A pick is saved as Play saves it (LauncherModel.choose), so the settings screen shows it at the next start; a setting an env file fixes is shown, not changed. Settings
// that need the next start (language, pipelines, the frame rate and so on), and the sliders, stay on the settings screen, which the menu's title points to.
import UIKit

var gameMenuModel: LauncherModel?   // the settings screen's model (Launcher.swift); nil in an app without one: the menu has the layout only

@_cdecl("dm_game_menu")
public func dmGameMenu() -> UnsafeMutableRawPointer {
    let title = gameMenuModel != nil ? "更多设置在启动页" : ""
    let menu = UIMenu(title: title, children: [UIDeferredMenuElement.uncached { done in done(gameMenuItems()) }])   // built each time it opens, so it shows the current choices
    return Unmanaged.passRetained(menu).toOpaque()
}

private func gameMenuItems() -> [UIMenuElement] {
    let names = ["2D", "3D", "点按"]
    let layouts = (0..<3).filter { dm_pad_layout_offered(Int32($0)) }.map { l in
        UIAction(title: names[l], state: dm_pad_layout() == l ? .on : .off) { _ in dm_pad_layout_set(Int32(l)) }
    }
    let layout = UIMenu(title: "按键布局", options: .singleSelection, children: layouts)   // a choice's value shows in its submenu: a subtitle would make each row two lines
    var items: [UIMenuElement] = []
    var placed = false
    if let m = gameMenuModel {
        for section in m.sections {
            var rows: [UIMenuElement] = section == "Controls" ? [layout] : []
            if section == "Controls" { placed = true }
            var comboPlaced = false
            for s in m.rowsInGame(in: section) where (s.kind == "choice" || s.kind == "toggle" || s.kind == "value") && dm_setting_live(s.env, nil) {
                // run19: 组合键 as one row ("组合键 ›") inside the Controls block, right before the paddle rows. r18 had it as a sibling inline block after them and it never
                // showed on device (Chen's r18 screenshot: 左背键 1 / 右背键 1 yes, 添加左组合键 no); a titled row is the shape 按键布局 and the paddle rows already show in, and
                // it sits above the paddle rows instead of at the menu's foot (where it may simply have been below the fold)
                if section == "Controls" && !comboPlaced && (s.env.hasPrefix("DM_SW2_GL_") || s.env.hasPrefix("DM_SW2_GR_")) { rows.append(comboMenuRow()); comboPlaced = true }
                rows.append(gameMenuRow(m, s))   // the paddle rows stay in the flat list: as a 背键 submenu they were three levels deep (a choice row is itself a submenu), one past what the system menu keeps (Bug 4); run13's flat rows are the shape that showed
            }
            if section == "Controls" && !comboPlaced { rows.append(comboMenuRow()) }   // no paddle rows on offer: the combos still get their row. Before the block is built: the menu takes a copy of
            if !rows.isEmpty { items.append(UIMenu(options: .displayInline, children: rows)) }   // the array, so a row appended after this line is in no menu (run19 gate caught the old order doing exactly that)
        }
    }
    if !placed { items.insert(UIMenu(options: .displayInline, children: [layout]), at: 0) }
    NSLog("[gameMenu] blocks %d", items.count)
    return items
}

private func gameMenuRow(_ m: LauncherModel, _ s: Setting) -> UIMenuElement {
    let now = m.values[s.env] ?? s.def, fixed = m.fixed.contains(s.env)
    let attributes: UIMenuElement.Attributes = fixed ? .disabled : []
    func pick(_ v: String) { m.choose(s, v) }   // choose applies the live ones itself (run19); calling dm_setting_live here too double-applied
    if s.kind == "value" {
        // v20: a free numeric field (DM_CHEAT_RES_VALUE): shows the current value, opens a keypad dialog
        let a = UIAction(title: "\(s.label): \(now)", attributes: attributes) { _ in askValue(m, s) }
        if fixed { a.subtitle = "Set in env.txt" }
        return a
    }
    if s.kind == "toggle" {
        let a = UIAction(title: s.label, attributes: attributes, state: now == s.onValue ? .on : .off) { _ in pick(now == s.onValue ? s.offValue : s.onValue) }
        if fixed { a.subtitle = "Set in env.txt" }
        return a
    }
    // The Switch 2 paddle slots follow the pads actually connected (work order batch 2, 2026-12-02): only keys a connected pad could press, the d-pad group only for pads that have one. No pads: the profile's list, as before
    let options: [[String]] = s.env.hasPrefix("DM_SW2_GL_") || s.env.hasPrefix("DM_SW2_GR_") ? paddleChoices(s.options ?? []) : (s.options ?? [])
    let current = options.first { $0[0] == now }?[1] ?? now
    let actions = options.map { o in UIAction(title: o[1], attributes: attributes, state: o[0] == now ? .on : .off) { _ in pick(o[0]) } }
    return UIMenu(title: s.label, subtitle: fixed ? "\(current), set in env.txt" : nil, options: .singleSelection, children: actions)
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

// 组合键 as a sibling top-level block: one action per existing combo, plus add actions; editing opens an alert instead of nested menus
// 组合键 as one titled row opening its own list (one action per existing combo, plus the add actions; editing opens an alert instead of nested menus).
// run19: this was a sibling displayInline block in r18 and never showed on device (see gameMenuItems); the row's depth is 按键布局's, which shows
private func comboMenuRow() -> UIMenuElement {
    var children: [UIMenuElement] = []
    for (prefix, side) in [("DM_SW2_GLC", "左"), ("DM_SW2_GRC", "右")] {
        for i in 1...8 where comboValue("\(prefix)_\(i)") != nil {
            let env = "\(prefix)_\(i)"
            children.append(UIAction(title: "\(side)组合\(i): " + (comboValue(env) ?? "").replacingOccurrences(of: ",", with: "→")) { _ in comboEditor(env, i, side) })
        }
        children.append(UIAction(title: "添加\(side)组合键") { _ in comboAdd(prefix) })   // appends "A" to the first free slot; edit it from its row on the next open
    }
    return UIMenu(title: "组合键", children: children)
}

// A combo edits through a UIAlertController text field ("A,B,X", fired left to right) instead of nested menus: the system menu drops subtrees deeper than two levels on device (Bug 4, run16). Unknown names are dropped; clearing the field deletes the combo
private func comboEditor(_ env: String, _ i: Int, _ side: String) {
    let ac = UIAlertController(title: "\(side)组合\(i)", message: "逗号分隔按键名，按顺序触发：A B X Y L R ZL ZR PLUS MINUS LS RS LEFT UP RIGHT DOWN。清空并确定即删除组合。", preferredStyle: .alert)
    ac.addTextField { f in f.text = comboValue(env); f.autocorrectionType = .no; f.autocapitalizationType = .allCharacters }
    ac.addAction(UIAlertAction(title: "OK", style: .default) { _ in
        let names = Set(comboKeyChoices().map { $0.0 })
        let keys = (ac.textFields?.first?.text ?? "").uppercased().split(separator: ",").map { String($0).trimmingCharacters(in: .whitespaces) }.filter { names.contains($0) }
        comboSet(env, keys)
    })
    ac.addAction(UIAlertAction(title: "Cancel", style: .cancel))
    presentAlert(ac)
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

private func comboAdd(_ prefix: String) {
    for i in 1...8 where comboValue("\(prefix)_\(i)") == nil {
        comboSet("\(prefix)_\(i)", ["A"])
        return
    }
}

// Shared alert presentation (the gear menu can sit over an already-presented sheet)
private func presentAlert(_ ac: UIAlertController) {
    var vc: UIViewController?
    for scene in UIApplication.shared.connectedScenes where scene is UIWindowScene {
        for window in (scene as! UIWindowScene).windows where window.isKeyWindow { vc = window.rootViewController }
    }
    while let p = vc?.presentedViewController { vc = p }   // walk to the topmost presented controller
    guard let vc = vc else { return }
    vc.present(ac, animated: true)
}

// Keys a combo can hold: what the connected pads can press (dm_switch2_pads_caps); no pad connected: assume the full set. "-" is pointless inside a combo, so it is not offered
private func comboKeyChoices() -> [(String, String)] {
    let caps = dm_switch2_pads_caps()
    var all: [(String, String)] = [("A", "A"), ("B", "B"), ("X", "X"), ("Y", "Y"), ("L", "L"), ("R", "R"),
                                   ("ZL", "ZL"), ("ZR", "ZR"), ("PLUS", "Plus"), ("MINUS", "Minus"), ("LS", "Left stick"), ("RS", "Right stick")]
    if caps == 0 || caps & 0x4 != 0 { all += [("LEFT", "D-pad left"), ("UP", "D-pad up"), ("RIGHT", "D-pad right"), ("DOWN", "D-pad down")] }   // S2_CAP_DPAD
    return all
}

// v20: a numeric setting's keypad dialog (DM_CHEAT_RES_VALUE). Non-blocking, straight on the main thread - unlike front_text_input,
// which parks the calling (guest) thread on a semaphore and so cannot be used from a UIKit action closure without deadlocking
private func askValue(_ m: LauncherModel, _ s: Setting) {
    let now = m.values[s.env] ?? s.def
    let ac = UIAlertController(title: s.label, message: "1 – \(Int(s.max ?? 4294967295))", preferredStyle: .alert)
    ac.addTextField { f in f.text = now; f.keyboardType = .numberPad }
    ac.addAction(UIAlertAction(title: "OK", style: .default) { _ in
        guard let t = ac.textFields?.first?.text, s.accepts(t) else { return }
        m.choose(s, t)
        _ = dm_setting_live(s.env, t)
    })
    ac.addAction(UIAlertAction(title: "Cancel", style: .cancel))
    presentAlert(ac)
}
